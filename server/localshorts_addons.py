"""Three narrow extensions for Clips Kitty 2.1.0; original analysis and editor stay in place."""
from __future__ import annotations

import copy
import csv
import json
import math
import re
import shutil
import subprocess as sp
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

DEFAULT_INTERVAL=20
LEGACY_INTERVAL=60
MIN_INTERVAL=5
MAX_INTERVAL=120
DEFAULT_CLIP_SECONDS=60
MIN_CLIP_SECONDS=10
MAX_CLIP_SECONDS=180
_UNSET = object()


class InvalidClipDuration(ValueError):
    pass


def clip_seconds(value):
    if isinstance(value,bool) or not isinstance(value,int) or not MIN_CLIP_SECONDS<=value<=MAX_CLIP_SECONDS:
        raise InvalidClipDuration("Die Cliplänge muss zwischen 10 und 180 Sekunden liegen.")
    return value


def validate_clip_span(minimum, maximum):
    clip_seconds(minimum)
    if maximum is not None and clip_seconds(maximum) < minimum:
        raise InvalidClipDuration("Die Mindestdauer darf die Höchstdauer nicht überschreiten.")


def offline_response(message):
    text=str(message or '').casefold()
    return any(s in text for s in ('no playable streams found','is offline','not currently live','not live','is not live','live event will begin','this live event will begin','premieres in'))


def interval_minutes(value):
    """New settings are explicit; existing recordings retain their original hour."""
    if isinstance(value,bool) or not isinstance(value,int) or not MIN_INTERVAL<=value<=MAX_INTERVAL:
        raise ValueError('Analyseintervall muss zwischen 5 und 120 Minuten liegen.')
    return value


def block_minutes(meta):
    return interval_minutes(meta.get('interval_minutes',LEGACY_INTERVAL))


def live_source(url):
    p=urlsplit(url.strip()); host=(p.hostname or '').lower(); path=p.path.strip('/')
    if p.scheme!='https' or p.username or p.password or p.port not in (None,443):
        raise ValueError('Nur HTTPS-Links von Twitch oder YouTube verwenden.')
    if host in ('twitch.tv','www.twitch.tv','m.twitch.tv') and re.fullmatch(r'[A-Za-z0-9_]{2,30}',path) and path not in ('videos','directory','downloads','settings'):
        return 'twitch',path
    if host in ('youtube.com','www.youtube.com','m.youtube.com','youtu.be'):
        vid = (parse_qs(p.query).get('v',[''])[0] if path=='watch' else path if host=='youtu.be' else path[5:] if path.startswith('live/') else '')
        if re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):return 'youtube',vid
        if re.fullmatch(r'@[\w.\-]{1,100}/live',path) or re.fullmatch(r'channel/UC[A-Za-z0-9_-]{22}/live',path):return 'youtube',path.rsplit('/live',1)[0]
    raise ValueError('Twitch-Kanal oder YouTube-Kanal mit /live bzw. YouTube /live/VIDEO-ID eingeben.')


def completed_blocks(folder,minutes=None):
    """Closed segments only; use the interval recorded at capture start.
    Stream copy can move boundaries by a few seconds to a keyframe.
    Partial tails remain on disk, without analysis."""
    if minutes is None:
        try: minutes=block_minutes(json.loads((folder/'session.json').read_text(encoding='utf-8')))
        except (OSError,ValueError,TypeError): minutes=LEGACY_INTERVAL
    minimum=interval_minutes(minutes)*60-5
    try:
        rows=list(csv.reader((folder/'blocks.csv').read_text(encoding='utf-8').splitlines()))
    except (OSError,ValueError,csv.Error):
        return []
    out=[]; seen=set()
    for r in rows:
        try:
            name=Path(r[0]).name; start,end=float(r[1]),float(r[2])
            if not re.fullmatch(r'part-\d{5,}\.ts',name) or name in seen or not math.isfinite(end-start) or end-start<minimum or not (folder/name).is_file():
                continue
            out.append((name,end-start)); seen.add(name)
        except (IndexError,ValueError):
            continue
    return out


def atomic(path,data):
    tmp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp'); tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8'); tmp.replace(path)


def expanded_edit(edit,old_duration,before,after):
    """Keep the old edit (including holes/mutes), add surrounding context.
    All ranges on Kitty's original timeline move with the source start."""
    if not isinstance(edit,dict):
        return edit
    e=copy.deepcopy(edit)
    if e.get('keep'):
        keep=[[float(a)+before,float(b)+before] for a,b in e['keep']]
        if before>0:
            keep.insert(0,[0,before])
        if after>0:
            keep.append([before+old_duration,before+old_duration+after])
        merged=[]
        for a,b in keep:
            if merged and a<=merged[-1][1]+.0001:
                merged[-1][1]=max(b,merged[-1][1])
            else:
                merged.append([a,b])
        e['keep']=merged
    if e.get('mutes'):
        e['mutes']=[[float(a)+before,float(b)+before] for a,b in e['mutes']]
    # MutedWord is an object with start/end in original clip seconds.
    for w in e.get('muted_words') or []:
        if isinstance(w,dict):
            for k in ('start','end'):
                if k in w: w[k]=float(w[k])+before
    return e


