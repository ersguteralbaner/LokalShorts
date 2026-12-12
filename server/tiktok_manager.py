"""Local-only TikTok staging and publishing via the external autotok package.
No automatic retry after publishing starts: a lost response may mean a post exists.
"""
import ipaddress
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

VERSION = '2.1.0'


def require_local(request: Request):
    try:
        peer = ipaddress.ip_address(request.client.host)
        if getattr(peer, 'ipv4_mapped', None):
            peer = peer.ipv4_mapped
        allowed = peer.is_loopback and request.url.hostname in ('localhost', '127.0.0.1', '::1')
    except (AttributeError, ValueError):
        allowed = False
    if not allowed:
        raise HTTPException(403, 'TikTok Manager ist nur am PC über localhost verfügbar.')
    if request.method != 'GET' and request.headers.get('x-localshorts-tiktok') != '1':
        raise HTTPException(403, 'Ungültige Anfrage.')


class AccountIn(BaseModel):
    name: str = Field(pattern=r'^[A-Za-z0-9_-]{1,48}$')


class AddIn(BaseModel):
    clip_ids: list[int] = Field(min_length=1, max_length=100)


class PostIn(BaseModel):
    account: str = Field(pattern=r'^[A-Za-z0-9_-]{1,48}$')
    caption: str = Field(min_length=1, max_length=2200)
    visibility: Literal['private', 'public'] = 'private'
    schedule: str = ''
    allow_comment: bool = True
    allow_duet: bool = False
    allow_stitch: bool = False
    ai_label: bool = False


