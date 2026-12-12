import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from analysis.clip_boundaries import refine_clips
from core.models import ClipCandidate, Segment


class SelectedModel:
    def __init__(self, choose):
        self.choose = choose

    def generate(self, prompt, *, json_mode):
        assert json_mode
        options = json.loads(prompt.split("\n", 1)[1])[0]
        assert "immediate reaction" in prompt
        return json.dumps({"clips": [self.choose(options)]})


def _choose_end(seconds):
    def choose(option):
        return {"id": option["id"], "start": next(key for key, t in option["starts"].items() if t == 0),
                "end": next(key for key, t in option["ends"].items() if t == seconds)}
    return choose


def test_model_sees_following_45_seconds_and_keeps_reaction():
    def choose(option):
        assert any(p[2] == "Later context." for p in option["transcript"])
        assert all(p[2] != "Outside context." for p in option["transcript"])
        return _choose_end(25)(option)

    speech = [Segment(0, 9, "What happened?"),
              Segment(9.2, 15, "I did"), Segment(15.1, 21, "win the round!"),
              Segment(21.3, 25, "No way!"), Segment(57, 58, "Later context."),
              Segment(60.5, 65, "Outside context.")]
    kept, dropped = refine_clips([ClipCandidate(0, 15, 80)], [], speech, 70,
                                 {"min_duration":10, "max_duration":30}, SelectedModel(choose))
    assert not dropped
    assert [(c.start, c.end) for c in kept] == [(0, 25)]
    assert kept[0].subscores["natural_boundary"] is True


def test_mid_sentence_at_the_maximum_is_rejected_if_no_complete_cut_is_chosen():
    speech = [Segment(0, 11, "And just when I thought"),
              Segment(11, 24, "it was over they scored.")]
    kept, dropped = refine_clips([ClipCandidate(0, 20, 80)], [], speech, 25,
                                 {"min_duration":10, "max_duration":20}, SelectedModel(lambda _: None))
    assert not kept
    assert dropped[0].reason == "natural_boundary_unavailable"


def test_too_short_is_not_padded_if_semantic_review_rejects():
    speech = [Segment(0, 8, "Short payoff."), Segment(10, 21, "Unrelated filler.")]
    kept, dropped = refine_clips([ClipCandidate(0, 8, 80)], [], speech, 30,
                                 {"min_duration":10, "max_duration":30},
                                 SelectedModel(lambda o: {"id":o["id"], "skip":True}))
    assert not kept
    assert dropped[0].reason == "natural_boundary_unavailable"


def test_timed_words_allow_a_complete_boundary_inside_one_segment():
    speech = [Segment(0, 21, "Solved it. A different story.", [
        {"word":"Solved", "start":0, "end":1}, {"word":"it.", "start":1, "end":12},
        {"word":"A", "start":13, "end":13.1}, {"word":" different story.", "start":13.1, "end":21}
    ])]
    kept, dropped = refine_clips([ClipCandidate(0, 11, 80)], [], speech, 30,
                                 {"min_duration":10, "max_duration":20}, SelectedModel(_choose_end(12)))
    assert not dropped
    assert kept[0].end == 12


def test_quoted_reaction_grounds_the_end_when_the_model_miscounts_keys():
    def choose(option):
        assert option["ends"]["E2"] == 30
        return {"id": option["id"], "start":"S0", "end":"E2",
                "final_spoken_line":"No way!"}

    speech = [Segment(0, 15, "I did win!"), Segment(15.1, 21, "No way!"),
              Segment(25, 30, "The train leaves soon.")]
    kept, dropped = refine_clips([ClipCandidate(0, 15, 80)], [], speech, 35,
                                 {"min_duration":10, "max_duration":30}, SelectedModel(choose))
    assert not dropped
    assert kept[0].end == 21


def test_reviewed_end_reaches_the_renderer_without_the_legacy_pad():
    from core import pipeline

    with TemporaryDirectory() as directory:
        folder = Path(directory)
        config = {"clips": {"vertical": False, "captions": False}, "paths": {"data_dir": folder}}
        opts = {"c2a": {"enabled": False}, "watermark": {}}
        source = folder / "source.mp4"
        with patch.object(pipeline, "cut_clip") as cut:
            candidate = ClipCandidate(0, 61, 80, subscores={"natural_boundary": True})
            pipeline._render_files(source, candidate, [], folder, config, opts)
            assert cut.call_args.args[1].end == 61
            pipeline._render_files(source, ClipCandidate(0, 61, 80), [], folder, config, opts)
            assert cut.call_args.args[1].end == 61 + pipeline.END_PAD
