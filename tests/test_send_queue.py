import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from core.state import StateDB
from server.send_queue import install
from server import youtube_service as service


@pytest.fixture
def setup(tmp_path):
    db_path = tmp_path / 'state.db'
    def db(): return StateDB(db_path)
    d = db(); d.upsert_video('v')
    ids = []
    for i in range(3):
        path = tmp_path / f'{i}.mp4'; path.write_bytes(b'fake rendered clip')
        ids.append(d.add_clip('v', i*50, i*50+40, 90, f'Hook {i}', str(path), title=f'Fertiger Titel {i}', description=f'Beschreibung {i}'))
    service.save_settings(d, {'enabled':True, 'made_for_kids':True, 'notify_subscribers':False})
    service.save_accounts(d,[{'id':'channel1','title':'Test 1','default':True},{'id':'channel2','title':'Test 2'}]); d.close()
    worker = Mock()
    def client():
        app=FastAPI(); install(app, db=db, publish_worker=worker); return TestClient(app)
    return client(), db, ids, worker, client


def future(hours=3): return (datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat()


def add(c, ids): return c.post('/send-queue',json={'clip_ids':ids})
def schedule(c, ids, **kwargs):
    return c.post('/send-queue/schedule',json={'clip_ids':ids,'channel_id':'channel2','start_at':future(),'gap_minutes':60, **kwargs})


def test_stage_persist_reorder_remove(setup):
    c,db,ids,w,reopen=setup
    assert add(c,ids).json()['added']==ids
    assert add(c,[ids[0]]).json()['added']==[]
    assert c.post(f'/send-queue/{ids[2]}/move',json={'direction':-1}).status_code==200
    assert [r['clip_id'] for r in reopen().get('/send-queue').json()['items']]==[ids[0],ids[2],ids[1]]
    assert c.delete(f'/send-queue/{ids[1]}').status_code==200
    d=db(); assert d.get_clip(ids[1]); assert d.conn.execute('SELECT COUNT(*) FROM publish_jobs').fetchone()[0]==0; d.close()
    w.notify.assert_not_called()


def test_schedule_exact_titles_channel_and_spacing(setup):
    c,db,ids,w,_=setup; add(c,ids)
    ordered=ids[::-1]
    result=schedule(c,ordered,gap_minutes=90)
    assert result.status_code==200,result.text
    jobs=result.json()['started']; assert [j['clip_id'] for j in jobs]==ordered
    assert datetime.fromisoformat(jobs[1]['publish_at'])-datetime.fromisoformat(jobs[0]['publish_at'])==timedelta(minutes=90)
    d=db()
    for j in jobs:
        req=json.loads(d.get_publish_job(j['publish_job_id'])['request']); clip=d.get_clip(j['clip_id'])
        assert req['title']==clip['title'] and req['description']==clip['description']
        assert req['privacy']=='private' and req['channel_id']=='channel2' and req['publish_at']==j['publish_at']
        assert req['made_for_kids'] and not req['notify_subscribers']
    d.close(); w.notify.assert_called_once()
    assert schedule(c,ordered).status_code==409
    assert c.delete(f'/send-queue/{ids[0]}').status_code==409


@pytest.mark.parametrize('bad',[{'gap_minutes':0},{'start_at':'2000-01-01T10:00:00Z'},{'channel_id':'unknown'}])
def test_bad_plan_creates_no_jobs(setup,bad):
    c,db,ids,w,_=setup; add(c,ids)
    assert schedule(c,ids,**bad).status_code in (400,422)
    d=db(); assert d.conn.execute('SELECT COUNT(*) FROM publish_jobs').fetchone()[0]==0; d.close(); w.notify.assert_not_called()


def test_missing_file_atomic(setup):
    c,db,ids,w,_=setup; add(c,ids)
    d=db(); Path(d.get_clip(ids[-1])['path']).unlink(); d.close()
    assert schedule(c,ids).status_code==400
    d=db(); assert d.conn.execute('SELECT COUNT(*) FROM publish_jobs').fetchone()[0]==0; d.close()
    assert c.get('/send-queue').json()['items'][-1]['status']=='missing'


def test_status_and_subset(setup):
    c,db,ids,w,_=setup; add(c,ids)
    result=schedule(c,[ids[1]]); job=result.json()['started'][0]['publish_job_id']
    d=db(); d.finish_publish_job(job,'done',youtube_id='abc'); d.close()
    rows=c.get('/send-queue').json()['items']
    assert [r['status'] for r in rows]==['ready','done','ready']; assert rows[1]['youtube_id']=='abc'
    assert c.delete(f'/send-queue/{ids[1]}').status_code==200


def test_quota_and_duplicate_ids(setup):
    c,db,ids,w,_=setup; add(c,ids)
    assert schedule(c,[ids[0],ids[0]]).status_code==400
    d=db(); ledger=service.load_ledger(d)
    for _ in range(99): ledger.record_upload()
    service.save_ledger(d,ledger); d.close()
    assert schedule(c,ids).status_code==400
    d=db(); assert d.conn.execute('SELECT COUNT(*) FROM publish_jobs').fetchone()[0]==0; d.close()


def test_metadata_migration_preview_and_saved_upload(setup):
    c,db,ids,w,reopen=setup
    d=db()
    d.conn.execute('''CREATE TABLE send_queue (clip_id INTEGER PRIMARY KEY, position INTEGER NOT NULL,
        job_id INTEGER, publish_at TEXT NOT NULL DEFAULT '', channel_id TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '')''')
    d.conn.execute('INSERT INTO send_queue(clip_id,position) VALUES (?,1)',(ids[0],))
    d.conn.execute('UPDATE clips SET hashtags=? WHERE id=?',(json.dumps(['#funny','#shorts']),ids[0]))
    d.conn.commit(); d.close()
    item=c.get('/send-queue').json()['items'][0]
    assert item['title']=='Fertiger Titel 0' and item['description']=='Beschreibung 0'
    assert item['tags']==['funny','shorts'] and item['has_video'] and item['duration']==40
    edit={'title':'Neuer Titel','description':'Neue Beschreibung','tags':['#edited','shorts']}
    assert c.patch(f'/send-queue/{ids[0]}/metadata',json=edit).status_code==200
    item=reopen().get('/send-queue').json()['items'][0]
    assert item['title']==edit['title'] and item['description']==edit['description'] and item['tags']==['edited','shorts']
    r=schedule(c,[ids[0]]); assert r.status_code==200,r.text
    d=db(); job=d.get_publish_job(r.json()['started'][0]['publish_job_id']); req=json.loads(job['request']); clip=d.get_clip(ids[0]);
    assert req['title']==edit['title'] and req['description']==edit['description'] and req['tags']==['edited','shorts']
    from server.publisher import _describe
    final=_describe(d,clip,req['description'],hashtags_override=req['send_hashtags'])
    assert '#edited' in final and '#funny' not in final
    assert clip['title']=='Fertiger Titel 0'; d.close()
    assert c.patch(f'/send-queue/{ids[0]}/metadata',json=edit).status_code==409


def test_removing_draft_preserves_video_and_compacts_plan(setup):
    c,db,ids,w,_=setup; add(c,ids)
    assert c.patch(f'/send-queue/{ids[1]}/metadata',json={'title':'Edited','description':'','tags':[]}).status_code==200
    assert c.delete(f'/send-queue/{ids[1]}').status_code==200
    d=db(); assert Path(d.get_clip(ids[1])['path']).read_bytes()==b'fake rendered clip'; d.close()
    assert [r['clip_id'] for r in c.get('/send-queue').json()['items']]==[ids[0],ids[2]]
    r=schedule(c,[ids[0],ids[2]]); assert r.status_code==200
    a,b=r.json()['started']; assert datetime.fromisoformat(b['publish_at'])-datetime.fromisoformat(a['publish_at'])==timedelta(hours=1)


def test_empty_tags_override_and_invalid_title(setup):
    c,db,ids,w,_=setup; add(c,ids)
    assert c.patch(f'/send-queue/{ids[0]}/metadata',json={'title':'<>','description':'','tags':[]}).status_code==400
    assert c.patch(f'/send-queue/{ids[0]}/metadata',json={'title':'Valid','description':'','tags':[]}).status_code==200
    item=c.get('/send-queue').json()['items'][0]; assert item['tags']==[] and item['description']==''


def editor_body(render=None, **kw):
    return {'metadata':{'title':'Edited from editor','description':'Edited description','tags':['shorts','test'],
        'category_id':'24','default_language':'de','made_for_kids':False,'contains_synthetic_media':True,
        'license':'creativeCommon','notify_subscribers':False,'embeddable':False,'public_stats_viewable':False, **kw}, 'render_first':render}


def test_from_editor_no_render_preserves_order_and_options(setup):
    c,db,ids,w,_=setup; add(c,ids[:2])
    r=c.post(f'/send-queue/{ids[0]}/from-editor',json=editor_body()); assert r.status_code==200,r.text
    assert r.json()=={'job_id':None,'staged':True}
    r=c.post(f'/send-queue/{ids[2]}/from-editor',json=editor_body()); assert r.status_code==200
    rows=c.get('/send-queue').json()['items']; assert [r['clip_id'] for r in rows]==ids
    assert rows[0]['title']=='Edited from editor' and rows[0]['upload_options']['default_language']=='de'
    w.notify.assert_not_called()
    r=schedule(c,[ids[0]]); assert r.status_code==200,r.text
    d=db(); req=json.loads(d.get_publish_job(r.json()['started'][0]['publish_job_id'])['request']); d.close()
    assert req['category_id']=='24' and req['default_language']=='de' and req['contains_synthetic_media'] and not req['made_for_kids'] and not req['embeddable']
    assert req['license']=='creativeCommon' and req['privacy']=='private'


def test_from_editor_render_waits_and_follows_new_id(setup):
    c,db,ids,w,_=setup; add(c,ids[:2]); rw=Mock()
    app=FastAPI(); install(app, db=db, publish_worker=w, render_worker=rw); c=TestClient(app)
    cid=ids[0]
    r=c.post(f'/send-queue/{cid}/from-editor',json=editor_body({'render_opts':{'crop':'center'}})); assert r.status_code==200,r.text
    jid=r.json()['job_id']; assert jid and not r.json()['staged']; rw.notify.assert_called_once(); w.notify.assert_not_called()
    assert c.get('/send-queue').json()['items'][0]['status']=='rendering'
    assert schedule(c,[cid]).status_code==409
    assert c.post(f'/send-queue/{cid}/from-editor',json=editor_body()).status_code==409
    assert c.delete(f'/send-queue/{cid}').status_code==409
    # Simulate the real render worker replacing the old row and calling its staging hook.
    from server.send_queue import stage_editor_clip
    d=db(); payload=json.loads(d.get_job(jid)['payload']); assert payload['render_opts']['crop']=='center'
    old=d.get_clip(cid); d.conn.execute('DELETE FROM clips WHERE id=?',(cid,)); d.conn.commit()
    new=d.add_clip('v',0,40,90,'New render',old['path'],title='New file')
    d.conn.execute('BEGIN IMMEDIATE'); stage_editor_clip(d,cid,new,payload['send_after_render']); d.conn.commit(); d.finish_job(jid,'done'); d.close()
    rows=c.get('/send-queue').json()['items']; assert [r['clip_id'] for r in rows]==[new,ids[1]]
    assert rows[0]['title']=='Edited from editor' and rows[0]['status']=='ready'
    w.notify.assert_not_called()


def test_from_editor_failed_render_never_stages(setup):
    c,db,ids,w,_=setup; rw=Mock(); app=FastAPI(); install(app,db=db,publish_worker=w,render_worker=rw); c=TestClient(app)
    r=c.post(f'/send-queue/{ids[0]}/from-editor',json=editor_body({'render_opts':{}})); assert r.status_code==200,r.text
    d=db(); d.finish_job(r.json()['job_id'],'failed','FFmpeg failed'); d.close()
    assert c.get('/send-queue').json()['items']==[]; w.notify.assert_not_called()


def test_sent_mark_survives_removal_and_restart(setup):
    from server.send_queue import clip_send_state
    c,db,ids,w,reopen=setup; cid=ids[0]
    d=db(); assert clip_send_state(d,cid)=='open'; d.close()
    add(c,[cid]); d=db(); assert clip_send_state(d,cid)=='staged'; d.close()
    job=schedule(c,[cid]).json()['started'][0]['publish_job_id']
    d=db(); assert clip_send_state(d,cid)=='uploading'
    d.finish_publish_job(job,'done',youtube_id='already-uploaded'); assert clip_send_state(d,cid)=='scheduled'; d.close()
    assert c.delete(f'/send-queue/{cid}').status_code==200
    assert reopen().get('/send-queue').json()['items']==[]
    assert add(c,[cid]).json()['added']==[]
    assert c.post(f'/send-queue/{cid}/from-editor',json=editor_body()).status_code==409
    d=db(); assert clip_send_state(d,cid)=='scheduled'; d.close()


def test_direct_upload_status_and_uncertain_upload(setup):
    from server.send_queue import clip_send_state
    c,db,ids,w,_=setup; d=db()
    d.record_publish(ids[0],{'youtube_id':'existing','state':'uploaded','actual_privacy':'public'})
    assert clip_send_state(d,ids[0])=='sent'
    d.set_upload_check(ids[0],checked_at=future(),state='rejected'); assert clip_send_state(d,ids[0])=='check'
    d.close(); add(c,[ids[1]]); job=schedule(c,[ids[1]]).json()['started'][0]['publish_job_id']
    d=db(); d.finish_publish_job(job,'interrupted'); assert clip_send_state(d,ids[1])=='check'; d.close()
    assert c.delete(f'/send-queue/{ids[1]}').status_code==200
    assert add(c,ids[:2]).json()['added']==[]


def test_finished_job_history_follows_render_id(setup):
    from server.send_queue import clip_send_state
    c,db,ids,w,_=setup; add(c,[ids[0]])
    jid=schedule(c,[ids[0]]).json()['started'][0]['publish_job_id']
    d=db(); d.finish_publish_job(jid,'done',youtube_id='abc'); d.follow_clip_id(ids[0],ids[2])
    assert clip_send_state(d,ids[2])=='scheduled'; d.close()
    assert add(c,[ids[2]]).json()['added']==[]
