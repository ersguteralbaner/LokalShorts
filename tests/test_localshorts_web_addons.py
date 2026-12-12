import json, tempfile, unittest, sys, types, sqlite3, shutil, subprocess
from pathlib import Path
from unittest.mock import patch
from transcription import youtube_provided as yt
from server import localshorts_addons as live

class Captions(unittest.TestCase):
    def test_original_manual_before_auto(self):
        formats=[{'acodec':'aac','language':'de'}]
        track=[{'ext':'json3','url':'https://example.test/timedtext?lang=de'}]
        info={'formats':formats,'subtitles':{'de':track,'en':track},'automatic_captions':{'de-orig':track,'en':[{'ext':'vtt','url':'https://example.test/timedtext?tlang=en'}]}}
        self.assertEqual(yt.caption_choices(info), [('manual','de',None),('auto','de-orig',None)])
    def test_unrelated_or_translated_language(self):
        self.assertEqual(yt.caption_choices({'language':'de','automatic_captions':{'en':[{'ext':'json3','url':'https://example.test?tlang=en'}]}}),[])
        self.assertEqual(yt.caption_choices({'formats':[{'acodec':'aac','language':'de'},{'acodec':'aac','language':'en'}],'subtitles':{'de':[{'ext':'vtt','url':'https://example.test'}]}}),[])
    def test_json3_words_and_no_offset(self):
        data={'events':[{'tStartMs':1000,'dDurationMs':4000,'segs':[{'utf8':'Hallo '},{'utf8':'Welt','tOffsetMs':1000}]},{'tStartMs':5000,'dDurationMs':4000,'segs':[{'utf8':'Das ist '},{'utf8':'ein Test'}]}]}
        segs=yt.kitty_segments(yt.normalize(yt.json_cues(data),10))
        self.assertEqual(segs[0]['words'][1],{'start':2.0,'end':5.0,'word':'Welt'})
        self.assertEqual([x['word'] for x in segs[1]['words']],['Das','ist','ein','Test'])
        self.assertEqual(segs[1]['words'][-1]['end'],9)
    def test_vtt(self):
        segs=yt.kitty_segments(yt.normalize(yt.vtt_cues('WEBVTT\n\n00:00:01.000 --> 00:00:04.000\nGuten Morgen!\n'),10))
        self.assertEqual(segs[0]['text'],'Guten Morgen!')
        self.assertEqual(len(segs[0]['words']),2)
    def test_seed_cache_and_fallback(self):
        src=types.ModuleType('sources.ytdlp_common'); c=types.ModuleType('core'); c.cancel=types.SimpleNamespace(check_active=lambda:None)
        def extract(url,opts,download=False):
            if download:
                self.assertTrue(opts['writesubtitles'])
                f=Path(opts['outtmpl']).parent/'caption.de.json3'
                f.write_text(json.dumps({'events':[{'tStartMs':0,'dDurationMs':19000,'segs':[{'utf8':'Das ist ein längerer Test mit genügend Worten für einen richtigen Untertitel aus einem Video.'}]}]}))
                return {}
            return {'duration':20,'language':'de','subtitles':{'de':[{'ext':'json3','url':'https://example.test'}]}}
        src.extract_info=extract
        with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,{'sources.ytdlp_common':src,'core':c}):
            folder=Path(d)/'transcripts';vid='Abcdef12345'
            self.assertTrue(yt.seed(vid,folder,'de'))
            data=json.loads((folder/(vid+'.json')).read_text());self.assertEqual(data['source'],'youtube_manual');self.assertEqual(data['language'],'de')
            self.assertFalse(yt.seed(vid,folder,'de'))
            self.assertFalse(yt.seed('local_live_1234',folder,'de'))
            (Path(d)/'prefer-whisper').touch();self.assertFalse(yt.seed('Abcdef12346',folder,'de'))
    def test_empty_caption_rejected(self):
        self.assertFalse(yt.enough_captions([],3600))
        self.assertFalse(yt.enough_captions([{'start':0,'end':15,'text':'Ein paar Worte'}],3600))

