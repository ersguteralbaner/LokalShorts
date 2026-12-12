"""Optional read-only chat collection; only counts, never stores identities or messages."""
import collections
import json
import os
import re
import socket
import ssl
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

REACTION=re.compile(r'\b(?:lol|lmao|rofl|wtf|haha\w*|lule|omegalul|lul|pog\w*|omg|krass|hahaha\w*)\b|[😂🤣😱]',re.I)

class ChatSignals:
    def __init__(self,auth=None,archive=None):
        self.auth=auth
        self.lock=threading.Lock(); self.events=collections.deque(maxlen=60000); self.status='Nicht verbunden'; self.buckets={}
        self.archive=Path(archive) if archive else None; self.anchor=None; self.last_flush=0.; self.activity={}; self.dirty=False; self.anonymous=0; self.write_lock=threading.Lock()
    def record(self,text,now=None,author=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            reaction=bool(REACTION.search(text))
            self.events.append((now,reaction))
            bucket=self.buckets.setdefault(int(now),[0,0]); bucket[0]+=1; bucket[1]+=int(reaction)
            while self.buckets and next(iter(self.buckets))<now-43200: self.buckets.pop(next(iter(self.buckets)))
            while self.events and self.events[0][0]<now-600: self.events.popleft()
            # Keep only anonymous per-bin counts for disk; author set in RAM for current bin.
            key=int(now//10)*10
            b=self.activity.setdefault(key,[0,0,0,set()]); b[0]+=1;b[2]+=int(reaction)
            if author:
                if author not in b[3]: b[1]+=1; b[3].add(author)
            else: b[1]+=1
            for k in (key-10,key-20):
                if k in self.activity: self.activity[k][3].clear()
            self.dirty=True
        if self.archive and now-self.last_flush>=10: self.flush()
    def set_anchor(self,anchor):
        with self.lock: self.anchor=anchor; self.dirty=True
    def flush(self,force=False):
        if not self.archive: return
        from server.localshorts_addons import atomic as atomic_json
        with self.write_lock:
            with self.lock:
                if self.anchor is None or (not self.dirty and not force): return
                now=time.monotonic()
                if not force and now-self.last_flush<10: return
                rows=[[round(t-self.anchor,3),n,u,r] for t,(n,u,r,_) in sorted(self.activity.items())]
                self.dirty=False; self.last_flush=now
            try: atomic_json(self.archive,dict(version=1,bins=rows))
            except OSError:
                with self.lock: self.dirty=True
    def snapshot(self,now=None):
        now=time.monotonic() if now is None else now
        with self.lock:
            recent=[(t,r) for t,r in self.events if now-30<=t<=now]
            older=sum(now-150<=t<now-30 for t,r in self.events)/4
            reactions=sum(r for t,r in recent); count=len(recent)
            burst=count>=5 and (count>=max(8,older*2.5) or reactions>=max(4,count*.4))
            peak=recent[-1][0] if burst else None
            return dict(status=self.status,messages=count,reactions=reactions,burst=burst,peak=peak)
    def run(self,url,stop):
        twitch=urlsplit(url).hostname=='www.twitch.tv'
        while not stop.is_set():
            creds = self.twitch_credentials() if twitch else None
            if not (creds if twitch else os.getenv('LOKALSHORTS_YOUTUBE_API_KEY')):
                self.status='Chat optional · Zugangsdaten fehlen'
                if stop.wait(3 if twitch else 30): break
                continue
            try:
                if twitch: self.twitch(url,stop)
                else: self.youtube(url,stop)
            except Exception:
                self.status='Chat nicht verfügbar · Aufnahme läuft weiter'
                if stop.wait(10 if twitch else 60): break
    def twitch_credentials(self):
        if self.auth: return self.auth.credentials()
        user,token=os.getenv('LOKALSHORTS_TWITCH_USER'),os.getenv('LOKALSHORTS_TWITCH_TOKEN')
        return (user,token.removeprefix('oauth:')) if user and token else None
    def twitch(self,url,stop):
        creds=self.twitch_credentials()
        if not creds: return
        user,token=creds
        if not re.fullmatch(r'[A-Za-z0-9_]+',user) or not re.fullmatch(r'[A-Za-z0-9]+',token): raise ValueError('Chat credentials')
        channel=urlsplit(url).path.strip('/')
        with socket.create_connection(('irc.chat.twitch.tv',6697),timeout=10) as raw:
            with ssl.create_default_context().wrap_socket(raw,server_hostname='irc.chat.twitch.tv') as sock:
                sock.settimeout(2); sock.sendall(f'PASS oauth:{token}\r\nNICK {user}\r\nJOIN #{channel}\r\n'.encode()); buffer=b''
                while not stop.is_set():
                    if self.twitch_credentials()!=creds:
                        self.status='Twitch-Chat verbindet neu'; return
                    try: data=sock.recv(65536)
                    except socket.timeout: continue
                    if not data: raise OSError('Chat disconnected')
                    buffer+=data
                    while b'\r\n' in buffer:
                        line,buffer=buffer.split(b'\r\n',1); line=line.decode('utf-8','replace')
                        if line.startswith('PING '): sock.sendall(('PONG '+line[5:]+'\r\n').encode())
                        if 'Login authentication failed' in line or 'Improperly formatted auth' in line:
                            if self.auth: self.auth.auth_failed(token)
                            raise ValueError('Chat auth')
                        if ' RECONNECT' in line: return
                        if ' 001 ' in line: self.status='Twitch-Chat verbunden'
                        if ' PRIVMSG #' in line:
                            self.status='Twitch-Chat verbunden'
                            author=line.split('!',1)[0].lstrip(':').lower()
                            self.record(line.split(' :',1)[-1],author=author)
    def youtube(self,url,stop):
        key=os.environ['LOKALSHORTS_YOUTUBE_API_KEY']; video=parse_qs(urlsplit(url).query)['v'][0]
        def get(endpoint,**params):
            with urlopen('https://www.googleapis.com/youtube/v3/'+endpoint+'?'+urlencode(dict(params,key=key)),timeout=15) as response: return json.load(response)
        chat=get('videos',part='liveStreamingDetails',id=video)['items'][0]['liveStreamingDetails']['activeLiveChatId']
        page=None
        while not stop.is_set():
            params=dict(part='snippet',liveChatId=chat,maxResults=200)
            if page: params['pageToken']=page
            result=get('liveChat/messages',**params)
            self.status='YouTube-Chat verbunden'
            if page:
                for item in result.get('items',[]): self.record(item['snippet'].get('displayMessage',''),author=item['snippet'].get('authorChannelId'))
            page=result.get('nextPageToken')
            if result.get('offlineAt') or not page:
                stop.wait(60); return
            if stop.wait(max(5,result.get('pollingIntervalMillis',5000)/1000)): return