def schedule_value(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError()
        seconds = (dt - datetime.now(timezone.utc)).total_seconds()
        # Conservative account-independent range; allow a small processing buffer.
        if not 960 <= seconds <= 864000:
            raise ValueError()
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise HTTPException(400, 'Zeitplanung: 16 Minuten bis 10 Tage in der Zukunft.')


def caption_for(clip):
    title = clip['title'] or clip['hook'] or f"Clip {clip['id']}"
    try:
        tags = json.loads(clip['hashtags'] or '[]')
        tags = ' '.join('#' + t.strip().lstrip('#').replace(' ', '') for t in tags if isinstance(t, str) and t.strip().lstrip('#')) if isinstance(tags, list) else ''
    except (ValueError, TypeError):
        tags = ''
    return (title + ('\n\n' + tags if tags else ''))[:2200]


# Run the SDK in its own virtual environment; structured result, no credentials
# or SDK diagnostics are returned to the browser. The path is never user supplied.
SDK_UPLOAD = '''import autotok, json, sys
from datetime import datetime
p=json.load(sys.stdin)
try:
    client=autotok.Client.from_account(p['account'])
    result=client.upload(p['path'],p['caption'],schedule=datetime.fromisoformat(p['schedule']) if p['schedule'] else None,visibility=p['visibility'],allow_comment=p['allow_comment'],allow_duet=p['allow_duet'],allow_stitch=p['allow_stitch'],ai_label=p['ai_label'])
    print('LS_RESULT:'+json.dumps({'ok':True,'video_id':str(result.video_id or '')}))
except Exception as e:
    print('LS_RESULT:'+json.dumps({'ok':False,'safe':getattr(e,'retryable',False) is True,'kind':type(e).__name__}))
'''


class Manager:
    def __init__(self, data_dir, db):
        self.root = Path(data_dir) / 'tiktok_manager'
        self.root.mkdir(parents=True, exist_ok=True)
        self.data_dir = Path(data_dir).resolve()
        self.db = db
        self.lock = threading.RLock()
        self.activity = ''
        self.notice = ''
        self.env = self.root / 'venv'
        self.python = self.env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        self.marker = self.root / 'ready.txt'
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS accounts(name TEXT PRIMARY KEY, status TEXT NOT NULL)')
            c.execute('''CREATE TABLE IF NOT EXISTS jobs(clip_id INTEGER PRIMARY KEY, title TEXT NOT NULL, caption TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'staged', options TEXT NOT NULL DEFAULT '{}', video_id TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '')''')
            c.execute("UPDATE jobs SET status='check', error='Upload unterbrochen. TikTok vor einem erneuten Upload prüfen.' WHERE status='running'")
            c.execute("UPDATE jobs SET status='staged' WHERE status='queued'")
            c.execute("UPDATE accounts SET status='check' WHERE status='login'")

    def connect(self):
        c = sqlite3.connect(self.root / 'queue.sqlite3', timeout=15)
        c.row_factory = sqlite3.Row
        return c

    def ready(self):
        return self.python.is_file() and self.marker.is_file() and self.marker.read_text().strip() == VERSION

    def run(self, args, timeout, input=None):
        env = dict(os.environ)
        env['AUTOTOK_BROWSER'] = 'local'
        env['PYTHONUTF8'] = '1'
        return subprocess.run([str(x) for x in args], cwd=self.root, env=env, input=input, text=True, encoding='utf-8', errors='replace', stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, shell=False)

    def start(self, name, fn):
        with self.lock:
            if self.activity:
                raise HTTPException(409, 'TikTok Manager ist beschäftigt.')
            self.activity, self.notice = name, ''
            def task():
                try:
                    fn()
                except Exception:
                    self.notice = 'Vorgang fehlgeschlagen. Bitte erneut prüfen.'
                finally:
                    with self.lock:
                        self.activity = ''
            threading.Thread(target=task, daemon=True).start()

    def setup(self):
        self.marker.unlink(missing_ok=True)
        if not self.python.is_file():
            if self.run([sys.executable, '-m', 'venv', self.env], 180).returncode:
                raise RuntimeError('venv')
        if self.run([self.python, '-m', 'pip', 'install', '--disable-pip-version-check', '--index-url', 'https://pypi.org/simple', f'autotok=={VERSION}'], 600).returncode:
            raise RuntimeError('pip')
        if self.run([self.python, '-m', 'autotok', 'install-browser'], 600).returncode:
            raise RuntimeError('browser')
        self.marker.write_text(VERSION)
        self.notice = 'Autotok ist installiert.'

    def account(self, name, login):
        if not self.ready():
            raise HTTPException(409, 'Zuerst Autotok installieren.')
        def work():
            status = 'check'
            try:
                if login:
                    with self.connect() as c:
                        c.execute("INSERT INTO accounts VALUES (?, 'login') ON CONFLICT(name) DO UPDATE SET status='login'", (name,))
                    if self.run([self.python, '-m', 'autotok', 'login', '-n', name, '--force'], 300).returncode:
                        return
                if self.run([self.python, '-m', 'autotok', 'accounts', 'check', name], 120).returncode == 0:
                    status = 'ready'
            finally:
                with self.connect() as c:
                    c.execute('INSERT INTO accounts VALUES (?,?) ON CONFLICT(name) DO UPDATE SET status=excluded.status', (name,status))
                self.notice = 'Konto verbunden.' if status == 'ready' else 'Anmeldung nicht bestätigt. Bitte erneut anmelden.'
        self.start('login' if login else 'check', work)

    def clip_path(self, clip_id):
        d = self.db()
        try:
            row = d.get_clip(clip_id)
        finally:
            d.close()
        if row is None or not row['path']:
            raise HTTPException(404, 'Clip fehlt.')
        path = Path(row['path']).resolve()
        if not path.is_file() or self.data_dir not in path.parents or path.suffix.lower() != '.mp4':
            raise HTTPException(400, 'Fertige MP4-Datei fehlt.')
        return row, path

    def add(self, ids):
        added, skipped = [], []
        with self.lock, self.connect() as c:
            for i in dict.fromkeys(ids):
                if c.execute('SELECT 1 FROM jobs WHERE clip_id=?', (i,)).fetchone():
                    skipped.append(i); continue
                try:
                    row, path = self.clip_path(i)
                except HTTPException:
                    skipped.append(i); continue
                c.execute('INSERT INTO jobs(clip_id,title,caption) VALUES (?,?,?)', (i,row['title'] or row['hook'] or f'Clip {i}',caption_for(row)))
                added.append(i)
        return {'added': added, 'skipped': skipped}

    def snapshot(self):
        with self.lock, self.connect() as c:
            return {'installed':self.ready(),'activity':self.activity,'notice':self.notice,
                    'accounts':[dict(r) for r in c.execute('SELECT * FROM accounts ORDER BY name')],
                    'items':[dict(r) for r in c.execute('SELECT * FROM jobs ORDER BY rowid DESC')]}

    def prepare(self, clip_id, options):
        with self.lock, self.connect() as c:
            if not self.ready():
                raise HTTPException(409,'Autotok installieren.')
            if not c.execute("SELECT 1 FROM accounts WHERE name=? AND status='ready'",(options.account,)).fetchone():
                raise HTTPException(409,'Konto zuerst verbinden und prüfen.')
            row = c.execute('SELECT status FROM jobs WHERE clip_id=?',(clip_id,)).fetchone()
            if not row or row['status'] not in ('staged','failed'):
                raise HTTPException(409,'Clip ist bereits in Arbeit oder muss auf TikTok geprüft werden.')
            self.clip_path(clip_id)
            payload = options.model_dump()
            payload['schedule'] = schedule_value(options.schedule) or ''
            c.execute("UPDATE jobs SET status='queued',caption=?,options=?,error='' WHERE clip_id=?",(options.caption,json.dumps(payload),clip_id))

    def publish(self):
        def work():
            while True:
                with self.lock, self.connect() as c:
                    row = c.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
                    if row is None:
                        break
                    i = row['clip_id']
                    c.execute("UPDATE jobs SET status='running' WHERE clip_id=?",(i,))
                status, video_id, error = 'check','','Unklarer Upload-Status. Auf TikTok prüfen; kein automatischer Wiederholungsversuch.'
                try:
                    payload = json.loads(row['options'])
                    _, path = self.clip_path(i)
                    if payload['schedule']:
                        schedule_value(payload['schedule'])
                    payload['path'] = str(path)
                except (HTTPException, ValueError, KeyError):
                    status, error = 'failed','Datei oder Zeitplanung ungültig. Kein Upload gestartet.'
                else:
                    try:
                        result = self.run([self.python,'-c',SDK_UPLOAD], 900, json.dumps(payload))
                        lines = [l[10:] for l in result.stdout.splitlines() if l.startswith('LS_RESULT:')]
                        answer = json.loads(lines[-1]) if lines else {}
                        if result.returncode == 0 and answer.get('ok') is True:
                            status,video_id,error = ('scheduled' if payload['schedule'] else 'sent'),str(answer.get('video_id','')),''
                        elif answer.get('safe') is True:
                            status,error = 'failed','Upload vor Veröffentlichung fehlgeschlagen. Konto prüfen; manuell erneut versuchen.'
                    except Exception:
                        pass
                with self.connect() as c:
                    c.execute('UPDATE jobs SET status=?,video_id=?,error=? WHERE clip_id=?',(status,video_id,error,i))
                # Stop the batch at any error: don't send subsequent clips with a broken session.
                if status in ('check','failed'):
                    self.notice = 'Warteschlange angehalten. Upload-Status prüfen.'
                    break
        self.start('upload', work)


def install(app, *, db, data_dir):
    m = Manager(data_dir, db)
    r = APIRouter(prefix='/tiktok-manager', dependencies=[Depends(require_local)])
    @r.get('')
    def state(): return m.snapshot()
    @r.post('/setup')
    def setup(): m.start('setup', m.setup); return {'ok':True}
    @r.post('/login')
    def login(body: AccountIn): m.account(body.name, True); return {'ok':True}
    @r.post('/check')
    def check(body: AccountIn): m.account(body.name, False); return {'ok':True}
    @r.post('/add')
    def add(body: AddIn): return m.add(body.clip_ids)
    @r.post('/items/{clip_id}/prepare')
    def prepare(clip_id: int, body: PostIn): m.prepare(clip_id,body); return {'ok':True}
    @r.post('/start')
    def start(): m.publish(); return {'ok':True}
    @r.delete('/items/{clip_id}')
    def remove(clip_id: int):
        with m.lock, m.connect() as c:
            # Keep upload history, including ambiguous results, to prevent duplicates.
            if not c.execute("DELETE FROM jobs WHERE clip_id=? AND status IN ('staged','failed','queued')",(clip_id,)).rowcount:
                raise HTTPException(409,'Upload-Verlauf kann nicht entfernt werden.')
        return {'ok':True}
    app.include_router(r)
