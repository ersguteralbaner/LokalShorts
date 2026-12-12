from types import SimpleNamespace
from gaming import compose, layout


def plan():
    return layout.plan(640, 360, {'preset':'split','cam':[0,0,.25,.5],'game_fit':'fit'})


def prepare(monkeypatch, run):
    monkeypatch.setattr(compose, '_cuda_status', {})
    monkeypatch.setattr(compose, 'video_encoder_args', lambda: ['-c:v','h264_nvenc'])
    monkeypatch.setattr(compose, 'source_probe', lambda p: {'source_codec_name':'h264','source_pix_fmt':'yuv420p','source_width':'640','source_height':'360'})
    monkeypatch.setattr(compose, '_cuda_failure', lambda *args: None)
    monkeypatch.setattr(compose.subprocess, 'run', run)


def test_failed_probes_only_once_per_layout(monkeypatch,tmp_path):
    calls=[]
    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(returncode=int('-frames:v' in cmd), stderr='specific CUDA error')
    prepare(monkeypatch,run)
    for i in range(10):
        compose.render(tmp_path/f'in{i}.mp4',tmp_path/f'out{i}.mp4',plan(),ass_path=tmp_path/f'cap{i}.ass')
    assert len(calls)==12
    assert sum('-frames:v' in cmd for cmd in calls)==2
    assert all('-init_hw_device' not in cmd for cmd in calls[2:])


def test_hybrid_scaling_used_when_overlay_fails(monkeypatch,tmp_path,capsys):
    calls=[]
    def run(cmd, **kw):
        calls.append(cmd)
        graph=cmd[cmd.index('-filter_complex')+1]
        return SimpleNamespace(returncode=int('overlay_cuda' in graph),stderr='overlay error')
    prepare(monkeypatch,run)
    for i in range(2):
        compose.render(tmp_path/'in.mp4',tmp_path/f'out{i}.mp4',plan())
    assert len(calls)==4
    assert sum('-frames:v' in cmd for cmd in calls)==2
    assert 'CUDA scale + CPU overlay' in capsys.readouterr().out
    for cmd in calls[1:]:
        graph=cmd[cmd.index('-filter_complex')+1]
        assert 'scale_cuda' in graph and 'overlay=' in graph
        assert 'overlay_cuda' not in graph
        assert 'hwdownload,format=yuv420p,setsar=1' in graph


def test_runtime_failure_invalidates_successful_probe(monkeypatch,tmp_path):
    calls=[]
    def run(cmd, **kw):
        calls.append(cmd)
        graph=cmd[cmd.index('-filter_complex')+1]
        return SimpleNamespace(returncode=int('overlay_cuda' in graph and '-frames:v' not in cmd),stderr='runtime failure')
    prepare(monkeypatch,run)
    for i in range(2):
        compose.render(tmp_path/'in.mp4',tmp_path/f'out{i}.mp4',plan())
    assert len(calls)==5
    assert sum('overlay_cuda=' in cmd[cmd.index('-filter_complex')+1] for cmd in calls)==2
    assert all('-frames:v' in c for c in (calls[0],calls[2]))


def test_full_ffmpeg_error_is_not_truncated(capsys,monkeypatch,tmp_path):
    monkeypatch.setattr(compose.tempfile,'tempdir',str(tmp_path))
    msg='FIRST ERROR: cannot configure CUDA input\n'+'X'*3000+'\nConversion failed!'
    compose._cuda_failure('failed',['ffmpeg','-i','sample.mp4'],SimpleNamespace(stderr=msg))
    assert msg in capsys.readouterr().out
    report=next(tmp_path.glob('lokalshorts-cuda-*.log'))
    assert msg in report.read_text()
