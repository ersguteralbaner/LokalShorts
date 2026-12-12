import json

from analysis.clip_boundaries import refine_clips
from core.models import ClipCandidate, Segment
from llm.providers.base import LLMError


def _review(model, text="Resolution."):
    segments, candidates = [], []
    for offset in (0, 100, 200):
        segments += [Segment(offset, offset + 13, text),
                     Segment(offset + 13.5, offset + 16, "Immediate reaction!"),
                     Segment(offset + 39, offset + 40, "Additional context.")]
        candidates.append(ClipCandidate(offset, offset + 13, 80))
    return refine_clips(candidates, [], segments, 300, {"min_duration":10,"max_duration":30}, model)


class Model:
    num_ctx = 8192
    fail_joint_requests = False

    def __init__(self):
        self.batches = []

    def generate(self, prompt, *, json_mode):
        group = json.loads(prompt.split("\n", 1)[1])
        self.batches.append([p["id"] for p in group])
        if self.fail_joint_requests and len(group) > 1:
            raise LLMError("rejected", "The prompt is longer than the context length currently available")
        for p in group:
            assert any(row[2] == "Additional context." for row in p["transcript"])
        return json.dumps({"clips": [
            {"id":p["id"], "start":"S0", "end":"E1", "final_spoken_line":"Immediate reaction!"}
            for p in group
        ]})


def test_large_candidates_are_split_before_contacting_the_model():
    model = Model()
    model.num_ctx = 2048
    kept, dropped = _review(model, ("Dense transcript with details " * 31) + "ends.")
    assert model.batches == [[0], [1], [2]]
    assert [c.end for c in kept] == [16, 116, 216]
    assert not dropped


def test_reported_server_context_limit_retries_each_smaller_group():
    model = Model()
    model.fail_joint_requests = True
    kept, dropped = _review(model)
    assert model.batches == [[0, 1, 2], [0], [1, 2], [1], [2]]
    assert [c.end for c in kept] == [16, 116, 216]
    assert not dropped


def test_partial_reply_retries_only_the_missing_candidate():
    class PartialModel(Model):
        def generate(self, prompt, *, json_mode):
            answer = json.loads(super().generate(prompt, json_mode=json_mode))
            if len(answer["clips"]) > 1:
                del answer["clips"][1]
            return json.dumps(answer)

    model = PartialModel()
    kept, dropped = _review(model)
    assert model.batches == [[0, 1, 2], [1]]
    assert [c.end for c in kept] == [16, 116, 216]
    assert not dropped