class LiveRecorder:
    def __init__(self,data_dir,db,worker,broadcaster,ffmpeg,ffprobe,queue):
        self.root=Path(data_dir)/'live-recordings'; self.root.mkdir(parents=True,exist_ok=True)
        self.data=Path(data_dir); self.db=db; self.worker=worker; self.events=broadcaster
        self.ffmpeg=ffmpeg; self.ffprobe=ffprobe; self.queue=queue
        self.lock=threading.RLock(); self.dispatch_lock=threading.Lock(); self.sessions={}; self.stop_all=threading.Event()
        self.dispatcher=None; self.last_error=''
        from server.ls_twitch_auth import TwitchAuth
        self.auth=TwitchAuth(self.root/'twitch-auth.dat')
        self.profiles_file=self.root/'profiles.json';self.profiles={};self.checking=set();self.next_check={};self.watch_status={};self.last_check={}
        try: self.profiles={p['id']:p for p in json.loads(self.profiles_file.read_text(encoding='utf-8'))}
        except (OSError,ValueError,TypeError,KeyError):pass

    def start_dispatcher(self):
        if self.dispatcher is None:
            self.dispatcher=threading.Thread(target=self._dispatch,daemon=True,name='ls-block-queue'); self.dispatcher.start()
            threading.Thread(target=self._watch,daemon=True,name='ls-watch').start()
            threading.Thread(target=self.auth.run,args=(self.stop_all,),daemon=True).start()

    def start(self,url,quality='best',mode='auto',captions=True,auto_start=True,transcript_only=False,minimum_hourly=1,watch_id=None,interval_minutes=DEFAULT_INTERVAL,min_clip_seconds=DEFAULT_CLIP_SECONDS,max_clip_seconds=None):
        minutes=block_minutes({'interval_minutes':interval_minutes})
        validate_clip_span(min_clip_seconds,max_clip_seconds)
        platform,channel=live_source(url)
        if platform=='twitch': url='https://www.twitch.tv/'+channel.lower()
        else: url='https://www.youtube.com/watch?v='+channel if re.fullmatch(r'[A-Za-z0-9_-]{11}',channel) else 'https://www.youtube.com/'+channel+'/live'
        if quality not in ('best','1080p,720p,best','720p,best','480p,best') or mode not in ('auto','podcast','gaming','vertical_live'):
            raise ValueError('Ungültige Aufnahmeoption.')
        with self.lock:
            if any(s['url']==url and not s['done'].is_set() for s in self.sessions.values()):
                raise ValueError('Dieser Kanal wird bereits aufgenommen.')
            if sum(not s['done'].is_set() for s in self.sessions.values())>=8:
                raise ValueError('Maximal acht gleichzeitige Aufnahmen.')
            sid=uuid.uuid4().hex; folder=self.root/sid; folder.mkdir()
            meta={'id':sid,'url':url,'platform':platform,'channel':channel,'mode':mode,'quality':quality,'captions':bool(captions),'auto_start':bool(auto_start),'started':datetime.now().isoformat(timespec='seconds'),'transcript_only':bool(transcript_only),'minimum_hourly':max(0,min(10,int(minimum_hourly))),'watch_id':watch_id,'interval_minutes':minutes,'min_clip_seconds':min_clip_seconds,'max_clip_seconds':max_clip_seconds}
            atomic(folder/'session.json',meta)
            s={**meta,'stop':threading.Event(),'done':threading.Event(),'status':'connecting','error':'','capture':None,'mux':None}
            self.sessions[sid]=s
            threading.Thread(target=self._record,args=(s,folder),daemon=True,name='ls-live-'+sid[:8]).start()
        return sid

    def _record(self,s,folder):
        a=b=None; chat=None; chat_stop=threading.Event(); chat_thread=None
        try:
            if shutil.disk_usage(folder).free < 2*1024**3:
                raise RuntimeError('Weniger als 2 GB freier Speicher.')
            capture_url=s['url']
            if s['platform']=='youtube':
                # Refuse finished videos in the live recorder, use the actual live ID.
                probe=sp.run([sys.executable,'-m','yt_dlp','--no-playlist','--skip-download','--dump-single-json','--socket-timeout','12','--retries','0',capture_url],capture_output=True,encoding='utf-8',timeout=50)
                if probe.returncode:raise RuntimeError('YouTube-Livestatus konnte nicht geprüft werden.')
                info=json.loads(probe.stdout)
                if not (info.get('is_live') or info.get('live_status')=='is_live'):raise RuntimeError('Dieser YouTube-Kanal ist gerade nicht live.')
                vid=info.get('id','')
                if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid):raise RuntimeError('Ungültige YouTube-Live-ID.')
                capture_url='https://www.youtube.com/watch?v='+vid
                actual_channel=str(info.get('channel') or info.get('uploader') or s['channel'])[:200]
                s['channel']=actual_channel
                meta=json.loads((folder/'session.json').read_text(encoding='utf-8'));meta['channel']=actual_channel;atomic(folder/'session.json',meta)
            if s['stop'].is_set() or self.stop_all.is_set():
                s['status']='stopped';return
            with (folder/'record.log').open('ab',buffering=0) as log:
                a=sp.Popen([sys.executable,'-m','streamlink','--stdout','--loglevel','warning',capture_url,s['quality']],stdout=sp.PIPE,stderr=log,stdin=sp.DEVNULL)
                b=sp.Popen([self.ffmpeg(),'-hide_banner','-loglevel','warning','-i','pipe:0','-map','0:v:0','-map','0:a:0?','-c','copy','-f','segment','-segment_time',str(block_minutes(s)*60),'-reset_timestamps','1','-segment_list','blocks.csv','-segment_list_type','csv','-segment_list_size','0','-segment_format','mpegts','part-%05d.ts'],cwd=folder,stdin=a.stdout,stdout=log,stderr=log)
                a.stdout.close(); s['capture']=a; s['mux']=b; s['status']='connecting'
                # Wait until actual media is present before anchoring chat time.
                while b.poll() is None and not s['stop'].is_set() and not self.stop_all.is_set():
                    if (folder/'part-00000.ts').exists():break
                    time.sleep(.25)
                if b.poll() is None and not s['stop'].is_set() and not self.stop_all.is_set():
                    s['status']='recording'
                    if s['platform']=='twitch':
                        from server.ls_chat_signals import ChatSignals
                        chat=ChatSignals(self.auth,folder/'chat-activity.json');chat.set_anchor(time.monotonic())
                        chat_thread=threading.Thread(target=chat.run,args=(s['url'],chat_stop),daemon=True);chat_thread.start()
                while b.poll() is None:
                    if chat: s['chat_status']=chat.status
                    if s['stop'].wait(1) or self.stop_all.is_set() or shutil.disk_usage(folder).free<1024**3:
                        if a.poll() is None: a.terminate()
                        break
                if a.poll() is None: a.terminate()
                try: a.wait(timeout=10)
                except sp.TimeoutExpired: a.kill(); a.wait()
                try: b.wait(timeout=20)
                except sp.TimeoutExpired: b.terminate(); b.wait(timeout=10)
                if not s['stop'].is_set() and (b.returncode or a.returncode):
                    raise RuntimeError('Stream beendet oder Aufnahme fehlgeschlagen. Details: record.log')
            s['status']='stopped' if s['stop'].is_set() else 'finished'
        except Exception as e:
            s['status']='failed'; s['error']=str(e)
        finally:
            chat_stop.set()
            if chat_thread:chat_thread.join(timeout=3)
            if chat:chat.flush(force=True)
            for proc in (a,b):
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    try: proc.wait(timeout=5)
                    except sp.TimeoutExpired: pass
            with self.lock:
                pid=s.get('watch_id')
                if pid in self.profiles and self.profiles[pid]['enabled'] and not s['stop'].is_set():
                    self.next_check[pid]=time.monotonic()+(5 if s['status']=='failed' else 60)
                    self.watch_status[pid]='Aufnahme unterbrochen · Retry' if s['status']=='failed' else 'Stream beendet · warte'
                s['done'].set()
            atomic(folder/'result.json',{'status':s['status'],'error':s['error']})

    def stop(self,sid):
        with self.lock:
            s=self.sessions.get(sid)
            if s:
                s['stop'].set()
                if s.get('watch_id') in self.profiles:
                    self.profiles[s['watch_id']]['enabled']=False;self._save_profiles()
            return bool(s)

    def close(self):
        self.stop_all.set()
        with self.lock:
            sessions=list(self.sessions.values())
            for s in sessions: s['stop'].set()
        for s in sessions:
            if not s['done'].wait(3):
                for proc in (s.get('capture'),s.get('mux')):
                    if proc is not None and proc.poll() is None: proc.terminate()

    def list(self):
        result=[]
        with self.lock:
            for folder in sorted(self.root.iterdir(),key=lambda x:x.stat().st_mtime,reverse=True):
                if not folder.is_dir(): continue
                try: meta=json.loads((folder/'session.json').read_text(encoding='utf-8'))
                except (OSError,ValueError): continue
                s=self.sessions.get(meta['id']); state={'status':'stopped','error':''}
                if s: state={k:s[k] for k in state}
                elif (folder/'result.json').exists():
                    try: state=json.loads((folder/'result.json').read_text(encoding='utf-8'))
                    except (OSError,ValueError): pass
                blocks=completed_blocks(folder,block_minutes(meta))
                result.append({**meta,**state,'interval_minutes':block_minutes(meta),'chat_status':s.get('chat_status','') if s else '', 'blocks':len(blocks),'queued':sum((folder/(name+'.queued')).exists() for name,_ in blocks),'recording_blocks':self.recording_blocks(folder,meta)})
        return result

    def recording_blocks(self,folder,meta):
        from server.live_context import block_rows
        out=[]
        for index,(start,end,name) in sorted(block_rows(folder).items()):
            raw=folder/name; vid=f"local_live_{meta['id']}_{index:05d}"
            source=self.data/'downloads'/f'{vid}.mp4'
            def size(p):
                try:return p.stat().st_size if p.is_file() else 0
                except OSError:return 0
            r,m=size(raw),size(source)
            if r or m:out.append({'index':index,'start':start,'end':end,'raw_bytes':r,'source_bytes':m,'imported':(folder/(name+'.queued')).is_file()})
        return out

    def delete_recording_block(self,sid,index,include_source=False):
        from server.live_context import block_rows,LOCK
        if not re.fullmatch(r'[0-9a-f]{32}',sid) or index<0:raise ValueError('Ungültiger Aufnahmeabschnitt.')
        folder=self.root/sid
        with self.lock,LOCK:
            session=self.sessions.get(sid)
            if session and not session['done'].is_set():raise ValueError('Bitte zuerst die Aufnahme stoppen.')
            meta=json.loads((folder/'session.json').read_text(encoding='utf-8'))
            if meta.get('id')!=sid:raise ValueError('Aufnahme nicht gefunden.')
            block=block_rows(folder).get(index)
            if not block:raise ValueError('Aufnahmeabschnitt nicht gefunden.')
            start,end,name=block;raw=folder/name
            vid=f'local_live_{sid}_{index:05d}';source=self.data/'downloads'/f'{vid}.mp4'
            marker=folder/(name+'.queued')
            # Never race the dispatcher or remove an input still being analysed.
            if end-start>=block_minutes(meta)*60-5 and not marker.exists():
                raise ValueError('Abschnitt wurde noch nicht an Kitty übergeben.')
            if not include_source and not source.is_file():raise ValueError('Keine MP4-Quelldatei vorhanden. Nur vollständiges Löschen möglich.')
            d=self.db()
            try:
                d.conn.execute('BEGIN IMMEDIATE')
                pending=d.conn.execute("SELECT 1 FROM jobs WHERE status IN ('queued','running') AND (video_id=? OR (type='render' AND json_extract(payload,'$.clip_id') IN (SELECT id FROM clips WHERE video_id=?))) LIMIT 1",(vid,vid)).fetchone()
                if pending:raise ValueError('Für diesen Abschnitt läuft oder wartet noch ein Auftrag.')
                # Keep the marker and timing CSV; no later dispatch or accidental
                # join across the deleted interval. Never touch exported clips.
                raw.unlink(missing_ok=True)
                if include_source:source.unlink(missing_ok=True)
                d.conn.commit()
            finally:d.close()
        return {'ok':True}

    def _save_profiles(self):
        atomic(self.profiles_file,list(self.profiles.values()))

    def list_profiles(self):
        with self.lock:return [{**p,'interval_minutes':block_minutes(p),'min_clip_seconds':p.get('min_clip_seconds',DEFAULT_CLIP_SECONDS),'status':self.watch_status.get(p['id'],'Wartet' if p['enabled'] else 'Pausiert'),
            'last_check':self.last_check.get(p['id']), 'retry_in':max(0,math.ceil(self.next_check.get(p['id'],0)-time.monotonic())) if p['enabled'] and p['id'] not in self.checking and not any(s.get('watch_id')==p['id'] and not s['done'].is_set() for s in self.sessions.values()) else None} for p in self.profiles.values()]

    def save_profile(self,settings):
        validate_clip_span(settings.get('min_clip_seconds',DEFAULT_CLIP_SECONDS), settings.get('max_clip_seconds'))
        platform,channel=live_source(settings['url'])
        if platform=='youtube' and settings['url'].rstrip('/').split('/')[-1]!='live':raise ValueError('Für Monitoring einen YouTube-Kanal mit /live verwenden.')
        url='https://www.twitch.tv/'+channel.lower() if platform=='twitch' else 'https://www.youtube.com/'+urlsplit(settings['url']).path.strip('/')
        with self.lock:
            if len(self.profiles)>=30:raise ValueError('Maximal 30 Kanäle.')
            if any(p['url']==url for p in self.profiles.values()):raise ValueError('Kanal bereits gespeichert.')
            pid=uuid.uuid4().hex;self.profiles[pid]={**settings,'interval_minutes':interval_minutes(settings.get('interval_minutes',DEFAULT_INTERVAL)),'min_clip_seconds':clip_seconds(settings.get('min_clip_seconds',DEFAULT_CLIP_SECONDS)),'url':url,'id':pid,'enabled':True};self._save_profiles();return pid

    def change_profile(self,pid,enabled=None,remove=False,minutes=None,check_now=False,min_clip_seconds=None,max_clip_seconds=_UNSET):
        with self.lock:
            if pid not in self.profiles:raise ValueError('Profil nicht gefunden.')
            if check_now and not remove and not self.profiles[pid]['enabled'] and enabled is not True:
                raise ValueError('Kanal ist pausiert. Zuerst fortsetzen.')
            if remove:self.profiles.pop(pid)
            else:
                profile = dict(self.profiles[pid])
                if min_clip_seconds is not None: profile['min_clip_seconds'] = min_clip_seconds
                if max_clip_seconds is None:
                    profile.pop('max_clip_seconds', None)
                elif max_clip_seconds is not _UNSET:
                    profile['max_clip_seconds'] = max_clip_seconds
                validate_clip_span(profile.get('min_clip_seconds', DEFAULT_CLIP_SECONDS), profile.get('max_clip_seconds'))
                if minutes is not None:profile['interval_minutes']=interval_minutes(minutes)
                if enabled is not None:profile['enabled']=bool(enabled)
                self.profiles[pid] = profile
            self._save_profiles();self.next_check[pid]=0
            if remove or enabled is False:
                for s in self.sessions.values():
                    if s.get('watch_id')==pid:s['stop'].set()
            if remove or enabled is not None:self.watch_status[pid]='Wartet' if enabled else 'Pausiert'

    def _watch(self):
        while not self.stop_all.is_set():
            with self.lock:
                for pid,p in list(self.profiles.items()):
                    if not p['enabled'] or pid in self.checking or len(self.checking)>=3:continue
                    if any(s.get('watch_id')==pid and not s['done'].is_set() for s in self.sessions.values()):
                        self.watch_status[pid]='Live · Aufnahme';continue
                    if time.monotonic()<self.next_check.get(pid,0):continue
                    self.checking.add(pid);self.watch_status[pid]='Prüft Live-Status'
                    threading.Thread(target=self._check_profile,args=(pid,dict(p)),daemon=True).start()
            self.stop_all.wait(3)

    def _check_profile(self,pid,p):
        delay=60
        try:
            if live_source(p['url'])[0]=='youtube':
                r=sp.run([sys.executable,'-m','yt_dlp','--no-playlist','--skip-download','--dump-single-json','--socket-timeout','12','--retries','0',p['url']],capture_output=True,encoding='utf-8',timeout=45)
                info=json.loads(r.stdout) if r.returncode==0 else {}
                online=bool(info.get('is_live') or info.get('live_status')=='is_live')
                if r.returncode and not offline_response(r.stderr):raise RuntimeError('YouTube-Livestatus nicht erreichbar')
            else:
                r=sp.run([sys.executable,'-m','streamlink','--stream-url',p['url'],'720p,480p,best'],capture_output=True,text=True,timeout=45)
                online=r.returncode==0 and r.stdout.strip().startswith(('http://','https://'))
                if not online and not offline_response(r.stderr):raise RuntimeError('Twitch-Livestatus nicht erreichbar')
            with self.lock:
                if self.stop_all.is_set() or self.profiles.get(pid)!=p:return
                if online:
                    options={k:v for k,v in p.items() if k not in ('id','enabled')};options['interval_minutes']=block_minutes(p);self.start(**options,watch_id=pid);self.watch_status[pid]='Live · Aufnahme'
                else:self.watch_status[pid]='Offline · warte'
        except Exception as e:
            delay=15
            with self.lock:
                if self.profiles.get(pid)==p:self.watch_status[pid]='Verbindungsfehler · '+str(e)[:120]
        finally:
            with self.lock:
                self.checking.discard(pid)
                if self.profiles.get(pid)==p:
                    self.last_check[pid]=datetime.now().astimezone().isoformat(timespec='seconds')
                    if self.watch_status.get(pid)!='Aufnahme unterbrochen · Retry':
                        self.next_check[pid]=time.monotonic()+delay

    def _dispatch(self):
        while not self.stop_all.is_set():
            try:
                for folder in self.root.iterdir():
                    if self.stop_all.is_set(): break
                    if not folder.is_dir(): continue
                    try: meta=json.loads((folder/'session.json').read_text(encoding='utf-8'))
                    except (OSError,ValueError): continue
                    for name,seconds in completed_blocks(folder,block_minutes(meta)):
                        if self.stop_all.is_set(): break
                        if (folder/(name+'.queued')).exists(): continue
                        with self.dispatch_lock:
                            # Bulk deletion may have removed the TS after the
                            # dispatcher enumerated it. Never reimport it.
                            if (folder/name).is_file() and not (folder/(name+'.queued')).exists():
                                self._queue_block(folder,meta,name,seconds)
                self.last_error=''
            except Exception as e:
                self.last_error=str(e)
                print('Live block import:',e)
            self.stop_all.wait(8)

    def _queue_block(self,folder,meta,name,seconds):
        # Deterministic id and durable marker: crashes between DB commit and
        # marker write do not schedule the same block a second time.
        vid='local_live_'+meta['id']+'_'+Path(name).stem.split('-')[-1]
        marker=folder/(name+'.queued')
        d=self.db()
        try:
            existing=d.conn.execute('SELECT id FROM jobs WHERE video_id=? AND type=?',(vid,'process')).fetchone()
            if existing or d.video_status(vid)=='done':
                atomic(marker,{'video_id':vid,'job_id':existing['id'] if existing else None}); return
            if self.queue.capacity(d)<=0: return
        finally: d.close()
        dest=self.data/'downloads'/f'{vid}.mp4'; dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():
            tmp=dest.with_suffix('.part.mp4')
            # Keep raw TS as recovery copy. Stream copy is quick and doesn't
            # compete for the GPU with the original Kitty analysis.
            result=sp.run([self.ffmpeg(),'-y','-v','error','-i',str(folder/name),'-map','0:v:0','-map','0:a:0?','-c','copy','-movflags','+faststart',str(tmp)],capture_output=True,timeout=600)
            if result.returncode or not tmp.exists():
                tmp.unlink(missing_ok=True); raise RuntimeError('Aufnahmeblock konnte nicht in MP4 umgewandelt werden.')
            tmp.replace(dest)
        if self.stop_all.is_set(): return
        d=self.db()
        try:
            if self.queue.capacity(d)<=0: return
            number=int(Path(name).stem.split('-')[-1])+1
            title=f"{meta['channel']} – Live {meta['started']} – Abschnitt {number} ({block_minutes(meta)} min)"
            d.upsert_video(vid,title=title,channel_name=meta['channel'],duration=seconds)
            d.set_video_source(vid,meta['url'],meta['platform'])
            from creator.identity import tag_video
            tag_video(d,vid,meta['channel'],platform=meta['platform'])
            payload={'url':f'local:{vid}','force':False,'captions':meta['captions'],'origin':'stream','transcript_only':meta.get('transcript_only',False),'minimum_hourly':meta.get('minimum_hourly',1)}
            if 'min_clip_seconds' in meta:payload['min_clip_seconds']=clip_seconds(meta['min_clip_seconds'])
            if meta.get('max_clip_seconds') is not None:
                payload['max_clip_seconds']=clip_seconds(meta['max_clip_seconds'])
            if meta['mode']!='auto': payload[meta['mode']]=True
            if meta['mode']=='gaming': payload['gaming_scoring']=True
            outcome,job=self.queue.enqueue_once(d,vid,payload,title=title)
            if outcome in ('queued','existing','done'):
                atomic(marker,{'video_id':vid,'job_id':job})
                if outcome=='queued' and meta['auto_start']: self.queue.start_if_alone(d,job)
                self.worker.notify(); self.events.publish({'type':'queue'})
        finally: d.close()


