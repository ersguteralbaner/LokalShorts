from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import time
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
import pytest
from server.tiktok_manager import Manager, PostIn, install, schedule_value, caption_for

class FakeDB:
    def __init__(self, path): self.path=path
    def get_clip(self, i):
        if i not in (1,2,3): return None
        return {'id':i,'path':str(self.path),'title':'Ein guter Clip','hook':'Hook','hashtags':'["#Test", "Shorts"]'}
    def close(self): pass

@pytest.fixture
def manager(tmp_path):
    p=tmp_path/'clip.mp4';p.write_bytes(b'fake')
    m=Manager(tmp_path,lambda:FakeDB(p))
    m.python.parent.mkdir(parents=True);m.python.touch();m.marker.write_text('2.1.0')
    with m.connect() as c:c.execute("INSERT INTO accounts VALUES ('test','ready')")
    return m

def wait(m):
    for _ in range(200):
        if not m.activity: return
        time.sleep(.01)
    raise AssertionError('worker stuck')

def test_stage_duplicate_and_caption(manager):
    assert manager.add([1,1,2,999])=={'added':[1,2],'skipped':[999]}
    assert manager.add([1])=={'added':[],'skipped':[1]}
    assert manager.snapshot()['items'][0]['caption']=='Ein guter Clip\n\n#Test #Shorts'

def test_schedule():
    assert schedule_value('') is None
    assert schedule_value((datetime.now(timezone.utc)+timedelta(days=1)).isoformat())
    for s in ('nonsense', '2020-01-01T12:00:00', (datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()):
        with pytest.raises(HTTPException):schedule_value(s)

def test_publish_success_and_no_duplicates(manager,monkeypatch):
    manager.add([1]);manager.prepare(1,PostIn(account='test',caption='Test #a'))
    calls=[]
    def run(*a,**kw):
        calls.append(a);return subprocess.CompletedProcess([],0,'LS_RESULT:{"ok":true,"video_id":"abc"}\n','')
    monkeypatch.setattr(manager,'run',run);manager.publish();wait(manager)
    assert manager.snapshot()['items'][0]['status']=='sent'
    assert len(calls)==1
    with pytest.raises(HTTPException):manager.prepare(1,PostIn(account='test',caption='Test'))
    manager.publish();wait(manager);assert len(calls)==1

def test_uncertain_stops_batch(manager,monkeypatch):
    manager.add([1,2]);
    for i in (1,2):manager.prepare(i,PostIn(account='test',caption='Test'))
    monkeypatch.setattr(manager,'run',lambda *a,**k:subprocess.CompletedProcess([],1,'',''))
    manager.publish();wait(manager)
    assert {i['clip_id']:i['status'] for i in manager.snapshot()['items']}=={1:'check',2:'queued'}
    with pytest.raises(HTTPException):manager.prepare(1,PostIn(account='test',caption='Test'))

def test_safe_failure_retry(manager,monkeypatch):
    manager.add([1]);manager.prepare(1,PostIn(account='test',caption='Test'))
    monkeypatch.setattr(manager,'run',lambda *a,**k:subprocess.CompletedProcess([],0,'LS_RESULT:{"ok":false,"safe":true}\n',''))
    manager.publish();wait(manager);assert manager.snapshot()['items'][0]['status']=='failed'
    manager.prepare(1,PostIn(account='test',caption='Test again'))
    assert manager.snapshot()['items'][0]['status']=='queued'

def test_recovery(manager):
    manager.add([1,2]);
    with manager.connect() as c:
        c.execute("UPDATE jobs SET status='running' WHERE clip_id=1")
        c.execute("UPDATE jobs SET status='queued' WHERE clip_id=2")
    restarted=Manager(manager.data_dir,manager.db)
    assert {i['clip_id']:i['status'] for i in restarted.snapshot()['items']}=={1:'check',2:'staged'}

def test_local_routes(tmp_path):
    p=tmp_path/'clip.mp4';p.write_bytes(b'fake')
    a=FastAPI();install(a,db=lambda:FakeDB(p),data_dir=tmp_path)
    local=TestClient(a,base_url='http://localhost',client=('127.0.0.1',1234))
    lan=TestClient(a,base_url='http://localhost',client=('192.168.1.2',1234))
    assert local.get('/tiktok-manager').status_code==200
    assert lan.get('/tiktok-manager').status_code==403
    assert local.post('/tiktok-manager/add',json={'clip_ids':[1]}).status_code==403
    assert local.post('/tiktok-manager/add',json={'clip_ids':[1]},headers={'X-LocalShorts-TikTok':'1'}).json()['added']==[1]
