import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient
from starlette.staticfiles import StaticFiles
from server.browser_web import BrowserGuard, WEB_LAN_RELEASE

class LanUpdate(unittest.TestCase):
    def test_old_login_and_fresh_index(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {'KITTY_WEB_LAN':'1','KITTY_WEB_LAN_PASSWORD':'old'}):
            Path(d,'index.html').write_text('<html>Kitty original frontend</html>')
            app=FastAPI();app.add_middleware(BrowserGuard)
            @app.get('/queue')
            def queue(): return {'ok':True}
            @app.websocket('/ws')
            async def ws(s:WebSocket):
                await s.accept();await s.send_text('ok');await s.close()
            app.mount('/',StaticFiles(directory=d,html=True))
            c=TestClient(app,base_url='http://192.168.178.20:43116',client=('192.168.178.42',50000))
            r=c.get('/?lan=018',headers={'If-None-Match':'*','Cookie':'kitty_web=old'})
            self.assertEqual(r.status_code,200);self.assertIn('Kitty original frontend',r.text)
            self.assertEqual(r.headers['x-lokalshorts-web'],WEB_LAN_RELEASE)
            self.assertIn('no-store',r.headers['cache-control'])
            for method in ('GET','POST'):
                r=c.request(method,'/web-login',follow_redirects=False)
                self.assertEqual(r.status_code,303);self.assertEqual(r.headers['location'],'/?lan=018')
                self.assertIn('Max-Age=0',r.headers['set-cookie'])
            self.assertEqual(c.get('/browser/lan-mode').json(),{'version':'0.1.8','lan':True,'password_required':False})
            self.assertEqual(c.get('/queue').json(),{'ok':True})
            with c.websocket_connect('ws://192.168.178.20:43116/ws',headers={'Origin':'http://192.168.178.20:43116'}) as w:
                self.assertEqual(w.receive_text(),'ok')
            self.assertEqual(c.get('/web-login',headers={'Origin':'https://evil.example'}).status_code,403)
            outsider=TestClient(app,base_url='http://192.168.178.20:43116',client=('8.8.8.8',50000))
            self.assertEqual(outsider.get('/browser/lan-mode').status_code,403)
    def test_local_only(self):
        with patch.dict(os.environ, {'KITTY_WEB_LAN':'0','KITTY_WEB_LAN_PASSWORD':'old'}):
            app=FastAPI();app.add_middleware(BrowserGuard)
            c=TestClient(app,base_url='http://127.0.0.1:43116',client=('127.0.0.1',50000))
            self.assertEqual(c.get('/browser/lan-mode').json()['lan'],False)
            outsider=TestClient(app,base_url='http://127.0.0.1:43116',client=('192.168.178.42',50000))
            self.assertEqual(outsider.get('/web-login').status_code,403)
