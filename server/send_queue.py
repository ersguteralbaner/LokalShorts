"""Persistent, ordered staging list for explicit batch scheduling to YouTube."""
import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException
from pydantic import BaseModel, Field
from typing import Literal

from publish.errors import PublishError
from publish.metadata import clamp_title, clamp_description, clamp_tags
from publish.schedule import spread
from server import youtube_service as service


class AddIn(BaseModel):
    clip_ids: list[int] = Field(min_length=1, max_length=500)


class MoveIn(BaseModel):
    direction: int


class MetadataIn(BaseModel):
    title: str = Field(max_length=100)
    description: str = Field(max_length=5000)
    tags: list[str] = Field(max_length=500)


class EditorMetadata(MetadataIn):
    category_id: str = '22'
    default_language: str | None = None
    made_for_kids: bool
    contains_synthetic_media: bool = False
    license: Literal['youtube', 'creativeCommon'] = 'youtube'
    embeddable: bool = True
    public_stats_viewable: bool = True
    notify_subscribers: bool = True
    playlist_id: str | None = None
    thumbnail: bool = False


class EditorRender(BaseModel):
    render_opts: dict = Field(default_factory=dict)
    suggestions: dict | None = None


class EditorSendIn(BaseModel):
    metadata: EditorMetadata
    render_first: EditorRender | None = None


def pending_editor_render(d, clip_id):
    return d.conn.execute("""SELECT id FROM jobs WHERE type='render' AND status IN ('queued','running')
        AND CASE WHEN json_valid(payload) THEN json_extract(payload,'$.clip_id') END = ?
        AND CASE WHEN json_valid(payload) THEN json_type(payload,'$.send_after_render') END = 'object' LIMIT 1""", (clip_id,)).fetchone()


def clip_send_state(d, clip_id):
    """Local durable status, independent of whether the staging row remains."""
    upload = d.get_upload(clip_id)
    if upload:
        if upload['state'] in ('rejected', 'failed', 'locked_private', 'schedule_unconfirmed'):
            return 'check'
        return 'scheduled' if upload['publish_at'] and upload['actual_privacy'] != 'public' else 'sent'
    job = d.conn.execute("""SELECT * FROM publish_jobs WHERE clip_id=? AND
        (status IN ('queued','running','done','interrupted') OR youtube_id != '')
        ORDER BY CASE WHEN status IN ('queued','running') THEN 0 ELSE 1 END,id DESC LIMIT 1""", (clip_id,)).fetchone()
    if job:
        if job['status'] in ('queued','running'):
            return 'uploading'
        if job['status'] == 'done' and job['youtube_id']:
            return 'scheduled' if json.loads(job['request']).get('publish_at') else 'sent'
        return 'check'
    if pending_editor_render(d, clip_id):
        return 'rendering'
    if d.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='send_queue'").fetchone():
        if d.conn.execute('SELECT 1 FROM send_queue WHERE clip_id=?', (clip_id,)).fetchone():
            return 'staged'
    return 'open'


def already_sent(d, clip_id):
    return clip_send_state(d, clip_id) in ('scheduled','sent','uploading','check')


def stage_editor_clip(d, old_id, new_id, meta):
    """Store the finished render and its exact upload metadata, without publishing.
    Caller owns the transaction; preserve position when replacing a staged clip.
    """
    clip = d.get_clip(new_id)
    if not clip or not clip['path'] or not Path(clip['path']).is_file():
        raise ValueError('Gerenderte Datei fehlt. Clip nicht an YT Manager übergeben.')
    if already_sent(d, new_id):
        raise ValueError('Clip bereits hochgeladen oder in einem Upload.')
    row = d.conn.execute('SELECT * FROM send_queue WHERE clip_id=?', (old_id,)).fetchone()
    if row and row['job_id'] is not None:
        raise ValueError('Clip bereits eingeplant.')
    if old_id != new_id and row:
        d.conn.execute('UPDATE send_queue SET clip_id=? WHERE clip_id=?', (new_id,old_id))
    options = {k:v for k,v in meta.items() if k not in ('title','description','tags')}
    pos = d.conn.execute('SELECT COALESCE(MAX(position),0)+1 FROM send_queue').fetchone()[0]
    d.conn.execute("""INSERT INTO send_queue(clip_id,position,title,description,tags,upload_options)
        VALUES (?,?,?,?,?,?) ON CONFLICT(clip_id) DO UPDATE SET title=excluded.title,
        description=excluded.description,tags=excluded.tags,upload_options=excluded.upload_options""",
        (new_id,pos,meta['title'],meta['description'],json.dumps(meta['tags'],ensure_ascii=False),json.dumps(options,ensure_ascii=False)))


