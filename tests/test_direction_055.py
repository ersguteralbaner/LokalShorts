from types import SimpleNamespace

import subprocess

from core.models import ClipCandidate, Segment
from gaming import layout
from gaming.run import _reaction_faces
from video import tracker
from video.direction import Take, compose, join_frame, speech_edges
from video_editor.timeline import EditList


def _face(frame, x):
    return frame, (x - 55, 250, x + 55, 360)


def test_speaker_cut_snaps_to_word_but_original_camera_cut_stays_exact():
    takes = [
        Take(0, 50, [_face(i, 480) for i in range(0, 50, 3)]),
        Take(50, 110, [_face(i, 1440) for i in range(50, 110, 3)], hard_cut=False),
        Take(110, 140, [], insert=True),
    ]
    result = compose(takes, 1920, 1080, 25, [2.12, 4.28], [(0, .5)])
    assert result["path"] == [(0, .25), (52/25, .25), (53/25, .75), (109/25, .75),
                              (110/25, .5), (139/25, .5)]
    assert result["zoom"][-2:] == [(110/25, 1.), (139/25, 1.)]


def test_podcast_holds_small_movements_and_follows_large_ones():
    still = Take(0, 50, [_face(i, 900 + (i % 3 - 1) * 28) for i in range(0, 50, 4)])
    moving = Take(50, 110, [_face(i, 480 + (i - 50) * 17) for i in range(50, 110, 4)])
    result = compose([still, moving], 1920, 1080, 25, [], [(0, .5)], podcast=True)
    assert result["path"][0][1] == result["path"][1][1]
    assert result["path"][-1][1] > .67
    for t, x in result["path"][2:-1]:
        assert abs(x * 1920 - (480 + (t * 25 - 50) * 17)) < 240


def test_new_identity_at_same_position_holds_without_crossing_a_camera_cut():
    takes = [Take(i, i + 30, [_face(j, 900 + i) for j in range(i, i + 30, 4)], hard_cut=i != 30)
             for i in (0, 30, 60)]
    result = compose(takes, 1920, 1080, 30, [], [(0, .5)])
    assert [round(t*30) for t, _ in result["path"]] == [0, 59, 60, 89]
    assert takes[0].stop == 30


def test_manual_join_and_speed_change_use_output_clock():
    edit = EditList(duration=12, keep=[(1, 4), (7, 11)], speed=2)
    speech = [Segment(40, 52, "test", [{"start": t} for t in (40, 41, 46, 48)])]
    words, joins = speech_edges(speech, ClipCandidate(40, 52, 80), edit)
    assert words == [0, 2]
    assert join_frame(joins, 44, 48, 30) == 45
    assert join_frame(joins, 45, 50, 30) is None


def test_new_angle_drops_previous_voice_and_ignores_short_interjection(monkeypatch):
    samples = [SimpleNamespace(faces={0: (), 1: ()}, visible=[0, 1], t=i/8, frame_idx=i*3)
               for i in range(40)]
    def scores(path, angle, fps, **scoring):
        assert scoring["window"] > 25
        if angle[0].t >= 3:
            return [{} for s in angle]
        return [{0: 3, 1: 0} if s.t < 1 or s.t > 1.25 else {0: 0, 1: 3} for s in angle]
    monkeypatch.setattr(tracker, "_asd_speakers", scores)
    plan = tracker._angle_speakers(None, samples, 24, {24: 72}, None, 0, 8)
    assert plan == [0] * 24 + [None] * 16


