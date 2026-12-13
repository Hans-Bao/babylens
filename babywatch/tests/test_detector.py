import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from detector import ASLEEP, AWAKE, AWAY, MotionScorer, SleepTracker, parse_roi  # noqa: E402


def blank(h=360, w=640, value=40):
    return np.full((h, w, 3), value, np.uint8)


def with_blob(x, y, size=80):
    frame = blank()
    frame[y:y + size, x:x + size] = 220
    return frame


def run(tracker, start, seconds, score, crying=False, step=0.5):
    """Feed samples every `step` seconds; return (end time, all events)."""
    events, t = [], start
    for _ in range(int(seconds / step)):
        events += tracker.update(t, score, crying)
        t += step
    return t, events


# ---------- MotionScorer ----------

def test_static_scene_scores_zero():
    scorer = MotionScorer()
    assert scorer.score(blank()) == 0.0
    assert scorer.score(blank()) == 0.0


def test_moving_blob_scores_positive():
    scorer = MotionScorer()
    scorer.score(with_blob(100, 100))
    assert scorer.score(with_blob(200, 150)) > 0.01


def test_motion_outside_roi_is_ignored():
    scorer = MotionScorer(roi=(0.5, 0.0, 0.5, 1.0))  # right half only
    scorer.score(with_blob(20, 100))
    assert scorer.score(with_blob(120, 150)) == 0.0


def test_sensor_noise_is_filtered():
    rng = np.random.default_rng(0)
    scorer = MotionScorer()
    noisy = lambda: np.clip(blank().astype(int) + rng.integers(-12, 13, (360, 640, 3)), 0, 255).astype(np.uint8)
    scorer.score(noisy())
    assert scorer.score(noisy()) < 0.01


def test_global_light_change_exceeds_max_score():
    scorer = MotionScorer()
    scorer.score(blank(value=40))
    assert scorer.score(blank(value=200)) > SleepTracker().max_score


def test_parse_roi():
    assert parse_roi("0.1,0.2,0.5,0.6") == (0.1, 0.2, 0.5, 0.6)
    with pytest.raises(ValueError):
        parse_roi("0.5,0.5,0.6,0.6")


# ---------- SleepTracker ----------

def test_falls_asleep_after_quiet_period_and_logs_on_wake():
    tr = SleepTracker()
    t, ev = run(tr, 0, 120, score=0.05)          # active for 2 minutes
    assert tr.state == AWAKE and ev == []
    quiet_from = t
    t, ev = run(tr, t, 3600, score=0.0)          # quiet for 1 hour
    assert ("state", ASLEEP) in ev and tr.state == ASLEEP
    t, ev = run(tr, t, 60, score=0.05)           # wakes up
    assert tr.state == AWAKE
    sleep = [e for e in ev if e[0] == "sleep"]
    assert len(sleep) == 1
    _, start, end = sleep[0]
    # Sleep start should be backdated to around when it went quiet (activity window decays within window_s)
    assert quiet_from - 1 <= start <= quiet_from + tr.window_s
    assert end - start >= 3000


def test_brief_twitch_does_not_wake():
    tr = SleepTracker()
    t, _ = run(tr, 0, 1200, score=0.0)
    assert tr.state == ASLEEP
    t, ev = run(tr, t, 3, score=0.05)            # 3 s twitch < 20% of the 60 s window
    t, ev2 = run(tr, t, 120, score=0.0)
    assert tr.state == ASLEEP and ev + ev2 == []


def test_crying_wakes_immediately():
    tr = SleepTracker()
    t, _ = run(tr, 0, 1200, score=0.0)
    assert tr.state == ASLEEP
    ev = tr.update(t, 0.0, crying=True)
    assert ("state", AWAKE) in ev


def test_short_nap_is_not_logged():
    tr = SleepTracker()
    t, _ = run(tr, 0, 700, score=0.0)            # wakes just after settle_s
    assert tr.state == ASLEEP
    t, ev = run(tr, t, 60, score=0.05)
    assert tr.state == AWAKE
    assert not [e for e in ev if e[0] == "sleep"]


def test_light_switch_does_not_wake():
    tr = SleepTracker()
    t, _ = run(tr, 0, 1200, score=0.0)
    t, ev = run(tr, t, 30, score=0.95)           # whole frame changes
    assert tr.state == ASLEEP and ev == []


def test_picked_up_while_asleep_ends_sleep_and_goes_away():
    tr = SleepTracker()
    t, _ = run(tr, 0, 3600, score=0.0)
    ev = tr.set_in_crib(t, False)
    assert ev[0][0] == "sleep" and ev[-1] == ("state", AWAY)
    # An empty cot is quiet, but must not be judged as asleep
    t, ev = run(tr, t, 3600, score=0.0)
    assert tr.state == AWAY and ev == []
    assert tr.set_in_crib(t, True) == [("state", AWAKE)]
    t, ev = run(tr, t, 601, score=0.0)
    assert tr.state == ASLEEP


def test_set_in_crib_is_idempotent():
    tr = SleepTracker()
    assert tr.set_in_crib(0, True) == []


# ---------- Stream reading: run frames() over a synthetic video file ----------

def test_frames_reads_video_and_reports_disconnect(tmp_path, monkeypatch):
    import app

    path = str(tmp_path / "clip.avi")
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 10, (640, 360))
    for i in range(30):
        writer.write(with_blob(50 + i * 10, 100))
    writer.release()

    monkeypatch.setattr(app.time, "sleep", lambda s: None)
    scorer, scores = MotionScorer(), []
    for frame in app.frames(path, interval=0):
        if frame is None:      # end of file = stream dropped
            break
        scores.append(scorer.score(frame))
    assert len(scores) == 30
    assert max(scores) > 0.01


def test_wake_hint_moves_sleep_end_back():
    """Woke while the camera was turned to the changing table: sleep ends when the adult reached in,
    not after the camera turns back."""
    from detector import ASLEEP, SleepTracker
    t = SleepTracker()
    t.update(0, 0.0)
    for s in range(0, 3000, 10):
        t.update(s, 0.0)
    assert t.state == ASLEEP
    t.wake_hint = 2500
    events = []
    for s in range(3000, 3060, 10):        # awake and moving
        events += t.update(s, 0.3)
    sleep = [e for e in events if e[0] == "sleep"][0]
    assert sleep[2] == 2500 and t.wake_hint is None