class ScheduleIn(BaseModel):
    clip_ids: list[int] = Field(min_length=1, max_length=500)
    channel_id: str = Field(min_length=1)
    start_at: str
    gap_minutes: int = Field(ge=1, le=525600)


def install(app, *, db, publish_worker, render_worker=None, data_dir=None):
    def open_db():
        d = db()
        d.conn.execute('''CREATE TABLE IF NOT EXISTS send_queue (
            clip_id INTEGER PRIMARY KEY, position INTEGER NOT NULL,
            job_id INTEGER, publish_at TEXT NOT NULL DEFAULT '',
            channel_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '')''')
        # Migrate existing staging lists without losing any rows.
        for name in ('description', 'tags', 'upload_options'):
            if name not in {r['name'] for r in d.conn.execute('PRAGMA table_info(send_queue)')}:
                try:
                    d.conn.execute(f'ALTER TABLE send_queue ADD COLUMN {name} TEXT')
                except Exception as exc:
                    if 'duplicate column name' not in str(exc).lower():
                        d.close(); raise
        d.conn.commit()
        return d

    def ready(d, clip_id):
        if pending_editor_render(d, clip_id):
            raise HTTPException(409, 'Clip wird gerade für YT Manager gerendert.')
        clip = d.get_clip(clip_id)
        if not clip or not clip['path'] or not Path(clip['path']).is_file():
            raise HTTPException(400, f'Clip {clip_id}: gerenderte Datei fehlt.')
        if already_sent(d, clip_id):
            raise HTTPException(409, f'Clip {clip_id}: bereits hochgeladen oder in einem Upload.')
        return clip

    def title_for(clip):
        return clamp_title(clip['title'] or clip['hook'] or "") or f"Clip {clip['id']}"

    def tags_for(raw):
        try:
            tags = json.loads(raw or '[]')
            return clamp_tags([t for t in tags if isinstance(t, str)]) if isinstance(tags, list) else []
        except (ValueError, TypeError):
            return []

    def metadata(row, clip, job=None):
        if job:
            payload = json.loads(job['request'])
            return {'title': payload.get('title', row['title']),
                    'description': payload.get('description', ''),
                    'tags': payload.get('tags', [])}
        return {'title': row['title'] or (title_for(clip) if clip else f"Clip {row['clip_id']}"),
                'description': row['description'] if row['description'] is not None else (clip['description'] or '' if clip else ''),
                'tags': tags_for(row['tags'] if row['tags'] is not None else (clip['hashtags'] if clip else '[]'))}

    @app.get('/send-queue')
    def get_queue():
        d = open_db()
        try:
            items = []
            for row in d.conn.execute('SELECT * FROM send_queue ORDER BY position, clip_id').fetchall():
                clip = d.get_clip(row['clip_id'])
                job = d.get_publish_job(row['job_id']) if row['job_id'] else None
                upload = d.get_upload(row['clip_id'])
                status, error = 'ready', ''
                if row['job_id']:
                    status = job['status'] if job else 'unknown'
                    error = job['error'] if job else 'Upload-Auftrag fehlt. In YouTube Studio prüfen.'
                    if job and status == 'done' and upload and upload['state'] in ('rejected', 'failed', 'locked_private', 'schedule_unconfirmed'):
                        status, error = upload['state'], upload['error'] or 'Bitte in YouTube Studio prüfen.'
                elif pending_editor_render(d, row['clip_id']):
                    status = 'rendering'
                elif already_sent(d, row['clip_id']):
                    status = 'duplicate'
                elif not clip or not clip['path'] or not Path(clip['path']).is_file():
                    status = 'missing'
                meta = metadata(row, clip, job)
                try:
                    render_opts = json.loads(clip['render_opts'] or '{}') if clip else {}
                except (ValueError,TypeError):
                    render_opts = {}
                items.append({**dict(row), **meta, 'has_video': bool(clip and clip['path'] and Path(clip['path']).is_file()),
                              'hook_rendered': render_opts.get('hook_rendered') if isinstance(render_opts,dict) else None,
                              'upload_options': {k: (bool(v) if k == 'thumbnail' else v) for k,v in json.loads(row['upload_options'] or '{}').items()},
                              'duration': max(0, clip['end_s'] - clip['start_s']) if clip else 0,
                              'video_id': clip['video_id'] if clip else '', 'status': status, 'error': error,
                              'youtube_id': (job['youtube_id'] if job else '') or (upload['youtube_id'] if upload else '')})
            return {'items': items}
        finally:
            d.close()

    @app.post('/send-queue')
    def add(body: AddIn):
        d = open_db()
        try:
            d.conn.execute('BEGIN IMMEDIATE')
            pos = d.conn.execute('SELECT COALESCE(MAX(position),0) FROM send_queue').fetchone()[0]
            added, skipped = [], []
            for cid in dict.fromkeys(body.clip_ids):
                if d.conn.execute('SELECT 1 FROM send_queue WHERE clip_id=?', (cid,)).fetchone():
                    skipped.append({'clip_id': cid, 'reason': 'Bereits im YT Manager.'})
                    continue
                try:
                    ready(d, cid)
                except HTTPException as e:
                    skipped.append({'clip_id': cid, 'reason': str(e.detail)})
                    continue
                pos += 1
                d.conn.execute('INSERT INTO send_queue(clip_id,position) VALUES (?,?)', (cid,pos))
                added.append(cid)
            d.conn.commit()
            return {'added': added, 'skipped': skipped}
        finally:
            d.close()

    @app.post('/send-queue/{clip_id}/from-editor')
    def from_editor(clip_id: int, body: EditorSendIn):
        meta = body.metadata.model_dump()
        meta['title'] = clamp_title(meta['title'])
        if not meta['title']:
            raise HTTPException(400, 'Titel darf nicht leer sein.')
        meta['description'] = clamp_description(meta['description'])
        meta['tags'] = clamp_tags(meta['tags'])
        if meta['thumbnail']:
            if data_dir is None:
                raise HTTPException(400, 'Thumbnail nicht verfügbar.')
            path = Path(data_dir) / 'thumbnails' / f'clip_{clip_id}_chosen.jpg'
            if not path.is_file():
                raise HTTPException(400, 'Bitte Thumbnail erneut auswählen.')
            meta['thumbnail'] = str(path.resolve())
        else:
            meta['thumbnail'] = None
        d = open_db()
        try:
            d.conn.execute('BEGIN IMMEDIATE')
            clip = d.get_clip(clip_id)
            if not clip:
                raise HTTPException(404, 'Clip fehlt.')
            if pending_editor_render(d, clip_id) or already_sent(d, clip_id):
                raise HTTPException(409, 'Clip wird bereits verarbeitet oder wurde hochgeladen.')
            row = d.conn.execute('SELECT job_id FROM send_queue WHERE clip_id=?', (clip_id,)).fetchone()
            if row and row['job_id'] is not None:
                raise HTTPException(409, 'Clip bereits eingeplant.')
            # Do not race any existing editor render of the same clip.
            if d.conn.execute("""SELECT 1 FROM jobs WHERE type='render' AND status IN ('queued','running')
                AND CASE WHEN json_valid(payload) THEN json_extract(payload,'$.clip_id') END=?""", (clip_id,)).fetchone():
                raise HTTPException(409, 'Clip wird bereits gerendert. Bitte danach erneut versuchen.')
            if body.render_first is not None:
                if render_worker is None:
                    raise HTTPException(503, 'Render-Worker nicht verfügbar.')
                from server.api import _clean_render_gaming, used_suggestions
                payload = {'clip_id':clip_id, 'render_opts':_clean_render_gaming(dict(body.render_first.render_opts)),
                           'send_after_render':meta}
                if body.render_first.suggestions is not None:
                    payload['suggestions'] = used_suggestions(body.render_first.suggestions)
                job_id = d.add_job('render',json.dumps(payload))
            else:
                ready(d, clip_id)
                stage_editor_clip(d,clip_id,clip_id,meta)
                d.conn.commit()
                job_id = None
        finally:
            d.close()
        if job_id is not None:
            render_worker.notify()
        return {'job_id':job_id, 'staged':job_id is None}

    @app.patch('/send-queue/{clip_id}/metadata')
    def edit_metadata(clip_id: int, body: MetadataIn):
        title = clamp_title(body.title)
        if not title:
            raise HTTPException(400, 'Titel darf nicht leer sein.')
        tags = clamp_tags(body.tags)
        d = open_db()
        try:
            d.conn.execute('BEGIN IMMEDIATE')
            row = d.conn.execute('SELECT * FROM send_queue WHERE clip_id=?', (clip_id,)).fetchone()
            if not row or row['job_id'] is not None:
                raise HTTPException(409, 'Clip nicht mehr bearbeitbar.')
            ready(d, clip_id)
            d.conn.execute('UPDATE send_queue SET title=?,description=?,tags=? WHERE clip_id=?',
                           (title,clamp_description(body.description),json.dumps(tags,ensure_ascii=False),clip_id))
            d.conn.commit()
            return {'ok': True}
        finally:
            d.close()

    @app.post('/send-queue/{clip_id}/move')
    def move(clip_id: int, body: MoveIn):
        if body.direction not in (-1,1):
            raise HTTPException(400, 'Ungültige Richtung.')
        d = open_db()
        try:
            d.conn.execute('BEGIN IMMEDIATE')
            rows = d.conn.execute('SELECT clip_id,position FROM send_queue WHERE job_id IS NULL ORDER BY position,clip_id').fetchall()
            ids = [r['clip_id'] for r in rows]
            if pending_editor_render(d, clip_id):
                raise HTTPException(409, 'Clip wird gerade für YT Manager gerendert.')
            if clip_id not in ids:
                raise HTTPException(409, 'Clip nicht mehr verschiebbar.')
            i = ids.index(clip_id); j = i + body.direction
            if 0 <= j < len(rows):
                d.conn.execute('UPDATE send_queue SET position=? WHERE clip_id=?', (rows[j]['position'],clip_id))
                d.conn.execute('UPDATE send_queue SET position=? WHERE clip_id=?', (rows[i]['position'],ids[j]))
            d.conn.commit()
            return {'ok': True}
        finally:
            d.close()

    @app.delete('/send-queue/{clip_id}')
    def remove(clip_id: int):
        d = open_db()
        try:
            d.conn.execute('BEGIN IMMEDIATE')
            if pending_editor_render(d, clip_id):
                raise HTTPException(409, 'Clip wird gerade für YT Manager gerendert.')
            row = d.conn.execute('SELECT job_id FROM send_queue WHERE clip_id=?', (clip_id,)).fetchone()
            if row and row['job_id']:
                job = d.get_publish_job(row['job_id'])
                if job and job['status'] in ('queued','running'):
                    raise HTTPException(409, 'Upload läuft; zuerst in der Upload-Verwaltung abbrechen.')
            d.conn.execute('DELETE FROM send_queue WHERE clip_id=?', (clip_id,))
            d.conn.commit()
            return {'ok': True}
        finally:
            d.close()

    @app.post('/send-queue/schedule')
    def schedule(body: ScheduleIn):
        if len(set(body.clip_ids)) != len(body.clip_ids):
            raise HTTPException(400, 'Doppelte Clips im Plan.')
        try:
            times = spread(body.start_at, len(body.clip_ids), body.gap_minutes / 60)
        except (PublishError, OverflowError, ValueError) as e:
            raise HTTPException(400, getattr(e, 'message', str(e))) from e
        d = open_db()
        try:
            if not service.is_enabled(d):
                raise HTTPException(400, 'YouTube in den Einstellungen aktivieren.')
            accounts = service.load_accounts(d)
            if body.channel_id not in {a['id'] for a in accounts}:
                raise HTTPException(400, 'YouTube-Kanal nicht verbunden.')
            settings = service.load_settings(d)
            d.conn.execute('BEGIN IMMEDIATE')
            # Include already waiting YouTube jobs in the local daily budget.
            pending = d.conn.execute("SELECT COUNT(*) FROM publish_jobs WHERE status IN ('queued','running')").fetchone()[0]
            if len(body.clip_ids) + pending > service.load_ledger(d).remaining():
                raise HTTPException(400, 'Nicht genügend YouTube-Upload-Kontingent für diesen Stapel. Bitte weniger Clips auswählen.')
            # Validate the ENTIRE plan before writing any job. The staging list
            # and publish jobs commit together, so repeated clicks cannot duplicate.
            clips = []
            for cid in body.clip_ids:
                row = d.conn.execute('SELECT * FROM send_queue WHERE clip_id=?', (cid,)).fetchone()
                if not row or row['job_id'] is not None:
                    raise HTTPException(409, f'Clip {cid}: YT-Manager-Liste geändert. Bitte neu laden.')
                clips.append((ready(d,cid),row))
            started = []
            now = datetime.now(timezone.utc).isoformat()
            for (clip,row), when in zip(clips,times):
                cid = clip['id']; meta = metadata(row,clip); title = meta['title']
                payload = {**meta, 'send_hashtags':meta['tags'],
                           'privacy':'private', 'publish_at':when, 'channel_id':body.channel_id,
                           'category_id':settings['category_id'], 'made_for_kids':settings['made_for_kids'],
                           'notify_subscribers':settings['notify_subscribers']}
                options = json.loads(row['upload_options'] or '{}')
                payload.update({k:v for k,v in options.items() if k in ('category_id','default_language','made_for_kids','contains_synthetic_media','license','embeddable','public_stats_viewable','notify_subscribers','playlist_id','thumbnail')})
                cur = d.conn.execute('''INSERT INTO publish_jobs
                    (clip_id,video_id,start_s,end_s,request,after_job_id,created_at,updated_at)
                    VALUES (?,?,?,?,?,0,?,?)''', (cid,clip['video_id'],clip['start_s'],clip['end_s'],json.dumps(payload),now,now))
                jid = cur.lastrowid
                d.conn.execute('UPDATE send_queue SET job_id=?,publish_at=?,channel_id=?,title=? WHERE clip_id=?', (jid,when,body.channel_id,title,cid))
                started.append({'clip_id':cid,'publish_job_id':jid,'publish_at':when})
            d.conn.commit()
        finally:
            d.close()
        publish_worker.notify()
        return {'started': started}
