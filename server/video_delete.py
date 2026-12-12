"""Delete one library video and its owned files, including finalized live TS."""
from pathlib import Path
import shutil
import json
import re
import threading
from functools import wraps
from contextlib import contextmanager

from core.paths import safe_name
from core import cancel
from server.live_context import BLOCK, ALIAS, LOCK, block_rows


class DeleteBlocked(ValueError):
    pass


def _owned(root, path):
    # Reject symlinks/junctions anywhere below the trusted root rather than
    # following them to a different video's files (or outside the library).
    rel = path.relative_to(root)
    current = root
    for part in rel.parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, 'is_junction') and current.is_junction()):
            raise DeleteBlocked('Verknüpfte Datei oder Ordner wird nicht gelöscht.')
    if path.resolve() != path or root not in path.resolve().parents:
        raise DeleteBlocked('Datei liegt außerhalb des sicheren Datenordners.')
    return path


# Direct previews render outside the persistent job queue. Register them
# before reading the clip, and serialize registration against deletion.
MEDIA_LOCK = threading.RLock()
_PREVIEWS = {}


def protect_preview(fn):
    @wraps(fn)
    def wrapped(clip_id, *args, **kwargs):
        with MEDIA_LOCK:
            _PREVIEWS[clip_id] = _PREVIEWS.get(clip_id, 0) + 1
        try:
            return fn(clip_id, *args, **kwargs)
        finally:
            with MEDIA_LOCK:
                _PREVIEWS[clip_id] -= 1
                if not _PREVIEWS[clip_id]:
                    del _PREVIEWS[clip_id]
    return wrapped


def _protection(d, root):
    """Resolve queued/running jobs, including render/translation jobs whose
    video_id is empty, and live-context input dependencies."""
    clip_owner = {r['id']: r['video_id'] for r in d.conn.execute('SELECT id,video_id FROM clips')}
    ids = set()
    tokens = set()
    unknown = False
    active = cancel.active_video()
    if active: ids.add(active)
    for r in d.conn.execute("SELECT video_id,payload,type FROM jobs WHERE status IN ('queued','running')"):
        found = set()
        if r['video_id']: found.add(r['video_id'])
        try:
            payload = json.loads(r['payload'])
            cids = list(payload.get('clip_ids') or [])
            if payload.get('clip_id') is not None: cids.append(payload['clip_id'])
            for cid in cids:
                if int(cid) in clip_owner: found.add(clip_owner[int(cid)])
            if payload.get('live_context_token'):
                token = payload['live_context_token']
                tokens.add(token)
                found.add('local_ctx_'+token)
            if not found and payload.get('url'):
                from sources.dispatch import identify
                _, vid = identify(payload['url'])
                if vid: found.add(vid)
        except Exception:
            unknown = True
        if not found: unknown = True
        ids.update(found)
    for table, cond in [('publish_jobs', "status IN ('queued','running')"), ('clip_publishes', "state IN ('queued','processing')")]:
        for r in d.conn.execute(f'SELECT video_id,clip_id FROM {table} WHERE {cond}'):
            if r['video_id']: ids.add(r['video_id'])
            if r['clip_id'] in clip_owner: ids.add(clip_owner[r['clip_id']])
    for cid in _PREVIEWS:
        if cid in clip_owner: ids.add(clip_owner[cid])
    for vid in list(ids):
        m = ALIAS.fullmatch(vid)
        if m: tokens.add(m[1])
    # Protect the original source and all constituent blocks of queued context renders.
    for token in tokens:
        try:
            from server.live_context import read_manifest
            meta = read_manifest(root, token)
            ids.add(meta['original_video'])
            ids.update(p['video_id'] for p in meta['pieces'])
        except (OSError, ValueError, KeyError, TypeError):
            unknown = True
    return ids, unknown


