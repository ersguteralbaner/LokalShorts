import json
from types import SimpleNamespace
import pytest
from analysis.metadata import clean_hook_title, generate_metadata_batch
from core.models import ClipCandidate, Segment
from video_editor.overlay import shorts_preset, clean_hook, ensure_hook
from server.localshorts_addons import offline_response

@pytest.mark.parametrize('bad',[None,'Das','Das ist eine wirklich viel zu lange Überschrift','Das musst du sehen','#Test für dich','ein {} Test'])
def test_invalid(bad):
    assert clean_hook_title(bad)==''

def test_batch_hook_and_retry():
    class Model:
        calls=0
        def generate(self,prompt,**kw):
            self.calls+=1
            if self.calls==1:
                assert 'German on-video headline' in prompt
                return json.dumps({'items':[{'index':0,'title':'Upload Titel lang','description':'Beschreibung','hashtags':[],'hook_title':'Warum Mieten weiter steigen'},{'index':1,'title':'Anderer Upload','description':'','hashtags':[],'hook_title':'zu kurz'}]})
            assert 'Panikverkauf' in prompt and '3 bis 5' in prompt
            return json.dumps({'items':[{'index':1,'hook_title':'Psychologie des Panikverkaufs'}]})
    m=Model(); c=[ClipCandidate(start=0,end=10,score=90,hook='Miete'),ClipCandidate(start=11,end=20,score=90,hook='Panikverkauf')]
    r=generate_metadata_batch(c,[Segment(0,10,'Mieten steigen'),Segment(11,20,'Panikverkauf')],'Video',m)
    assert [v.hook_title for v in r]==['Warum Mieten weiter steigen','Psychologie des Panikverkaufs']
    assert r[0].title=='Upload Titel lang' and m.calls==2

def test_rounded_style(tmp_path):
    h={**shorts_preset(),'text':'Psychologie des Panikverkaufs','seconds':3}
    assert clean_hook(h)==h
    out=ensure_hook(None,tmp_path/'hook.ass',h).read_text()
    assert r'\p1' in out and 'Dialogue: 2' in out and 'Panikverkaufs' in out

@pytest.mark.parametrize('text,want',[('No playable streams found',True),('This live event will begin shortly',True),('Connection timed out',False),('403 Forbidden',False)])
def test_offline_classification(text,want):
    assert offline_response(text)==want

@pytest.mark.parametrize('message,delay',[('No playable streams found',60),('Connection timed out',15)])
def test_retry_delay(monkeypatch,message,delay):
    import threading,time
    from server import localshorts_addons as mod
    rec=object.__new__(mod.LiveRecorder)
    p={'id':'p','enabled':True,'url':'https://www.twitch.tv/test'}
    rec.profiles={'p':p};rec.lock=threading.RLock();rec.stop_all=threading.Event()
    rec.checking={'p'};rec.watch_status={};rec.next_check={};rec.last_check={};rec.sessions={}
    monkeypatch.setattr(mod.sp,'run',lambda *a,**k: SimpleNamespace(returncode=1,stdout='',stderr=message))
    rec._check_profile('p',dict(p))
    assert delay-1<=rec.next_check['p']-time.monotonic()<=delay
    assert rec.last_check['p'] and not rec.checking
