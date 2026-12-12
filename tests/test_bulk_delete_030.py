import json
from pathlib import Path
import pytest
from core.state import StateDB
from server.video_delete import delete_all_library_media, DeleteBlocked


def put(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b'local media')
    return p


@pytest.fixture
def library(tmp_path):
    d=StateDB(tmp_path/'state.db')
    yield d,tmp_path
    d.close()


def setup(d,root):
    d.upsert_video('local_a',title='test')
    source=put(root/'downloads'/'local_a.mp4')
    clip=put(root/'clips'/'Creator'/'Title [local_a]'/'clip.mp4')
    cid=d.add_clip('local_a',0,10,90,'Hook',str(clip))
    raw=put(root/'live-recordings'/('a'*32)/'part-00000.ts')
    tail=put(raw.with_name('part-00001.ts'))
    marker=put(raw.with_name(raw.name+'.queued'))
    profile=put(root/'live-recordings'/'profiles.json')
    ext=put(root/'exports'/'external.mp4')
    cache=put(root/'previews'/'clip.mp4')
    orphan=put(root/'downloads'/'old-unregistered.mp4')
    d.conn.execute('CREATE TABLE send_queue(clip_id INTEGER PRIMARY KEY)')
    d.conn.execute('INSERT INTO send_queue VALUES (?)',(cid,));d.conn.commit()
    return (source,clip,raw,tail,cache,orphan),(marker,profile,ext),cid


def test_bulk_clears_library_and_unimported_raw_preserving_settings(library):
    d,root=library;remove,keep,cid=setup(d,root)
    result=delete_all_library_media(d,root)
    assert (result['videos_deleted'],result['clips_deleted'],result['files_deleted'])==(1,1,len(remove))
    assert result['videos_skipped']==0
    assert not any(p.exists() for p in remove)
    assert all(p.exists() for p in keep)
    assert not d.known_video_ids()
    assert not d.conn.execute('SELECT * FROM clips').fetchall()
    assert not d.conn.execute('SELECT * FROM send_queue').fetchall()
    assert delete_all_library_media(d,root)['files_deleted']==0


def add_old(d,root,vid='local_old'):
    d.upsert_video(vid,title='old')
    source=put(root/'downloads'/f'{vid}.mp4')
    clip=put(root/'clips'/'Creator'/f'Title [{vid}]'/'clip.mp4')
    cid=d.add_clip(vid,0,10,90,'Hook',str(clip))
    return source,clip,cid


@pytest.mark.parametrize('kind',['process','render','running_render','upload','translate','preview'])
def test_pending_job_protects_only_its_video(library,kind):
    d,root=library;remove,keep,cid=setup(d,root)
    old,oldclip,oldcid=add_old(d,root)
    if kind=='upload':
        d.conn.execute("INSERT INTO publish_jobs(clip_id,video_id,created_at,updated_at) VALUES (?,?,?,?)",(cid,'local_a','',''));d.conn.commit()
    elif kind=='preview':
        from server.video_delete import protect_preview
        result=protect_preview(lambda clip_id: delete_all_library_media(d,root))(cid)
    else:
        payload={'clip_ids':[cid]} if kind=='translate' else {'clip_id':cid}
        jid=d.add_job('render' if kind=='running_render' else kind,json.dumps(payload),video_id='local_a' if kind=='process' else '')
        if kind=='running_render': d.set_job(jid,status='running')
    if kind!='preview': result=delete_all_library_media(d,root)
    assert (result['videos_deleted'],result['videos_skipped'],result['clips_skipped'])==(1,1,1)
    assert not old.exists() and not oldclip.exists()
    assert all(p.exists() for p in (remove[0],remove[1],remove[4],remove[5])+keep)
    assert not remove[2].exists() and not remove[3].exists()
    assert result['files_skipped']==4
    assert d.known_video_ids()=={'local_a'}


def test_active_live_session_does_not_block_old_video(library):
    d,root=library;remove,keep,cid=setup(d,root)
    sid='a'*32
    result=delete_all_library_media(d,root,active_sessions={sid})
    assert result['videos_deleted']==1
    assert remove[2].exists() and remove[3].exists()
    assert all(p.exists() for p in keep)
    assert result['files_skipped']==2


def test_symlink_skips_only_unsafe_video(library):
    d,root=library;remove,keep,cid=setup(d,root)
    old,oldclip,_=add_old(d,root)
    remove[0].unlink();remove[0].symlink_to(keep[-1])
    result=delete_all_library_media(d,root)
    assert result['videos_skipped']==1 and result['videos_deleted']==1
    assert keep[-1].exists() and remove[1].exists()
    assert not old.exists() and not oldclip.exists()


def test_only_two_right_edge_arrows_and_matching_preview():
    from PIL import Image
    root=Path(__file__).resolve().parents[1]
    path=root/'assets/c2a/overlay.png'
    assert path.read_bytes()==(root/'ui/src/renderer/src/assets/c2a.png').read_bytes()
    with Image.open(path) as im:
        a=im.getchannel('A')
        assert im.size==(1080,1920)
        assert a.crop((0,0,1080,1000)).getbbox() is None
        assert a.crop((850,1000,1080,1145)).getbbox() is not None
        assert a.crop((850,1170,1080,1320)).getbbox() is not None
        assert a.crop((0,1364,1080,1920)).getbbox() is None