def _delete_video_locked(d, root, vid, protected, active_sessions=(), importing=False):
    if safe_name(vid) is None:
        raise DeleteBlocked('Ungültige Video-ID.')
    if vid in protected:
        raise DeleteBlocked('Für dieses Video läuft oder wartet noch ein Auftrag.')
    match = BLOCK.fullmatch(vid)
    if match and (match[1] in active_sessions or importing):
        # The capture thread or dispatcher can still need that session's blocks.
        raise DeleteBlocked('Live-Aufnahme oder Import ist noch aktiv.')
    if importing and ALIAS.fullmatch(vid):
        raise DeleteBlocked('Live-Import ist noch aktiv.')
    if not d.conn.execute('SELECT 1 FROM videos WHERE video_id=?', (vid,)).fetchone():
        raise DeleteBlocked('Video nicht gefunden.')
    paths, dirs = [], []
    downloads = root / 'downloads'
    if downloads.is_dir():
        _owned(root, downloads)
        other_ids = d.known_video_ids() - {vid}
        paths += [p for p in downloads.iterdir() if p.is_file() and p.name.startswith(vid+'.') and not any(p.name.startswith(other+'.') for other in other_ids if other.startswith(vid+'.'))]
    for folder in ('transcripts','voice_profiles'):
        paths.append(root/folder/(vid+'.json'))
    if match:
        sid,index = match[1],int(match[2])
        folder = root/'live-recordings'/sid
        raw = folder/f'part-{index:05d}.ts'
        if raw.exists():
            _owned(root, folder)
            block = block_rows(folder).get(index)
            if not block or block[2] != raw.name or not (folder/(raw.name+'.queued')).is_file():
                raise DeleteBlocked('Aufnahmeabschnitt ist noch nicht sicher abgeschlossen/importiert.')
            paths.append(raw)
    alias = ALIAS.fullmatch(vid)
    if alias:
        paths += [root/'live-context'/(alias[1]+ext) for ext in ('.mp4','.json')]
    clip_ids = [r[0] for r in d.conn.execute('SELECT id FROM clips WHERE video_id=?',(vid,))]
    previews = root/'previews'
    if previews.is_dir():
        _owned(root, previews)
        for cid in clip_ids:
            paths.append(previews/f'clip_{cid}.mp4')
            paths.extend(previews.glob(f'frame_{cid}_*.jpg'))
    clips = root/'clips'
    if clips.is_dir():
        _owned(root, clips)
        for creator in clips.iterdir():
            if not creator.is_dir() or creator.is_symlink() or (hasattr(creator,'is_junction') and creator.is_junction()):
                continue
            dirs += [p for p in creator.iterdir() if p.is_dir() and p.name.endswith(f'[{vid}]')]
    for p in paths+dirs: _owned(root,p)
    for p in dirs:
        for child in p.rglob('*'): _owned(root,child)
    for row in d.conn.execute('SELECT path FROM clips WHERE video_id!=? AND path IS NOT NULL',(vid,)):
        if not row['path']: continue
        other = Path(row['path']).resolve()
        if any(p == other or p in other.parents for p in dirs) or other in paths:
            raise DeleteBlocked('Datei wird noch von einem anderen Video verwendet.')
    # Preserve exported or external paths. Only managed files are removed.
    files = sum(p.is_file() for p in set(paths)) + sum(p.is_file() for folder in dirs for p in folder.rglob('*'))
    # Update database first, but commit only after successful filesystem work.
    if d.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='send_queue'").fetchone():
        d.conn.execute('DELETE FROM send_queue WHERE clip_id IN (SELECT id FROM clips WHERE video_id=?)',(vid,))
    for table in ('uploads','clip_translations','clip_feedback'):
        d.conn.execute('DELETE FROM '+table+' WHERE clip_id IN (SELECT id FROM clips WHERE video_id=?)',(vid,))
    d.conn.execute('DELETE FROM clips WHERE video_id=?',(vid,))
    d.conn.execute('DELETE FROM rejections WHERE video_id=?',(vid,))
    d.conn.execute('DELETE FROM videos WHERE video_id=?',(vid,))
    for p in dirs: shutil.rmtree(p)
    for p in set(paths): p.unlink(missing_ok=True)
    return len(clip_ids), files


def delete_library_video(d, root, vid):
    root = Path(root).resolve()
    with MEDIA_LOCK, LOCK:
        d.conn.execute('BEGIN IMMEDIATE')
        try:
            protected, unknown = _protection(d,root)
            if unknown: raise DeleteBlocked('Ein laufender Auftrag konnte nicht sicher zugeordnet werden.')
            _delete_video_locked(d,root,vid,protected)
            d.conn.commit()
        except Exception:
            d.conn.rollback()
            raise
    return {'deleted':vid}


@contextmanager
def _try_context_lock():
    acquired = LOCK.acquire(blocking=False)
    try:
        yield acquired
    finally:
        if acquired: LOCK.release()


def _count_remaining(folder, root):
    """Count surviving managed files without following symlinks/junctions."""
    try:
        _owned(root,folder)
        if not folder.exists(): return 0
        if not folder.is_dir(): return 1
        return sum(_count_remaining(child,root) for child in folder.iterdir())
    except (OSError,ValueError):
        return 1


