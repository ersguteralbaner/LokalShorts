import json
from pathlib import Path
import pytest
from core.state import StateDB
from server.video_delete import delete_library_video, DeleteBlocked


def put(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'video')
    return p


@pytest.fixture
def library(tmp_path):
    d=StateDB(tmp_path/'state.db')
    yield d,tmp_path
    d.close()


def setup(d,root,vid):
    d.upsert_video(vid,title='test')
    source=put(root/'downloads'/f'{vid}.mp4')
    clip=put(root/'clips'/'Creator'/f'Title [{vid}]'/'clip.mp4')
    cid=d.add_clip(vid,0,10,90,'Hook',str(clip))
    return source,clip,cid


def test_removes_raw_mp4_and_clips_but_not_adjacent_block(library):
    d,root=library
    sid='a'*32; vid=f'local_live_{sid}_00000'; next_vid=f'local_live_{sid}_00001'
    source,clip,cid=setup(d,root,vid)
    other,otherclip,_=setup(d,root,next_vid)
    folder=root/'live-recordings'/sid
    raw=put(folder/'part-00000.ts'); adjacent=put(folder/'part-00001.ts')
    marker=put(folder/'part-00000.ts.queued')
    (folder/'blocks.csv').write_text('part-00000.ts,0,1200\npart-00001.ts,1200,2400\n')
    transcript=put(root/'transcripts'/f'{vid}.json')
    d.conn.execute('CREATE TABLE send_queue(clip_id INTEGER PRIMARY KEY)')
    d.conn.execute('INSERT INTO send_queue VALUES (?)',(cid,));d.conn.commit()
    assert delete_library_video(d,root,vid)=={'deleted':vid}
    assert not any(p.exists() for p in (source,clip,raw,transcript))
    assert all(p.exists() for p in (other,otherclip,adjacent,marker))
    assert vid not in d.known_video_ids() and next_vid in d.known_video_ids()
    assert not d.conn.execute('SELECT * FROM send_queue').fetchall()


@pytest.mark.parametrize('kind',['process','render'])
def test_active_job_blocks_deletion(library,kind):
    d,root=library; vid='local_test'; source,clip,cid=setup(d,root,vid)
    d.add_job(kind,json.dumps({'clip_id':cid} if kind=='render' else {}),video_id=vid if kind=='process' else '')
    with pytest.raises(DeleteBlocked,match='Auftrag'):
        delete_library_video(d,root,vid)
    assert source.exists() and clip.exists()


def test_unfinalized_raw_is_protected(library):
    d,root=library; sid='b'*32; vid=f'local_live_{sid}_00000'; source,clip,_=setup(d,root,vid)
    raw=put(root/'live-recordings'/sid/'part-00000.ts')
    with pytest.raises(DeleteBlocked,match='abgeschlossen'):
        delete_library_video(d,root,vid)
    assert raw.exists() and source.exists() and clip.exists()


def test_shared_clip_path_protected(library):
    d,root=library; source,clip,_=setup(d,root,'local_a')
    d.upsert_video('local_b');d.add_clip('local_b',0,10,80,'Other',str(clip))
    with pytest.raises(DeleteBlocked,match='anderen Video'):
        delete_library_video(d,root,'local_a')
    assert source.exists() and clip.exists()


def test_external_symlink_protected(library,tmp_path):
    d,root=library;source,clip,_=setup(d,root,'local_a')
    external=put(root/'unrelated.mp4');source.unlink();source.symlink_to(external)
    with pytest.raises(DeleteBlocked,match='Verknüpfte'):
        delete_library_video(d,root,'local_a')
    assert external.exists() and clip.exists()
