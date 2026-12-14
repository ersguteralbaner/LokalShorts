"""Same-origin browser transport for the unmodified Kitty React application."""
import ipaddress
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit
import shutil

from starlette.responses import HTMLResponse, PlainTextResponse, JSONResponse, RedirectResponse
from starlette.staticfiles import StaticFiles
from starlette.datastructures import Headers, MutableHeaders

WEB_LAN_RELEASE = "0.1.55"


# Restrict the password-free mode to actual private IP addresses, not every
# address Python happens to classify as non-global (documentation ranges etc.).
_LAN_NETWORKS = tuple(ipaddress.ip_network(n) for n in (
    '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', 'fc00::/7',
))


def permitted_address(value, lan=False):
    try:
        addr = ipaddress.ip_address(value)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return addr.is_loopback or (lan and any(addr in n for n in _LAN_NETWORKS))
    except (ValueError, TypeError):
        return False


def trusted_host(value, lan=None):
    if lan is None:
        lan = os.getenv('KITTY_WEB_LAN') == '1'
    try:
        host = urlsplit('http://' + value).hostname
        return host == 'localhost' or permitted_address(host, lan)
    except (ValueError, TypeError):
        return False


class BrowserGuard:
    def __init__(self, app):
        self.app = app
        self.lan = os.getenv('KITTY_WEB_LAN') == '1'

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get('host', '')
        origin = headers.get('origin')

        async def reject(message, status):
            if scope['type'] == 'websocket':
                await send({'type': 'websocket.close', 'code': 1008})
            else:
                await PlainTextResponse(message, status_code=status)(scope, receive, send)

        if not trusted_host(host, self.lan):
            return await reject('Invalid host', 400)
        if origin and origin not in ('http://' + host, 'https://' + host):
            return await reject('Cross-origin request refused', 403)
        if headers.get('sec-fetch-site') in ('cross-site', 'same-site'):
            return await reject('Cross-origin request refused', 403)
        peer = scope.get('client')
        if not peer or not permitted_address(peer[0], self.lan):
            return await reject('LAN access disabled or outside private network', 403)
        # No password or session cookie in LAN mode. The local network is the
        # trust boundary. Do not expose this server via port forwarding/proxy.
        if scope['type'] == 'http':
            path = scope.get('path', '')
            # Old bookmarks and cached login forms must never trap the user.
            if path == '/web-login':
                response = RedirectResponse('/?lan=019', status_code=303,
                                            headers={'Cache-Control': 'no-store'})
                response.delete_cookie('kitty_web', path='/')
                return await response(scope, receive, send)
            if path == '/browser/lan-mode':
                return await JSONResponse({'version': WEB_LAN_RELEASE,
                    'lan': self.lan, 'password_required': False},
                    headers={'Cache-Control': 'no-store'})(scope, receive, send)
            if path in ('/', '/index.html'):
                # No cached authentication page or stale index after updates.
                async def fresh_index(message):
                    if message['type'] == 'http.response.start':
                        h = MutableHeaders(scope=message)
                        h['Cache-Control'] = 'no-store, max-age=0'
                        h['X-LokalShorts-Web'] = WEB_LAN_RELEASE
                    await send(message)
                # Avoid a 304 that could cause an older index to be reused.
                scope = {**scope, 'headers': [(k,v) for k,v in scope['headers']
                         if k.lower() not in (b'if-none-match', b'if-modified-since')]}
                return await self.app(scope, receive, fresh_index)
        return await self.app(scope, receive, send)


def install(app,data_dir):
    from fastapi import Request, HTTPException
    from plugins.session import path as session_path
    root=Path(data_dir).resolve(); staging=root/'browser-imports'; staging.mkdir(parents=True,exist_ok=True)
    allowed={'.mp4','.mov','.mkv','.webm','.avi','.m4v','.ts','.mp3','.wav','.m4a','.aac','.ogg','.flac','.png','.jpg','.jpeg','.webp','.gif'}
    @app.post('/browser/upload')
    async def upload(request:Request,name:str):
        from core.paths import safe_name
        suffix=Path(name).suffix.lower()
        if not safe_name(name) or any(c in name for c in '<>:"|?*') or name.endswith((" ", ".")) or suffix not in allowed: raise HTTPException(400,'Unsupported file')
        folder=staging/secrets.token_hex(12);folder.mkdir();dest=folder/name
        try:
            size=0
            with dest.open('xb') as f:
                async for block in request.stream():
                    size+=len(block)
                    if size>30*1024**3 or shutil.disk_usage(folder).free<512*1024**2: raise HTTPException(413,'File too large or disk full')
                    f.write(block)
            if not size: raise HTTPException(400,'Empty file')
        except BaseException:
            shutil.rmtree(folder,ignore_errors=True);raise
        return {'path':str(dest)}
    @app.get('/browser/downloads')
    def downloads():
        p=root/'exports';p.mkdir(exist_ok=True);return {'path':str(p)}
    @app.get('/browser/session')
    def session():
        return JSONResponse({'secret':session_path(root).read_text(encoding='utf-8').strip()},headers={'Cache-Control':'no-store'})
    @app.get('/browser/export/{clip_id}')
    def export_download(clip_id:int):
        from core.state import StateDB
        from fastapi.responses import FileResponse
        d=StateDB(root/'state.db')
        try: row=d.get_clip(clip_id)
        finally:d.close()
        if not row or not row['path']:raise HTTPException(404,'Clip missing')
        p=Path(row['path']).resolve()
        if root not in p.parents or not p.is_file():raise HTTPException(404,'Clip missing')
        return FileResponse(p,filename=p.name,media_type='video/mp4')
    dist=Path(__file__).resolve().parents[1]/'ui'/'webdist'
    if dist.is_dir(): app.mount('/',StaticFiles(directory=dist,html=True),name='browser-ui')
    else:
        @app.get('/')
        def missing(): return HTMLResponse('<h2>Frontend fehlt – bitte Setup.cmd ausführen.</h2>',status_code=503)