def delete_all_library_media(d, root, active_sessions=(), importing=False):
    """Delete independent videos, never stop the queue. An unresolved job or
    filesystem error is handled conservatively, without deleting its inputs."""
    root = Path(root).resolve()
    result = dict(videos_deleted=0, clips_deleted=0, files_deleted=0,
                  videos_skipped=0, clips_skipped=0, files_skipped=0,
                  skipped=[], orphan_cleanup_deferred=False)
    with MEDIA_LOCK, _try_context_lock() as context_acquired:
        importing = importing or not context_acquired
        # A writer lock covers the protection snapshot and deletes. Savepoints
        # isolate individual videos; queued jobs cannot be claimed mid-delete.
        d.conn.execute('BEGIN IMMEDIATE')
        try:
            protected, unknown = _protection(d,root)
            videos = list(d.conn.execute('SELECT video_id FROM videos ORDER BY video_id'))
            for row in videos:
                vid = row['video_id']
                n = d.conn.execute('SELECT COUNT(*) FROM clips WHERE video_id=?',(vid,)).fetchone()[0]
                d.conn.execute('SAVEPOINT delete_one')
                try:
                    if unknown: raise DeleteBlocked('Auftrag konnte nicht sicher zugeordnet werden.')
                    clips, files = _delete_video_locked(d,root,vid,protected,active_sessions,importing)
                    result['videos_deleted'] += 1
                    result['clips_deleted'] += clips
                    result['files_deleted'] += files
                except (DeleteBlocked, OSError, ValueError) as exc:
                    d.conn.execute('ROLLBACK TO delete_one')
                    result['videos_skipped'] += 1
                    result['clips_skipped'] += n
                    result['skipped'].append({'video_id':vid,'reason':str(exc)})
                finally:
                    d.conn.execute('RELEASE delete_one')
            # Unowned scratch files may belong to a renderer/prefetcher not yet
            # represented by a clip row. Only sweep these if no owner can be
            # harmed. Known, unrelated library videos were removed above.
            if protected or unknown or result['videos_skipped'] or importing:
                result['orphan_cleanup_deferred'] = True
            else:
                def sweep(folder):
                    try:
                        _owned(root,folder)
                        if not folder.exists(): return
                        for child in folder.iterdir():
                            try:
                                _owned(root,child)
                                if child.is_dir():
                                    sweep(child)
                                    if not any(child.iterdir()): child.rmdir()
                                elif child.is_file():
                                    child.unlink(); result['files_deleted'] += 1
                            except (OSError,ValueError): result['files_skipped'] += 1
                    except (OSError,ValueError): result['files_skipped'] += 1
                for name in ('downloads','clips','transcripts','voice_profiles','previews','live-context'):
                    sweep(root/name)
            # Old, unregistered TS files from unrelated stopped sessions
            # can still be removed while a normal video is being rendered.
            # Keep every session that is active, importing, or needed by a
            # known job (including contextual renders and adjacent blocks).
            live = root/'live-recordings'
            session_guard = set(active_sessions)
            for vid in protected | d.known_video_ids():
                match = BLOCK.fullmatch(vid)
                if match: session_guard.add(match[1])
                alias = ALIAS.fullmatch(vid)
                if alias:
                    try:
                        from server.live_context import read_manifest
                        session_guard.add(read_manifest(root,alias[1])['session'])
                    except (OSError,ValueError,KeyError,TypeError):
                        unknown = True
            if live.is_dir() and not unknown and not importing:
                try: _owned(root,live)
                except (OSError,ValueError): pass
                else:
                    for folder in live.iterdir():
                        if not re.fullmatch(r'[0-9a-f]{32}',folder.name) or folder.name in session_guard: continue
                        try:
                            _owned(root,folder)
                            if not folder.is_dir(): continue
                            for raw in folder.glob('part-*.ts'):
                                if not re.fullmatch(r'part-\d{5,}\.ts',raw.name): continue
                                try:
                                    _owned(root,raw)
                                    if raw.is_file(): raw.unlink(); result['files_deleted'] += 1
                                except (OSError,ValueError): pass
                        except (OSError,ValueError): pass
            # Count files left behind rather than reporting a misleading zero
            # when protected videos or orphaned temporary files remain.
            result['files_skipped'] = sum(_count_remaining(root/name,root) for name in ('downloads','clips','transcripts','voice_profiles','previews','live-context'))
            try:
                _owned(root,live)
                if live.is_dir():
                    for folder in live.iterdir():
                        if not re.fullmatch(r'[0-9a-f]{32}',folder.name): continue
                        try:
                            _owned(root,folder)
                            if folder.is_dir():
                                result['files_skipped'] += sum(bool(re.fullmatch(r'part-\d{5,}\.ts',p.name)) for p in folder.iterdir())
                        except (OSError,ValueError): result['files_skipped'] += 1
            except (OSError,ValueError): result['files_skipped'] += 1
            d.conn.commit()
        except Exception:
            d.conn.rollback()
            raise
    return result
