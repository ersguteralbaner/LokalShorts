import json
import shutil
import subprocess as sp
from pathlib import Path
import pytest
from server import live_context as c

SID='a'*32

def test_segments_shift_and_clip():
    rows=[{'start':1,'end':4,'text':'one two','words':[{'start':1,'end':2,'word':'one'},{'start':2,'end':4,'word':'two'}]}]
    assert c.slice_segments(rows,2,3,10)==[{'start':10,'end':11,'text':'two','words':[{'start':10,'end':11,'word':'two'}]}]

def test_block_csv_rejects_bad_names(tmp_path):
    (tmp_path/'blocks.csv').write_text('part-00000.ts,0,20\n../part-00001.ts,20,40\npart-00002.ts,40,nan\npart-00003.ts,40,45\n')
    assert c.block_rows(tmp_path)=={0:(0.,20.,'part-00000.ts'),3:(40.,45.,'part-00003.ts')}

@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='ffmpeg missing')
def test_actual_join_closed_and_growing(tmp_path):
    folder=tmp_path/'live-recordings'/SID;folder.mkdir(parents=True)
    sp.run(['ffmpeg','-y','-v','error','-f','lavfi','-i','testsrc2=s=64x64:r=10','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','48','-c:v','libx264','-preset','ultrafast','-g','10','-c:a','aac','-f','segment','-segment_time','20','-reset_timestamps','1','-segment_list','blocks.csv','-segment_list_type','csv','part-%05d.ts'],cwd=folder,check=True,timeout=60)
    # Simulate third file still being written (not yet in CSV).
    (folder/'blocks.csv').write_text('part-00000.ts,0,20\npart-00001.ts,20,40\n')
    row={'id':7,'video_id':f'local_live_{SID}_00001','start_s':18,'end_s':19.5}
    info=c.build(tmp_path,row,3,6,lambda:'ffmpeg',lambda:'ffprobe')
    assert len(info['pieces'])==2
    assert info['start']==pytest.approx(3,abs=.1)
    assert info['end']==pytest.approx(4.5,abs=.1)
    assert info['duration']==pytest.approx(10.5,abs=.25)
    vid,meta=c.persist(tmp_path,info['token'],row)
    assert (tmp_path/'downloads'/f'{vid}.mp4').is_file()
    assert c.origin(tmp_path,vid)==(SID,None,35)
    with pytest.raises(ValueError):c.persist(tmp_path,info['token'],{**row,'id':8})
    # Re-open after original clip has been expanded: use the same session
    # clock, never a new analysis job or an unrelated stream.
    alias={'id':8,'video_id':vid,'start_s':1,'end_s':5}
    plan=c.plan(tmp_path,alias,20,0,lambda:'ffprobe')
    assert [p['index'] for p in plan['pieces']]==[0,1]
    assert plan['start']==pytest.approx(20)
    # A missing next block is never skipped to a different segment.
    (folder/'part-00002.ts').unlink()
    clipped=c.plan(tmp_path,row,3,6,lambda:'ffprobe')
    assert clipped['duration']==pytest.approx(5,abs=.15)


def test_original_video_not_live(tmp_path):
    assert c.plan(tmp_path,{'video_id':'abcdefghijk'},10,10,lambda:'ffprobe') is None


def test_render_worker_uses_new_source_and_keeps_other_clips(tmp_path,monkeypatch):
    from core.state import StateDB
    from server.jobs import Worker
    from core import pipeline
    from server import jobs
    from types import SimpleNamespace
    db=StateDB(tmp_path/'state.db')
    old=f'local_live_{SID}_00000'; nxt=f'local_live_{SID}_00001'
    db.upsert_video(old,title='Live',channel_name='creator',duration=1200)
    opts={'caption_lines':[{'start':0,'end':2,'text':'fixed'}]}
    old_file=tmp_path/'old.mp4';old_file.write_bytes(b'old')
    cid=db.add_clip(old,1170,1180,90,'hook',path=str(old_file),title='Keep title',render_opts=json.dumps(opts))
    other=db.add_clip(old,5,20,80,'other')
    token='b'*32; folder=tmp_path/'live-context';folder.mkdir();(folder/(token+'.mp4')).write_bytes(b'preview')
    meta={'session':SID,'original_video':old,'original_clip':cid,'global_start':1160,'global_end':1240,'start':10,'end':20,'duration':80,'pieces':[{'video_id':old,'start':1160,'end':1200,'offset':0},{'video_id':nxt,'start':0,'end':40,'offset':40}]}
    (folder/(token+'.json')).write_text(json.dumps(meta))
    transcripts=tmp_path/'transcripts';transcripts.mkdir()
    for vid,t in ((old,1170),(nxt,1)):
        (transcripts/(vid+'.json')).write_text(json.dumps({'language':'de','segments':[{'start':t,'end':t+2,'text':'spoken','words':[{'start':t,'end':t+2,'word':'spoken'}]}]}))
    out=tmp_path/'new.mp4';seen={}
    def render(source,candidate,segments,clip_dir,config,render_opts,content_lang):
        seen.update(source=source,start=candidate.start,end=candidate.end,segments=segments,opts=render_opts)
        out.write_bytes(b'new');return out,json.dumps(render_opts)
    monkeypatch.setattr(pipeline,'_render_files',render)
    events=[];monkeypatch.setattr(jobs.broadcaster,'publish',events.append)
    fake=SimpleNamespace(config={'paths':{'data_dir':str(tmp_path)},'clips':{},'whisper':{'model':'auto','device':'auto'}})
    try:
        Worker._rerender_clip(fake,db,{'clip_id':cid,'start':0,'end':80,'live_context_token':token,'render_opts':{}})
        alias='local_ctx_'+token;new=db.clips_for_video(alias)[0]
        assert db.get_clip(cid) is None and db.get_clip(other) is not None
        assert new['title']=='Keep title' and new['start_s']==0 and new['end_s']==80
        assert seen['source'].stem==alias and seen['segments'][1].start==41
        assert any(line['text']=='fixed' and line['start']==10 for line in seen['opts']['caption_lines'])
        assert events[-1]['old_video_id']==old and events[-1]['video_id']==alias
    finally:db.close()