def test_reaction_preserves_main_face_without_repeating_webcam():
    cam = (0, 0, .22, .3)
    subject = (110, 600, 220, 710)
    tracks = {0: SimpleNamespace(seen=[(i, (55, 50, 185, 180)) for i in range(10)]),
              1: SimpleNamespace(seen=[(i, subject) for i in range(10)])}
    faces = _reaction_faces(tracks, 10, cam, 1920, 1080)
    assert faces == [subject] * 10
    settings = {"cam": cam, "preset": "half", "game_fit": "fit", "_subjects": faces}
    x, y, w, h = layout.plan(1920, 1080, settings).element("game").src
    assert x <= 110 and y <= 600 and x+w >= 220 and y+h >= 710 and y >= 324
    settings["game_box"] = [.4, .3, .5, .5]
    assert layout.plan(1920, 1080, settings).element("game").src == (768, 324, 960, 540)


def test_auto_zoom_keeps_game_center_and_face():
    x, y, w, h = layout._zoom(1920, 1080, .9, "center", [], [], [(1460, 360, 1570, 485)])
    assert x < 960 < x + w and x + w > 1570
    assert y <= 360 and y + h >= 485


def test_embedded_player_requires_quiet_surround_and_faces_inside():
    import numpy as np
    from gaming.detect import embedded_video
    frames = np.zeros((6, 200, 400), dtype=np.uint8)
    frames[::2, 60:140, 160:300] = 170
    frames[::2, :55, 300:] = 220
    cam = (.75, 0, .25, .275)
    subjects = [(180, 85, 220, 122)] * 10
    assert embedded_video(frames, subjects, cam, 400, 200) == [.4, .3, .35, .4]
    assert embedded_video(frames, [(10, 50, 40, 100)], cam, 400, 200) is None
    frames[::2, :, :120] = 100
    assert embedded_video(frames, subjects, cam, 400, 200) is None


def test_silent_corner_host_and_central_player_keep_their_roles(monkeypatch):
    import numpy as np
    from gaming import detect, run
    frames = np.zeros((6, 200, 400), dtype=np.uint8)
    frames[::2, 60:140, 160:300] = 170
    frames[::2, 10:50, 324:390] = 220
    monkeypatch.setattr(detect, "stills", lambda _: frames)
    def subject(box):
        return SimpleNamespace(seen=[(i, box) for i in range(10)], person=[box] * 10,
                               head_cx=[(box[0] + box[2])/800] * 10)
    tracks = {0: subject((180, 85, 220, 122)), 1: subject((324, 10, 390, 50))}
    cam, player = run._desktop_pair(None, tracks, [0, 1], 10, 400, 200)
    assert cam[0] > .8 and player == [.4, .3, .35, .4]
    assert run._desktop_pair(None, tracks, [0], 10, 400, 200) == (None, None)


def test_pause_after_comma_cannot_split_thought():
    from analysis.clip_boundaries import _options
    parts = [Segment(0, 3, "If it rains,"), Segment(6, 9, "we go home."),
             Segment(10, 14, "That is it.")]
    for midpoint in (2, 8):
        opts, _ = _options(ClipCandidate(0, 2 * midpoint, 80), parts, [0, 6, 10], 16, 45, 1, 30)
        assert 6 not in opts["starts"].values() and 3 not in opts["ends"].values()


def test_slow_cuda_cut_retries_with_software_decode(monkeypatch, tmp_path):
    from video import cutter
    source = tmp_path / "input.mp4"
    source.touch()
    monkeypatch.setattr(cutter, "source_probe", lambda p: {"source_codec_name":"h264", "source_pix_fmt":"yuv420p"})
    monkeypatch.setattr(cutter, "video_encoder_args", lambda: ["-c:v", "h264_nvenc"])
    calls = []
    def run(cmd, **kwargs):
        calls.append(list(cmd))
        if len(calls) == 1:
            assert kwargs["timeout"] == 92
            raise subprocess.TimeoutExpired(cmd, 92)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(cutter.subprocess, "run", run)
    cutter.cut_clip(source, ClipCandidate(10, 56, 80), tmp_path / "out.mp4")
    assert len(calls) == 2 and "-hwaccel" not in calls[1] and "h264_nvenc" in calls[1]
    assert all(c[c.index("-ss")+1] == "10.00" for c in calls)