def install(app,*,data_dir,db,worker,broadcaster,ffmpeg,ffprobe,queue):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from pydantic import BaseModel, Field
    # Pydantic's local classes must be resolvable at route registration; this
    # module uses annotations at runtime below, not ForwardRef on local types.
    rec=LiveRecorder(data_dir,db,worker,broadcaster,ffmpeg,ffprobe,queue)
    root=Path(data_dir).resolve()
    class LiveIn(BaseModel):
        url:str
        quality:str='best'
        mode:str='auto'
        captions:bool=True
        auto_start:bool=True
        transcript_only:bool=False
        minimum_hourly:int=Field(default=1,ge=0,le=10)
        min_clip_seconds:int=Field(default=DEFAULT_CLIP_SECONDS,ge=MIN_CLIP_SECONDS,le=MAX_CLIP_SECONDS)
        max_clip_seconds:int|None=Field(default=None,ge=MIN_CLIP_SECONDS,le=MAX_CLIP_SECONDS,strict=True)
        interval_minutes:int=Field(default=DEFAULT_INTERVAL,ge=MIN_INTERVAL,le=MAX_INTERVAL)
    class PrefIn(BaseModel):
        youtube_captions:bool
    class ContextIn(BaseModel):
        before:float=Field(default=30,ge=0,le=180)
        after:float=Field(default=30,ge=0,le=180)
        render_opts:dict=Field(default_factory=dict)
        token:str|None=None
        ranges:list[tuple[float,float]]|None=Field(default=None,min_length=1,max_length=64)
    def startup(): rec.start_dispatcher()
    def shutdown(): rec.close()
    # Match the original Kitty API's lifecycle registration. Recent FastAPI
    # versions no longer expose add_event_handler on the application itself.
    app.on_event('startup')(startup)
    app.on_event('shutdown')(shutdown)
    @app.post('/localshorts/library/delete-all')
    def delete_all_media(confirm: str = ''):
        from server.video_delete import delete_all_library_media, DeleteBlocked
        if confirm != 'DELETE_ALL_LOCAL_MEDIA':
            raise HTTPException(400, 'Ausdrückliche Löschbestätigung fehlt.')
        with rec.lock:
            active_sessions={sid for sid,s in rec.sessions.items() if not s['done'].is_set()}
            dispatch_acquired=rec.dispatch_lock.acquire(blocking=False)
            try:
                d=db()
                try:
                    result=delete_all_library_media(d, root, active_sessions, importing=not dispatch_acquired)
                except DeleteBlocked as exc:
                    raise HTTPException(409,str(exc)) from exc
                except OSError as exc:
                    raise HTTPException(409,'Dateien konnten nicht vollständig gelöscht werden. Bitte Vorschauen schließen und erneut versuchen. Bereits entfernte Dateien bleiben gelöscht.') from exc
                finally:
                    d.close()
            finally:
                if dispatch_acquired: rec.dispatch_lock.release()
        broadcaster.publish({'type':'queue'})
        return result
    @app.get('/localshorts/live')
    def live_list(): return {'sessions':rec.list(),'profiles':rec.list_profiles(),'twitch':rec.auth.status(),'error':rec.last_error,'youtube_captions':not (root/'prefer-whisper').exists()}
    def live_start(body):
        try: return {'id':rec.start(**body.model_dump())}
        except ValueError as e: raise HTTPException(400,str(e)) from e
    live_start.__annotations__['body']=LiveIn; app.post('/localshorts/live')(live_start)
    def watch_add(body):
        try:return {'id':rec.save_profile(body.model_dump())}
        except ValueError as e:raise HTTPException(400,str(e)) from e
    watch_add.__annotations__['body']=LiveIn;app.post('/localshorts/watch')(watch_add)
    class WatchChange(BaseModel):
        enabled:bool|None=None
        remove:bool=False
        check_now:bool=False
        interval_minutes:int|None=Field(default=None,ge=MIN_INTERVAL,le=MAX_INTERVAL)
        min_clip_seconds:int|None=Field(default=None,ge=MIN_CLIP_SECONDS,le=MAX_CLIP_SECONDS)
        max_clip_seconds:int|None=Field(default=None,ge=MIN_CLIP_SECONDS,le=MAX_CLIP_SECONDS,strict=True)
    def watch_change(pid:str,body):
        try:
            maximum = body.max_clip_seconds if 'max_clip_seconds' in body.model_fields_set else _UNSET
            rec.change_profile(pid,body.enabled,body.remove,body.interval_minutes,body.check_now,body.min_clip_seconds,maximum)
            return {'ok':True}
        except InvalidClipDuration as e:raise HTTPException(400,str(e)) from e
        except ValueError as e:raise HTTPException(404,str(e)) from e
    watch_change.__annotations__['body']=WatchChange;app.post('/localshorts/watch/{pid}')(watch_change)
    class TwitchIn(BaseModel):
        client_id:str=''
        action:str='connect'
    def twitch_action(body):
        try:
            if body.action=='disconnect':rec.auth.disconnect()
            elif body.action=='cancel':rec.auth.cancel()
            else:rec.auth.begin(body.client_id)
            return rec.auth.status()
        except ValueError as e:raise HTTPException(400,str(e)) from e
    twitch_action.__annotations__['body']=TwitchIn;app.post('/localshorts/twitch')(twitch_action)
    @app.post('/localshorts/live/{sid}/stop')
    def live_stop(sid:str):
        if not rec.stop(sid): raise HTTPException(404,'Aufnahme nicht aktiv')
        return {'ok':True}
    class DeleteBlockIn(BaseModel):
        include_source:bool=False
    def delete_block(sid:str,index:int,body):
        try:return rec.delete_recording_block(sid,index,body.include_source)
        except (ValueError,OSError) as e:raise HTTPException(409,str(e)) from e
    delete_block.__annotations__['body']=DeleteBlockIn;app.post('/localshorts/live/{sid}/blocks/{index}/delete')(delete_block)
    def prefs(body):
        flag=root/'prefer-whisper'
        if body.youtube_captions: flag.unlink(missing_ok=True)
        else: flag.touch()
        return {'youtube_captions':body.youtube_captions}
    prefs.__annotations__['body']=PrefIn; app.post('/localshorts/preferences')(prefs)
    def source_for(clip_id):
        d=db()
        try:
            row=d.get_clip(clip_id)
            if row is None: raise HTTPException(404,'Clip nicht gefunden')
            row=dict(row)
        finally: d.close()
        from core.paths import cached_source
        path=cached_source(root/'downloads',row['video_id'])
        if path is None or not path.is_file() or root not in path.resolve().parents:
            raise HTTPException(404,'Originalvideo fehlt. Kitty-Quelldownload muss erhalten bleiben.')
        return row,path
    @app.get('/localshorts/context/{clip_id}/media')
    def context_media(clip_id:int, token:str|None=None, block:int|None=None):
        row,path=source_for(clip_id)
        if block is not None:
            from server.live_context import preview_block, selection_timeline
            try:
                timeline = selection_timeline(root, row, ffprobe)
                if timeline is None or block not in timeline[2]:
                    raise ValueError('Aufnahmeblock nicht verfügbar.')
                a,b,path = timeline[2][block]
                path = preview_block(root, path, ffmpeg, b-a)
            except (OSError,ValueError,KeyError,sp.SubprocessError) as e:
                raise HTTPException(404,'Aufnahmeblock kann nicht abgespielt werden.') from e
            return FileResponse(path,headers={'Cache-Control':'no-store'})
        if token:
            from server.live_context import read_manifest
            try:
                meta=read_manifest(root,token)
                if meta['original_clip']!=clip_id or meta['original_video']!=row['video_id']:raise ValueError('Kontext passt nicht zum Clip.')
                path=root/'live-context'/(token+'.mp4')
                if not path.is_file():raise ValueError('Kontext fehlt.')
            except (OSError,ValueError,KeyError) as e:raise HTTPException(404,str(e)) from e
        return FileResponse(path,headers={'Cache-Control':'no-store'})
    @app.get('/localshorts/context/{clip_id}')
    def context_info(clip_id:int, before:float=180, after:float=180):
        row,path=source_for(clip_id)
        if not all(math.isfinite(v) and 0<=v<=180 for v in (before,after)):raise HTTPException(400,'Kontext 0–180 Sekunden.')
        from server.live_context import build
        try: live=build(root,row,before,after,ffmpeg,ffprobe)
        except (ValueError,OSError,sp.SubprocessError) as e:raise HTTPException(409,str(e)) from e
        if live:
            return {k:live[k] for k in ('start','end','duration','token','live')}
        return original_timeline(row, path)

    def original_timeline(row, path):
        result=sp.run([ffprobe(),'-v','error','-show_entries','format=duration','-of','csv=p=0',str(path)],capture_output=True,text=True,timeout=15)
        try: duration=float(result.stdout.strip())
        except ValueError: raise HTTPException(400,'Originaldauer nicht lesbar')
        if not math.isfinite(duration) or duration<=0: raise HTTPException(400,'Originaldauer nicht lesbar')
        return {'start':row['start_s'],'end':row['end_s'],'duration':duration}

    @app.get('/localshorts/context/{clip_id}/timeline')
    def context_timeline(clip_id:int):
        row,path=source_for(clip_id)
        from server.live_context import selection_timeline
        try:
            live = selection_timeline(root,row,ffprobe)
        except (OSError,ValueError,KeyError) as e:
            raise HTTPException(409,str(e)) from e
        if live is None:
            return original_timeline(row,path)
        start,end,blocks = live
        return {'start':start,'end':end,'duration':max(b for _,b,_ in blocks.values()),
                'blocks':[{'index':index,'start':a,'end':b} for index,(a,b,_) in blocks.items()]}

    def context_expand(clip_id:int,body):
        row,path=source_for(clip_id)
        if body.ranges is not None:
            from server.context_selection import check_clip_collision, selected_edit, validate_ranges
            from server.live_context import selection_timeline
            from server.api import _clean_render_gaming
            saved=json.loads(row.get('render_opts') or '{}')
            if saved.get('reel'):
                raise HTTPException(400,'Zusammengesetzte Reels können nicht erweitert werden.')
            opts=_clean_render_gaming(copy.deepcopy(body.render_opts))
            edit=opts.get('edit',saved.get('edit'))
            try:
                live = selection_timeline(root,row,ffprobe)
                if live is None:
                    info = original_timeline(row,path)
                    ranges = validate_ranges(body.ranges,info['duration'])
                    start,end,opts['edit'] = selected_edit(edit,info['start'],info['end'],ranges)
                    payload = {'clip_id':clip_id,'start':start,'end':end,'render_opts':opts,
                               'context_selection':True}
                else:
                    old_start,old_end,blocks = live
                    ranges = validate_ranges(body.ranges,max(b for _,b,_ in blocks.values()))
                    start,end,_ = selected_edit(edit,old_start,old_end,ranges)
                    # Check the whole working window; a missing block must not
                    # shift timecodes or splice unrelated recordings together.
                    cursor = start
                    for a,b,_ in blocks.values():
                        if b <= cursor:
                            continue
                        if a > cursor + .06:
                            break
                        cursor = b
                    if cursor < end - .05:
                        raise ValueError('Zwischen Clip und Auswahl fehlt ein Teil der Originalaufnahme.')
                    payload = {'clip_id':clip_id,'start':start,'end':end,'render_opts':opts,
                               'context_selection':True,'live_selection':ranges,
                               'live_before':round(old_start-start, 3),'live_after':round(end-old_end, 3)}
            except (OSError,ValueError,KeyError,sp.SubprocessError) as e:
                raise HTTPException(400,str(e)) from e
            d=db()
            try:
                if live is None:
                    check_clip_collision(d,clip_id,row['video_id'],start,end)
                return queue_context_job(d,clip_id,payload)
            except ValueError as e:
                raise HTTPException(409,str(e)) from e
            finally: d.close()
        from server.live_context import origin,read_manifest
        try:is_live=origin(root,row['video_id']) is not None
        except (OSError,ValueError,KeyError) as e:raise HTTPException(409,str(e)) from e
        if is_live:
            if not body.token:raise HTTPException(409,'Originalkontext zuerst laden.')
            try:
                info=read_manifest(root,body.token)
                if info['original_clip']!=clip_id or info['original_video']!=row['video_id']:raise ValueError('Kontext passt nicht zum Clip.')
            except (OSError,ValueError,KeyError) as e:raise HTTPException(409,str(e)) from e
        else:info=context_info(clip_id)
        start=max(0,round(float(info['start'])-body.before,3)); end=min(info['duration'],round(float(info['end'])+body.after,3))
        before=float(info['start'])-start; after=end-float(info['end'])
        if before<-.01 or after<-.01 or before+after<.05: raise HTTPException(400,'Kein weiterer Kontext verfügbar')
        saved=json.loads(row.get('render_opts') or '{}')
        if saved.get('reel'): raise HTTPException(400,'Zusammengesetzte Reels können nicht erweitert werden.')
        opts=copy.deepcopy(body.render_opts)
        # Use the same normalizing function as Kitty's own render route.
        from server.api import _clean_render_gaming
        opts=_clean_render_gaming(opts)
        opts['edit']=expanded_edit(opts.get('edit',saved.get('edit')),float(row['end_s'])-float(row['start_s']),before,after)
        d=db()
        try:
            payload={'clip_id':clip_id,'start':start,'end':end,'render_opts':opts}
            if is_live:payload['live_context_token']=body.token
            return queue_context_job(d,clip_id,payload)
        finally: d.close()

    def queue_context_job(d, clip_id, payload):
        d.conn.execute("BEGIN IMMEDIATE")
        if d.conn.execute("SELECT id FROM jobs WHERE type='render' AND status IN ('queued','running') AND json_extract(payload,'$.clip_id')=?",(clip_id,)).fetchone():
            raise HTTPException(409,'Für diesen Clip läuft bereits ein Renderauftrag.')
        job=d.add_job('render',json.dumps(payload))
        worker.notify()
        return {'job_id':job,'start':payload['start'],'end':payload['end']}
    context_expand.__annotations__['body']=ContextIn; app.post('/localshorts/context/{clip_id}/expand')(context_expand)