class Live(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(live.live_source('https://www.twitch.tv/streamer'),('twitch','streamer'))
        self.assertEqual(live.live_source('https://www.youtube.com/@kanal/live'),('youtube','@kanal'))
        for url in ('https://www.twitch.tv/videos/123','https://evil.test/twitch.tv','https://a@twitch.tv/streamer','file:///c:/test','http://twitch.tv/streamer'):
            with self.assertRaises(ValueError): live.live_source(url)
    @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg unavailable')
    def test_actual_two_hours(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            # Two real media hours plus an incomplete tail, generated much
            # faster than real time with an all-keyframe 1 fps test source.
            subprocess.run(['ffmpeg','-hide_banner','-v','error','-f','lavfi','-i','color=s=32x32:r=1','-t','7210','-c:v','libx264','-preset','ultrafast','-g','1','-f','segment','-segment_time','3600','-reset_timestamps','1','-segment_list','blocks.csv','-segment_list_type','csv','-segment_list_size','0','-segment_format','mpegts','part-%05d.ts'],cwd=p,check=True,timeout=60)
            blocks=live.completed_blocks(p)
            self.assertEqual([x[0] for x in blocks],['part-00000.ts','part-00001.ts'])
            self.assertTrue(all(abs(n-3600)<2 for _,n in blocks))
            self.assertEqual(blocks,live.completed_blocks(p))
    def test_partial_and_duplicate_csv(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); (p/'part-00000.ts').touch();(p/'part-00001.ts').touch()
            (p/'blocks.csv').write_text('part-00000.ts,0,3600\npart-00000.ts,0,3600\npart-00001.ts,3600,3900\n../../evil,0,5000\n')
            self.assertEqual(live.completed_blocks(p),[('part-00000.ts',3600)])
    def test_idempotent_enqueue(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);database=p/'test.db'; con=sqlite3.connect(database);con.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, video_id TEXT, type TEXT)');con.commit();con.close()
            class DB:
                def __init__(self):self.conn=sqlite3.connect(database);self.conn.row_factory=sqlite3.Row
                def close(self):self.conn.close()
                def video_status(self,v):return None
                def upsert_video(self,*a,**k):pass
                def set_video_source(self,*a):pass
            class Q:
                full=False
                def capacity(self,d):return 0 if self.full else 1
                def enqueue_once(self,d,vid,payload,title):
                    self.last=payload; cur=d.conn.execute('INSERT INTO jobs(video_id,type) VALUES(?,?)',(vid,'process'));d.conn.commit();return 'queued',cur.lastrowid
                def start_if_alone(self,*a):pass
            q=Q();w=types.SimpleNamespace(notify=lambda:None);e=types.SimpleNamespace(publish=lambda _:None)
            rec=live.LiveRecorder(p,DB,w,e,lambda:'ffmpeg',lambda:'ffprobe',q)
            sid='a'*32;folder=rec.root/sid;folder.mkdir();name='part-00000.ts';(folder/name).touch()
            dest=p/'downloads'/f'local_live_{sid}_00000.mp4';dest.parent.mkdir();dest.touch()
            meta={'id':sid,'url':'https://twitch.tv/abc','platform':'twitch','channel':'abc','mode':'gaming','captions':True,'auto_start':False,'started':'2026-12-08T12:00:00','interval_minutes':20}
            creator=types.ModuleType('creator.identity');creator.tag_video=lambda *a,**k:None
            with patch.dict(sys.modules,{'creator.identity':creator}):
                q.full=True;rec._queue_block(folder,meta,name,1200);self.assertFalse((folder/(name+'.queued')).exists())
                q.full=False;rec._queue_block(folder,meta,name,1200)
                (folder/(name+'.queued')).unlink() # simulate crash after DB commit
                rec._queue_block(folder,meta,name,1200)
            con=sqlite3.connect(database);self.assertEqual(con.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],1);con.close()
            self.assertTrue(q.last['gaming']);self.assertTrue(q.last['gaming_scoring'])

