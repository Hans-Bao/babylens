import os
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from presence import ABSENT, PRESENT, CribChange, PresenceTracker  # noqa: E402


def feed(tracker, scores):
    return [tracker.update(s) for s in scores]


def test_needs_average_over_window_to_enter():
    t = PresenceTracker()
    assert feed(t, [0.0, 0.0, 0.9]) == [ABSENT, None, None]   # average 0.3, not enough to enter
    assert feed(t, [0.9]) == [PRESENT]                         # average of last three is 0.6


def test_single_bad_frame_does_not_flip():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    assert t.state == PRESENT
    assert t.update(0.05) is None      # average 0.55, still in cot
    assert t.state == PRESENT


def test_leaves_after_sustained_low_scores():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    changes = feed(t, [0.1, 0.1, 0.1])
    assert ABSENT in changes and t.state == ABSENT


def test_hysteresis_band_keeps_state():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    feed(t, [0.4, 0.4, 0.4])           # between 0.3 and 0.5: hold state
    assert t.state == PRESENT
    t2 = PresenceTracker()
    feed(t2, [0.0, 0.0, 0.0])
    feed(t2, [0.4, 0.4, 0.4])
    assert t2.state == ABSENT


def test_force_overrides_history():
    t = PresenceTracker()
    feed(t, [0.0, 0.0, 0.0])
    t.force(PRESENT)
    assert t.state == PRESENT
    assert t.update(0.0) is None       # average 0.67; manual setting isn't overturned by the next frame


def test_cannot_leave_without_disturbance():
    """2026-12-07 night: swaddled with only the top of the head showing, the model score dropped to 0.01
    for 90 minutes, but baby was in the cot the whole time."""
    t = PresenceTracker()
    feed(t, [1.0, 1.0, 1.0])
    for _ in range(90):
        assert t.update(0.01, can_leave=False) is None
    assert t.state == PRESENT
    assert t.update(0.01, can_leave=True) == ABSENT     # leaving allowed only after someone reaches in


def test_first_judgement_is_not_blocked():
    t = PresenceTracker()
    assert t.update(0.0, can_leave=False) == ABSENT     # just started, state unknown: judge as usual


def _crib(baby: bool, arm: bool = False) -> np.ndarray:
    img = np.full((360, 640, 3), 200, np.uint8)
    if baby:
        img[100:280, 180:420] = 90         # swaddled baby (about 19% of the frame)
    if arm:
        img[0:300, 0:300] = 30             # adult's arm and body
    return img


def _run(change: CribChange, t0: float, frames: list) -> float:
    from detector import MotionScorer
    m, t = MotionScorer(), t0
    for f in frames:
        change.update(t, f, m.score(f))
        t += 0.5
    return t


def test_crib_change_pickup_vs_check_in():
    c = CribChange()
    quiet, arm = [_crib(True)] * 10, [_crib(True, arm=True)] * 4
    # Adult leans in for a look, baby still there: empty cot not allowed
    t = _run(c, 0, quiet + arm + [_crib(True)] * 60)
    assert c.last is None and c.last_change < 0.01
    # Picked up: after it goes quiet, part of the cot is missing
    t = _run(c, t, arm + [_crib(False)] * 60)
    assert c.recent(t) and c.last_change >= c.changed
    assert not c.recent(t + c.open_s + 1)
    c.saw_baby(t + 20, 1.0, 0.5, 0.2)                  # adult still at cot, model saw the adult -> still allowed
    assert c.recent(t + 21)
    c.saw_baby(t + 30, 0.9, 0.5, 0.0)                  # baby seen in a quiet frame (actually put down) -> blocked
    assert not c.recent(t + 31)


def test_crib_change_across_outage():
    c = CribChange()
    t = _run(c, 0, [_crib(True)] * 10)
    c.outage(t)                                          # picked up during the stream outage
    t = _run(c, t + 120, [_crib(False)] * 60)
    assert c.recent(t)


def test_leave_allowed_when_baby_was_seen_just_before():
    """Model saw the baby just before the reach-in: allow empty cot even if before/after frames
    can't tell (adult already blocking)."""
    c = CribChange()
    t = _run(c, 0, [_crib(True)] * 10)
    c.saw_baby(t, 1.0, 0.5, 0.0)
    t = _run(c, t + 60, [_crib(True)] + [_crib(True, arm=True)] * 4 + [_crib(True)] * 60)   # before/after look the same
    assert c.last is None and c.allows_leave(t)
    # If the baby hasn't been seen for a long time, the same motion isn't allowed (adult just looking)
    c2 = CribChange()
    t = _run(c2, 0, [_crib(True)] * 10)
    c2.saw_baby(t, 1.0, 0.5, 0.0)
    t = _run(c2, t + 3600, [_crib(True)] + [_crib(True, arm=True)] * 4 + [_crib(True)] * 60)
    assert not c2.allows_leave(t)


MODEL_DIR = os.environ.get("MODEL_DIR", "/app/models")


@pytest.mark.skipif(not Path(MODEL_DIR, "yolox_s.onnx").exists(), reason="没有模型文件")
def test_detector_runs_on_blank_frame():
    from presence import PresenceDetector
    d = PresenceDetector(MODEL_DIR)
    s = d.score(np.full((360, 640, 3), 200, np.uint8))
    assert 0.0 <= s < 0.3              # a plain frame must not count as someone present


def test_leave_check_is_lazy_and_can_block():
    """can_leave as a function: only called when the average really drops and an empty cot is about
    to be judged (big-model check takes ~1 s)."""
    t = PresenceTracker()
    feed(t, [1.0, 1.0, 1.0])
    calls = []

    def big_model_sees_baby():
        calls.append(1)
        return False                       # big model sees baby -> empty cot not allowed

    assert t.update(0.8, can_leave=big_model_sees_baby) is None and calls == []   # average still high, not called
    for _ in range(3):
        assert t.update(0.01, can_leave=big_model_sees_baby) is None
    assert t.state == PRESENT and len(calls) >= 1
    assert t.update(0.01, can_leave=lambda: True) == ABSENT


def test_discard_drops_pending_comparison():
    """After a confirmed put-down, drop the "empty cot vs baby put down" comparison so it isn't read
    as another pickup."""
    c = CribChange()
    t = _run(c, 0, [_crib(False)] * 10)              # empty cot
    c.outage(t)                                        # camera turns back from the changing table
    t = _run(c, t + 1, [_crib(True, arm=True)] * 4)   # adult puts baby down
    c.discard()                                        # baby recognised, put-down confirmed
    t = _run(c, t, [_crib(True)] * 60)
    assert c.last is None
