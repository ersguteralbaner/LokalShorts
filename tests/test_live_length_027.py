import pytest
from analysis.live_length import configure_live_length, enforce_live_length, fit_live_window
from core.models import ClipCandidate, Rejection, Segment
from server.localshorts_addons import LiveRecorder, clip_seconds


def test_configuration():
    cfg={'min_duration':10,'max_duration':60}
    configure_live_length(cfg,60)
    assert cfg == {'min_duration':60,'max_duration':90,'live_min_clip_seconds':60}
    configure_live_length(cfg,180)
    assert cfg['max_duration']==180
    with pytest.raises(ValueError): configure_live_length(cfg,0)
    with pytest.raises(ValueError): clip_seconds(True)


def test_complete_context_and_source_boundary():
    segments=[Segment(i,i+10,'Satz fertig.' if i!=60 else 'Halber Satz') for i in range(0,100,10)]
    c=ClipCandidate(10,30,90)
    fitted=fit_live_window(c,segments,100,60,90)
    assert fitted.start<=10 and fitted.end>=30 and 60<=fitted.duration<=90
    assert fitted.end!=70 or fitted.start==0
    assert c.start==10 and c.end==30
    assert fit_live_window(c,segments,45,60,90) is None


def test_forward_and_backward():
    seg=[Segment(i,i+10,'Fertig.') for i in range(0,100,10)]
    assert fit_live_window(ClipCandidate(10,20,90),seg,100,60,90).end==70
    assert fit_live_window(ClipCandidate(80,90,90),seg,100,60,90).duration>=60


def test_no_empty_padding_or_short_reserve():
    c=ClipCandidate(5,15,90)
    seg=[Segment(5,15,'Fertig.'),Segment(80,90,'Anderes Thema.')]
    kept, dropped=enforce_live_length([c],[Rejection(ClipCandidate(5,15,30),'below_min_score')],seg,100,60,90)
    assert not kept and all(r.reason=='live_duration_unavailable' for r in dropped)


def test_already_long_and_dedup():
    c=ClipCandidate(5,70,90)
    kept,dropped=enforce_live_length([c,ClipCandidate(7,72,80)],[],[],100,60,90)
    assert len(kept)==1 and kept[0].start==5 and dropped[0].reason=='timestamp_overlap'


def test_profile_settings_persist(tmp_path):
    import threading,json
    rec=LiveRecorder.__new__(LiveRecorder)
    rec.lock=threading.RLock();rec.profiles={};rec.profiles_file=tmp_path/'profiles.json';rec.next_check={};rec.watch_status={};rec.sessions={};rec.checking=set();rec.last_check={}
    pid=rec.save_profile({'url':'https://www.twitch.tv/testchannel'})
    assert rec.list_profiles()[0]['min_clip_seconds']==60
    rec.change_profile(pid,min_clip_seconds=90)
    assert json.loads(rec.profiles_file.read_text())[0]['min_clip_seconds']==90
    assert rec.list_profiles()[0]['min_clip_seconds']==90


def test_already_long_but_sentence_cut_off():
    c=ClipCandidate(0,60,90)
    seg=[Segment(0,55,'Vorgeschichte.'),Segment(55,61,'Das war noch nicht'),Segment(61,67,'das Ende.'),Segment(67,74,'Neues Thema.')]
    assert fit_live_window(c,seg,80,60,90).end==67
    assert fit_live_window(c,seg,80,60,65).end==60
