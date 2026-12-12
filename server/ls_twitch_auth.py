"""Local read-only Twitch OAuth device flow. Tokens never go to the browser."""
import ctypes
import json
import os
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

BASE = 'https://id.twitch.tv/oauth2/'
SCOPE = 'chat:read'

class OAuthError(Exception):
    def __init__(self, status, message=''):
        self.status, self.message = status, message
        super().__init__('Twitch-Anmeldung fehlgeschlagen')

def request(endpoint, params=None, token=None):
    headers = {'Accept':'application/json'}
    if token: headers['Authorization'] = 'OAuth '+token
    if params is not None: headers['Content-Type'] = 'application/x-www-form-urlencoded'
    req = Request(BASE+endpoint, data=urlencode(params).encode() if params is not None else None, headers=headers)
    try:
        with urlopen(req, timeout=12) as res: return json.load(res)
    except HTTPError as exc:
        try: message = str(json.load(exc).get('message',''))
        except Exception: message = ''
        raise OAuthError(exc.code, message) from None
    except (OSError, ValueError, URLError):
        raise OAuthError(0) from None

def dpapi(data, decrypt=False):
    if os.name != 'nt': return data
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_ubyte))]
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    src = Blob(len(data), buf); dst = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    fun = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    fun.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fun.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]; kernel.LocalFree.restype = ctypes.c_void_p
    if not fun(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError('Windows-Datenschutz (DPAPI) fehlgeschlagen.')
    try: return ctypes.string_at(dst.pbData, dst.cbData)
    finally: kernel.LocalFree(dst.pbData)

class TwitchAuth:
    def __init__(self, path):
        self.path = path; self.lock = threading.RLock(); self.data = {}; self.pending = None
        self.note = ''; self.next_check = 0; self.revision = 0
        try:
            if path.exists(): self.data = json.loads(dpapi(path.read_bytes(), True))
        except (OSError, ValueError, TypeError): self.note = 'Gespeicherte Anmeldung nicht lesbar. Bitte neu verbinden.'
        if not isinstance(self.data,dict): self.data = {}
    def save(self, data):
        raw = dpapi(json.dumps(data).encode())
        tmp = self.path.with_suffix('.tmp')
        try:
            fd = os.open(tmp, os.O_WRONLY|os.O_CREAT|os.O_TRUNC, 0o600)
            with os.fdopen(fd,'wb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
            tmp.replace(self.path)
        except OSError:
            try: tmp.unlink(missing_ok=True)
            except OSError: pass
            raise ValueError('Twitch-Anmeldung konnte nicht lokal gespeichert werden.') from None
        self.data = data
    def credentials(self):
        with self.lock:
            if self.data.get('access_token') and self.data.get('login'):
                return self.data['login'],self.data['access_token']
            if not self.data.get('disabled'):
                user,token = os.getenv('LOKALSHORTS_TWITCH_USER'),os.getenv('LOKALSHORTS_TWITCH_TOKEN')
                if user and token: return user,token.removeprefix('oauth:')
            return None
    def status(self):
        with self.lock:
            creds = self.credentials(); p = self.pending
            return {'connected':bool(creds),'login':creds[0] if creds else '', 'legacy':bool(creds and not self.data.get('access_token')),
                    'client_id':self.data.get('client_id',''), 'message':self.note,
                    'pending':{'code':p['user_code'],'url':p['verification_uri'],'expires_in':max(0,int(p['deadline']-time.monotonic()))} if p else None}
    def begin(self, client_id):
        client_id = str(client_id or '').strip()
        if not re.fullmatch(r'[A-Za-z0-9]{10,100}',client_id): raise ValueError('Bitte eine gültige Twitch-Client-ID eingeben.')
        with self.lock:
            if self.pending: raise ValueError('Eine Anmeldung läuft bereits. Bitte zuerst abbrechen.')
            try: result = request('device',{'client_id':client_id,'scopes':SCOPE})
            except OAuthError: raise ValueError('Twitch konnte keinen Gerätecode erstellen. Client-ID und öffentlichen App-Typ prüfen.') from None
            try:
                url = urlsplit(result['verification_uri'])
                if url.scheme!='https' or url.hostname not in ('www.twitch.tv','twitch.tv') or url.username or url.password: raise ValueError()
                interval=max(5,int(result['interval'])); deadline=time.monotonic()+min(3600,int(result['expires_in']))
                if not result['device_code'] or not result['user_code']: raise ValueError()
            except (KeyError,ValueError,TypeError): raise ValueError('Ungültige Gerätecode-Antwort von Twitch.') from None
            self.pending = dict(result,client_id=client_id,interval=interval,deadline=deadline,next=time.monotonic()+interval)
            self.note='Warte auf Freigabe bei Twitch.'
            return self.status()
    def cancel(self):
        with self.lock:
            self.pending=None; self.note='Anmeldung abgebrochen.'; return self.status()
    def disconnect(self):
        with self.lock:
            old=self.data; self.save({'client_id':old.get('client_id',''),'disabled':True}); self.pending=None; self.revision+=1
            self.note='Lokal getrennt.'
            if old.get('access_token'):
                try: request('revoke',{'client_id':old['client_id'],'token':old['access_token']})
                except OAuthError: self.note='Lokal getrennt. Twitch-Freigabe bei Bedarf im Twitch-Konto entfernen.'
            return self.status()
    def _accept(self, tokens, client_id, login=None):
        access=tokens['access_token']; refresh=tokens['refresh_token']
        if not login:
            info=request('validate',token=access)
            if info.get('client_id')!=client_id or SCOPE not in info.get('scopes',[]): raise OAuthError(400)
            login=info['login']
        if not re.fullmatch(r'[A-Za-z0-9_]+',login) or not re.fullmatch(r'[A-Za-z0-9]+',access) or not refresh: raise ValueError('Ungültige Twitch-Anmeldedaten.')
        self.save({'client_id':client_id,'login':login,'access_token':access,'refresh_token':refresh,
                   'expires_at':time.time()+int(tokens['expires_in']),'disabled':True})
        self.revision+=1; self.next_check=time.monotonic()+max(0,min(3600,int(tokens['expires_in'])-60)); self.note='Twitch verbunden · nur Chat lesen.'
    def _refresh(self):
        try:
            tokens=request('token',{'client_id':self.data['client_id'],'grant_type':'refresh_token','refresh_token':self.data['refresh_token']})
            # Keep rotated refresh token immediately; validation on the next scheduled check.
            self._accept(tokens,self.data['client_id'],self.data['login'])
        except OAuthError as e:
            if e.status in (400,401,403):
                self.save({'client_id':self.data['client_id'],'disabled':True}); self.revision+=1; self.note='Twitch-Anmeldung abgelaufen. Bitte erneut verbinden.'
            else: self.next_check=time.monotonic()+60; self.note='Twitch vorübergehend nicht erreichbar. Erneuter Versuch folgt.'
    def auth_failed(self, token):
        with self.lock:
            if token==self.data.get('access_token'): self.next_check=0
    def tick(self):
        with self.lock:
            now=time.monotonic(); p=self.pending
            if p and now>=p['deadline']:
                self.pending=None; self.note='Gerätecode abgelaufen. Bitte erneut anmelden.'
            elif p and now>=p['next']:
                p['next']=now+p['interval']
                try:
                    tokens=request('token',{'client_id':p['client_id'],'scopes':SCOPE,'device_code':p['device_code'],'grant_type':'urn:ietf:params:oauth:grant-type:device_code'})
                    self._accept(tokens,p['client_id']); self.pending=None
                except OAuthError as e:
                    if e.message=='slow_down' or e.status==429: p['interval']+=5; p['next']=now+p['interval']
                    elif e.message=='authorization_pending' or e.status==0 or e.status>=500: pass
                    else: self.pending=None; self.note='Twitch-Anmeldung nicht abgeschlossen. Bitte erneut versuchen.'
                except (KeyError,ValueError,TypeError,OSError):
                    self.pending=None; self.note='Twitch-Anmeldung konnte nicht gespeichert oder geprüft werden.'
            if not self.data.get('access_token') or now<self.next_check: return
            if time.time()>=self.data.get('expires_at',0)-60:
                self._refresh(); return
            try:
                info=request('validate',token=self.data['access_token'])
                if info.get('client_id')!=self.data['client_id'] or info.get('login')!=self.data['login'] or SCOPE not in info.get('scopes',[]):
                    self.save({'client_id':self.data['client_id'],'disabled':True}); self.revision+=1; self.note='Twitch-Berechtigung geändert. Bitte erneut verbinden.'
                else: self.next_check=now+max(0,min(3600,self.data.get('expires_at',0)-time.time()-60)); self.note='Twitch verbunden · nur Chat lesen.'
            except OAuthError as e:
                if e.status==401: self._refresh()
                else: self.next_check=now+60; self.note='Twitch-Prüfung vorübergehend nicht verfügbar.'
    def run(self, stop):
        while not stop.is_set():
            try: self.tick()
            except (ValueError,KeyError,TypeError,OSError):
                with self.lock: self.next_check=time.monotonic()+60; self.note='Twitch-Anmeldung konnte nicht aktualisiert werden.'
            stop.wait(2)