class Context(unittest.TestCase):
    def test_expanded_edits_keep_cuts(self):
        old={'keep':[[2,5],[8,10]],'mutes':[[3,4]],'muted_words':[{'start':3,'end':4,'word':'X'}],'speed':1.5}
        got=live.expanded_edit(old,10,5,7)
        self.assertEqual(got['keep'],[[0,5],[7,10],[13,22]])
        self.assertEqual(got['mutes'],[[8,9]]);self.assertEqual(got['muted_words'][0]['start'],8);self.assertEqual(old['mutes'],[[3,4]])
    def test_full_range_and_no_edit(self):
        self.assertIsNone(live.expanded_edit(None,30,10,10))
        self.assertEqual(live.expanded_edit({'keep':[[0,30]]},30,10,10)['keep'],[[0,50]])
    def test_lifecycle_without_app_add_event_handler(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        class NewFastAPI(FastAPI):
            # Reproduce the API surface in the reported Windows traceback.
            @property
            def add_event_handler(self):
                raise AttributeError('add_event_handler is not available on the app')

        calls = []
        with tempfile.TemporaryDirectory() as d, \
                patch.object(live.LiveRecorder, 'start_dispatcher', lambda self: calls.append('startup')), \
                patch.object(live.LiveRecorder, 'close', lambda self: calls.append('shutdown')):
            app = NewFastAPI()
            self.assertFalse(hasattr(app, 'add_event_handler'))
            live.install(app, data_dir=d, db=lambda: None, worker=None, broadcaster=None,
                         ffmpeg=lambda: 'ffmpeg', ffprobe=lambda: 'ffprobe', queue=None)
            self.assertEqual(calls, [])
            with TestClient(app) as client:
                self.assertEqual(calls, ['startup'])
                self.assertEqual(client.get('/localshorts/live').status_code, 200)
            self.assertEqual(calls, ['startup', 'shutdown'])

    def test_routes_register(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as d:
            app=FastAPI();live.install(app,data_dir=d,db=lambda:None,worker=None,broadcaster=None,ffmpeg=lambda:'ffmpeg',ffprobe=lambda:'ffprobe',queue=None)
            client=TestClient(app)
            self.assertTrue(client.get('/localshorts/live').json()['youtube_captions'])
            self.assertEqual(client.post('/localshorts/preferences',json={'youtube_captions':False}).status_code,200)
            self.assertFalse(client.get('/localshorts/live').json()['youtube_captions'])
            self.assertEqual(client.post('/localshorts/live',json={'url':'https://evil.test/123'}).status_code,400)
            self.assertEqual(client.post('/localshorts/context/2/expand',json={'before':999}).status_code,422)


class BrowserAndChat(unittest.TestCase):
    def test_browser_local_and_lan_access(self):
        from fastapi import FastAPI, WebSocket
        from fastapi.testclient import TestClient
        from server.browser_web import BrowserGuard, trusted_host

        def make_app():
            app = FastAPI()
            app.add_middleware(BrowserGuard)
            @app.get('/')
            def root(): return {'ok': True}
            @app.post('/private')
            def private(): return {'private': True}
            @app.websocket('/events')
            async def events(ws: WebSocket):
                await ws.accept()
                await ws.send_text('ok')
                await ws.close()
            return app

        with patch.dict('os.environ', {'KITTY_WEB_LAN':'1', 'KITTY_WEB_LAN_PASSWORD':'stale-password'}):
            self.assertTrue(trusted_host('192.168.178.20:43116'))
            self.assertFalse(trusted_host('evil.example'))
            self.assertFalse(trusted_host('8.8.8.8:43116'))
            self.assertFalse(trusted_host('192.0.2.1:43116'))
            app = make_app()
            client = TestClient(app, base_url='http://192.168.178.20:43116', client=('192.168.178.42',50000))
            response = client.get('/')
            self.assertEqual(response.json(), {'ok':True})
            self.assertNotIn('set-cookie', response.headers)
            with client.websocket_connect('ws://192.168.178.20:43116/events',headers={'Origin':'http://192.168.178.20:43116'}) as ws:
                self.assertEqual(ws.receive_text(),'ok')
            self.assertEqual(client.post('/private').json(), {'private':True})
            self.assertEqual(client.post('/private',headers={'Origin':'http://192.168.178.20:43116'}).status_code,200)
            self.assertEqual(client.post('/private',headers={'Origin':'https://evil.example'}).status_code,403)
            self.assertEqual(client.get('/',headers={'Host':'evil.example'}).status_code,400)
            self.assertEqual(client.get('/',headers={'Sec-Fetch-Site':'cross-site'}).status_code,403)
            self.assertEqual(client.get('/',headers={'Sec-Fetch-Site':'same-site'}).status_code,403)
            public = TestClient(app,base_url='http://192.168.178.20:43116',client=('8.8.8.8',50000))
            self.assertEqual(public.get('/').status_code,403)
        with patch.dict('os.environ', {'KITTY_WEB_LAN':'0'}):
            app = make_app()
            local = TestClient(app,base_url='http://127.0.0.1:43116',client=('127.0.0.1',50000))
            self.assertEqual(local.get('/').status_code,200)
            remote = TestClient(app,base_url='http://127.0.0.1:43116',client=('192.168.178.42',50000))
            self.assertEqual(remote.get('/').status_code,403)

    def test_browser_upload(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from server.browser_web import install
        with tempfile.TemporaryDirectory() as d:
            app=FastAPI();install(app,Path(d));client=TestClient(app)
            r=client.post('/browser/upload',params={'name':'test.mp4'},content=b'video-data');self.assertEqual(r.status_code,200)
            self.assertEqual(Path(r.json()['path']).read_bytes(),b'video-data')
            for name in ('../../bad.mp4','bad.exe','x:bad.mp4'):
                self.assertEqual(client.post('/browser/upload',params={'name':name},content=b'x').status_code,400)
            self.assertEqual(client.post('/browser/upload',params={'name':'empty.mp4'},content=b'').status_code,400)
            self.assertTrue(Path(client.get('/browser/downloads').json()['path']).is_dir())
    def test_chat_hour_relative_and_no_fake_zero_peaks(self):
        from server.live_chat import recorded_curve
        with tempfile.TemporaryDirectory() as d:
            sid='a'*32;f=Path(d)/'live-recordings'/sid;f.mkdir(parents=True)
            (f/'blocks.csv').write_text('part-00000.ts,0,3600\npart-00001.ts,3600,7200\n')
            (f/'chat-activity.json').write_text(json.dumps({'bins':[[100,200,100,10],[3615,50,5,3],[3625,500,1,100],[3725,30,15,4]]}))
            c=recorded_curve(Path(d),'local_live_'+sid+'_00001',3600)
            self.assertIsNotNone(c);self.assertEqual(c[0],0);self.assertGreater(c[120],c[10]);self.assertEqual(c[1000],0)
    def test_minimum_uses_existing_candidates_only(self):
        from core.models import ClipCandidate, Rejection
        from server.live_chat import fill_minimum
        a=ClipCandidate(10,30,90);b=ClipCandidate(15,35,80);c=ClipCandidate(100,120,40)
        kept,rejected=fill_minimum([a],[Rejection(b,'below_min_score'),Rejection(c,'below_min_score')],2)
        self.assertEqual(kept,[a,c]);self.assertTrue(c.subscores['hourly_reserve']);self.assertEqual(len(rejected),1)
    def test_permanent_hook_respects_final_cut(self):
        from video_editor.timeline import EditList
        e=EditList.from_dict({'keep':[[0,10],[20,30]],'speed':2,'hook':{'text':'test','seconds':86400}},30)
        self.assertAlmostEqual(e.hook['seconds'],10)
        f=EditList.from_dict({'hook':{'text':'test','seconds':30}},50)
        self.assertAlmostEqual(f.hook['seconds'],30)
    def test_profiles_persist_and_disable(self):
        with tempfile.TemporaryDirectory() as d:
            rec=live.LiveRecorder(Path(d),None,None,None,None,None,None)
            pid=rec.save_profile({'url':'https://twitch.tv/streamer','quality':'best','mode':'auto','captions':True,'auto_start':True,'transcript_only':True,'minimum_hourly':1})
            other=live.LiveRecorder(Path(d),None,None,None,None,None,None)
            self.assertTrue(other.list_profiles()[0]['transcript_only']);other.change_profile(pid,False)
            self.assertFalse(other.list_profiles()[0]['enabled']);other.change_profile(pid,remove=True);self.assertEqual(other.list_profiles(),[])

class ConfigurableInterval(unittest.TestCase):
    @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg unavailable')
    def test_two_twenty_minute_blocks_and_partial_tail(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);live.atomic(p/'session.json',{'interval_minutes':20})
            subprocess.run(['ffmpeg','-hide_banner','-v','error','-f','lavfi','-i','color=s=32x32:r=1','-t','2410','-c:v','libx264','-preset','ultrafast','-g','1','-f','segment','-segment_time',str(live.block_minutes({'interval_minutes':20})*60),'-reset_timestamps','1','-segment_list','blocks.csv','-segment_list_type','csv','-segment_list_size','0','-segment_format','mpegts','part-%05d.ts'],cwd=p,check=True,timeout=60)
            self.assertEqual(live.completed_blocks(p),[('part-00000.ts',1200),('part-00001.ts',1200)])
            self.assertTrue((p/'part-00002.ts').exists())
            self.assertEqual(live.completed_blocks(p,60),[])
    def test_parallel_sessions_independent_and_legacy(self):
        with tempfile.TemporaryDirectory() as d:
            rec=live.LiveRecorder(Path(d),None,None,None,None,None,None)
            with patch.object(rec,'_record',lambda s,p:None):
                ids=[rec.start('https://twitch.tv/streamer1'),rec.start('https://twitch.tv/streamer2',interval_minutes=35)]
            for sid,seconds in zip(ids,[1200,2100]):
                folder=rec.root/sid;(folder/'part-00000.ts').touch();(folder/'blocks.csv').write_text(f'part-00000.ts,0,{seconds}\n')
            values={s['id']:(s['interval_minutes'],s['blocks']) for s in rec.list()}
            self.assertEqual(values,{ids[0]:(20,1),ids[1]:(35,1)})
            self.assertEqual(live.block_minutes({}),60)
            for v in (0,121,True,20.5,'20'):
                with self.assertRaises(ValueError): live.interval_minutes(v)
    def test_profile_update_does_not_stop_or_change_active_capture(self):
        with tempfile.TemporaryDirectory() as d:
            rec=live.LiveRecorder(Path(d),None,None,None,None,None,None)
            pid=rec.save_profile({'url':'https://twitch.tv/streamer','interval_minutes':20})
            with patch.object(rec,'_record',lambda s,p:None):
                sid=rec.start('https://twitch.tv/streamer',interval_minutes=20,watch_id=pid)
            rec.change_profile(pid,minutes=45)
            self.assertFalse(rec.sessions[sid]['stop'].is_set())
            self.assertEqual(rec.list()[0]['interval_minutes'],20)
            other=live.LiveRecorder(Path(d),None,None,None,None,None,None)
            self.assertEqual(other.list_profiles()[0]['interval_minutes'],45)
            self.assertTrue(other.list_profiles()[0]['enabled'])
            other.change_profile(pid,False)
            other.change_profile(pid,minutes=10)
            self.assertFalse(other.list_profiles()[0]['enabled'])
    def test_api_validates_and_saves_interval(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as d:
            app=FastAPI();live.install(app,data_dir=d,db=lambda:None,worker=None,broadcaster=None,ffmpeg=lambda:'ffmpeg',ffprobe=lambda:'ffprobe',queue=None)
            client=TestClient(app)
            url='https://twitch.tv/streamer'
            self.assertEqual(client.post('/localshorts/watch',json={'url':url,'interval_minutes':2}).status_code,422)
            pid=client.post('/localshorts/watch',json={'url':url}).json()['id']
            self.assertEqual(client.get('/localshorts/live').json()['profiles'][0]['interval_minutes'],20)
            self.assertEqual(client.post(f'/localshorts/watch/{pid}',json={'interval_minutes':90}).status_code,200)
            p=client.get('/localshorts/live').json()['profiles'][0]
            self.assertEqual(p['interval_minutes'],90);self.assertTrue(p['enabled'])
            self.assertEqual(client.post(f'/localshorts/watch/{pid}',json={'interval_minutes':121}).status_code,422)
