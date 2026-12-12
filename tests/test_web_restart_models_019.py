import json
from unittest.mock import patch
import pytest
from server.localshorts_addons import LiveRecorder, install
from llm.manager import local_model_status


def test_restart_preserves_options_and_original(tmp_path):
    r=LiveRecorder(tmp_path,None,None,None,None,None,None)
    with patch.object(r,'_record',lambda s,p:None):
        sid=r.start('https://www.twitch.tv/Example',quality='720p,best',mode='gaming',captions=False,auto_start=False,transcript_only=True,minimum_hourly=3,interval_minutes=35)
        folder=r.root/sid
        original=(folder/'session.json').read_bytes()
        (folder/'part-00000.ts').write_bytes(b'old recording')
        with pytest.raises(ValueError,match='läuft noch'):r.restart(sid)
        r.sessions[sid]['done'].set()
        new=r.restart(sid)
        assert new!=sid
        m=json.loads((r.root/new/'session.json').read_text())
        for k in ('url','quality','mode','captions','auto_start','transcript_only','minimum_hourly','interval_minutes'):
            assert m[k]==json.loads(original)[k]
        assert (folder/'session.json').read_bytes()==original
        assert (folder/'part-00000.ts').read_bytes()==b'old recording'
        with pytest.raises(ValueError,match='bereits'):r.restart(sid)


def test_restart_old_session_after_server_restart(tmp_path):
    r=LiveRecorder(tmp_path,None,None,None,None,None,None)
    sid='a'*32; folder=r.root/sid; folder.mkdir()
    (folder/'session.json').write_text(json.dumps({'id':sid,'url':'https://www.youtube.com/@example/live','platform':'youtube','channel':'example','started':'old'}))
    with patch.object(r,'_record',lambda s,p:None):
        new=r.restart(sid)
    assert r.sessions[new]['interval_minutes']==60
    assert r.sessions[new]['url']=='https://www.youtube.com/@example/live'
    for invalid in ('../outside','z'*32,'b'*32):
        with pytest.raises(ValueError):r.restart(invalid)


def test_restart_route(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app=FastAPI();install(app,data_dir=tmp_path,db=lambda:None,worker=None,broadcaster=None,ffmpeg=lambda:'ffmpeg',ffprobe=lambda:'ffprobe',queue=None)
    c=TestClient(app)
    with patch.object(LiveRecorder,'_record',lambda self,s,p: s['done'].set()):
        sid=c.post('/localshorts/live',json={'url':'https://www.twitch.tv/example'}).json()['id']
        res=c.post(f'/localshorts/live/{sid}/restart',json={})
    assert res.status_code==200
    assert res.json()['id']!=sid
    assert c.post('/localshorts/live/'+'0'*32+'/restart',json={}).status_code==409


@pytest.mark.parametrize('spec,names,want,found',[
    ('ollama/gemma:7b',['qwen:8b'],'qwen:8b',False),
    ('ollama/gemma4',['gemma4:26b'],'gemma4:26b',True),
    ('gemma4:26b',['gemma4:26b'],'gemma4:26b',True),
    ('ollama/gemma:7b',[],None,False),
    ('openrouter/google/gemma-4',['gemma4:26b'],None,None),
])
def test_model_status(spec,names,want,found):
    status=local_model_status(spec,names)
    assert status['effective_model']==want
    assert status['configured_installed'] is found