def test_delete_recordings_preserves_clips_and_protects_jobs(tmp_path):
    from core.state import StateDB
    from server.localshorts_addons import LiveRecorder
    dbpath=tmp_path/'state.db';make_db=lambda:StateDB(dbpath)
    recorder=LiveRecorder(tmp_path,make_db,None,None,None,None,None)
    folder=recorder.root/SID;folder.mkdir();(folder/'session.json').write_text(json.dumps({'id':SID,'interval_minutes':20}))
    name='part-00000.ts';raw=folder/name;raw.write_bytes(b'raw');(folder/'blocks.csv').write_text(f'{name},0,1200\n');(folder/(name+'.queued')).touch()
    vid=f'local_live_{SID}_00000';downloads=tmp_path/'downloads';downloads.mkdir();source=downloads/(vid+'.mp4');source.write_bytes(b'video')
    clip=tmp_path/'rendered.mp4';clip.write_bytes(b'clip');d=make_db();d.upsert_video(vid,title='test',duration=1200);cid=d.add_clip(vid,1,2,90,'test',path=str(clip));job=d.add_job('process','{}',video_id=vid);d.close()
    with pytest.raises(ValueError,match='Auftrag'):recorder.delete_recording_block(SID,0,True)
    assert raw.exists() and source.exists()
    d=make_db();d.finish_job(job,'done');d.close()
    recorder.delete_recording_block(SID,0)
    assert not raw.exists() and source.exists() and clip.exists()
    recorder.delete_recording_block(SID,0,True)
    assert not source.exists() and clip.exists()
    d=make_db();assert d.get_clip(cid) is not None;d.close()
    assert (folder/(name+'.queued')).exists()

@pytest.mark.skipif(not shutil.which('ffmpeg'),reason='ffmpeg missing')
def test_twenty_minute_boundary_and_one_minute_after(tmp_path):
    folder=tmp_path/'live-recordings'/SID;folder.mkdir(parents=True)
    for i,color,duration in ((0,'red',1200),(1,'blue',90)):
        sp.run(['ffmpeg','-y','-v','error','-f','lavfi','-i',f'color=c={color}:s=32x32:r=2','-f','lavfi','-i','anullsrc=r=8000:cl=mono','-t',str(duration),'-c:v','libx264','-preset','ultrafast','-g','2','-c:a','aac','-f','mpegts',str(folder/f'part-{i:05d}.ts')],check=True,timeout=60)
    (folder/'blocks.csv').write_text('part-00000.ts,0,1200\n')
    row={'id':1,'video_id':f'local_live_{SID}_00000','start_s':1160,'end_s':1170}
    info=c.build(tmp_path,row,0,60,lambda:'ffmpeg',lambda:'ffprobe')
    assert info['global_end']==1230 and len(info['pieces'])==2
    assert info['duration']==pytest.approx(70,abs=.2)
    # The first portion is the original block, the second is the next one.
    path=tmp_path/'live-context'/(info['token']+'.mp4')
    def pixel(t):
        x=sp.run(['ffmpeg','-v','error','-ss',str(t),'-i',str(path),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True,timeout=15).stdout
        return x[:3]
    r,g,b=pixel(35);assert r>200 and b<40
    r,g,b=pixel(45);assert b>200 and r<40
