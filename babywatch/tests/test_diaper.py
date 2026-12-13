import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from diaper import AT_CRIB, AT_TABLE, TableVisit  # noqa: E402


def run(v, t0, t1, motion, step=0.5):
    events, t = [], t0
    while t < t1:
        e = v.update(t, motion(t) if callable(motion) else motion)
        if e:
            events.append((e, t))
        t += step
    return events


def test_empty_table_returns_after_min_time():
    v = TableVisit()
    assert v.start(0) and v.away
    ev = run(v, 0, 400, 0.0)
    names = [e for e, _ in ev]
    assert names == ["arrived", "return", "back"]
    arrived, ret = ev[0][1], ev[1][1]
    assert ret - arrived == v.min_s
    assert v.state == AT_CRIB and not v.away


def test_stays_while_someone_is_changing():
    v = TableVisit()
    v.start(0)
    # Someone keeps moving from 10 to 400 s after arrival, then quiet
    ev = run(v, 0, 1000, lambda t: 0.1 if t < 400 else 0.0)
    ret = dict(ev)["return"]
    assert abs(ret - (400 + v.quiet_s)) <= 1          # quiet_s seconds after the last motion
    assert v.busy_samples > 0 and v.max_motion == 0.1


def test_never_stays_longer_than_max():
    v = TableVisit()
    v.start(0)
    ev = run(v, 0, 2000, 0.1)
    assert dict(ev)["return"] - dict(ev)["arrived"] == v.max_s


def test_motion_while_turning_is_ignored():
    v = TableVisit()
    v.start(0)
    run(v, 0, v.move_s - 1, 0.9)      # big motion while turning doesn't count as someone at the table
    assert v.state != AT_TABLE and v.busy_samples == 0


def test_manual_stop_and_no_double_start():
    v = TableVisit()
    assert v.start(0) and not v.start(5)
    run(v, 0, 30, 0.0)
    assert v.stop(30) and not v.stop(31)
    assert [e for e, _ in run(v, 30, 60, 0.0)] == ["back"]


from diaper import ChangeDetector  # noqa: E402


def feed(det, scores, t0=0.0, step=5.0):
    for i, s in enumerate(scores):
        det.add(t0 + i * step, s)
    return det.result()


def test_change_found_when_baby_on_pad_for_a_minute():
    # The 12-09 16:36 visit: >= 0.56 for 2.6 minutes after arrival, then the pad was empty
    res = feed(ChangeDetector(), [0.63, 0.81, 0.63, 0.83, 0.84] * 3 + [0.56, 0.24, 0.28, 0.11, 0.06])
    assert res == (0.0, 75.0)


def test_one_missed_check_does_not_break_the_run():
    assert feed(ChangeDetector(), [0.8] * 7 + [0.3] + [0.8] * 7) == (0.0, 70.0)


def test_people_walking_past_are_not_a_change():
    # 12-09 12:47 pad empty, adults walking past / holding up a phone: sporadic high scores
    scores = [0.03, 0.53, 0.38, 0.75, 0.03, 0.30, 0.63, 0.21, 0.19, 0.12, 0.40, 0.09] * 3
    assert feed(ChangeDetector(), scores) is None


def test_reset_forgets_previous_visit():
    det = ChangeDetector()
    feed(det, [0.9] * 20)
    det.reset()
    assert det.result() is None


from diaper import ARMS, CRIB, TABLE, Whereabouts  # noqa: E402


def test_feed_window_starts_after_diaper_change():
    w = Whereabouts()
    w.put_down(0)                        # in the cot at startup
    assert w.where == CRIB
    w.picked_up(1000)
    assert w.where == ARMS
    w.on_table(1020)
    assert w.where == TABLE
    w.off_table(1200)                    # nappy change done -> feed and burping
    assert w.where == ARMS and w.since == 1200
    assert w.put_down(2700) == [(1200, 2700)]       # carrying to the table took only 20 s; not a stretch
    assert w.where == CRIB


def test_feed_window_without_diaper_change_starts_at_pickup():
    w = Whereabouts()
    w.put_down(0)
    w.picked_up(1000)
    assert w.put_down(2800) == [(1000, 2800)]


def test_implausible_windows_are_dropped():
    w = Whereabouts()
    w.put_down(0)
    w.picked_up(1000)
    assert w.put_down(1060) is None      # picked up and put down after a minute: not a feed
    w.picked_up(2000)
    assert w.put_down(2000 + 3 * 3600) is None   # gone 3 hours: probably went out


def test_unknown_start_after_restart_gives_no_window():
    w = Whereabouts()
    w.unknown_absent(0)
    assert w.where == ARMS and w.since is None
    assert w.put_down(1800) is None


def test_short_pickup_is_not_a_feed():
    w = Whereabouts()
    w.put_down(0)
    w.picked_up(1000)
    assert w.put_down(1000 + 4 * 60) is None      # 12-09 20:15: 4 minutes, not a feed


def test_still_in_crib_cancels_episode():
    w = Whereabouts()
    w.put_down(0)
    w.picked_up(1000)
    assert w.still_in_crib(1200) and w.where == CRIB
    assert w.put_down(2500) is None                 # putting down later doesn't produce a feed


def test_manual_turn_to_table_stays():
    v = TableVisit()
    assert v.arrive(100) and v.state == AT_TABLE and v.mode == "stay"
    assert not v.arrive(110)                       # already watching
    assert run(v, 100, 1250, 0.0) == []            # stays: doesn't return even with an empty pad (within 20 minutes)


from diaper import STAY  # noqa: E402


def test_stay_returns_when_someone_puts_baby_in_crib():
    v = TableVisit()
    v.start(0, STAY, out_since=1)
    run(v, 0, 600, 0.0)
    # Large change over the cot area (adult leaning in to put baby down)
    events = []
    t = 600.0
    for edge in [0.0, 0.06, 0.08, 0.0]:                # 12-10 08:16 only a hand showed; 0.06 must count
        e = v.update(t, 0.0, edge)
        if e:
            events.append((e, t))
        t += 0.5
    assert events == [("return", 601.0)] and v.reason == "crib" and v.edge_at == 600.5


def test_edge_motion_ignored_while_changing_on_pad():
    v = TableVisit()
    v.start(0, STAY, out_since=1)
    run(v, 0, 20, 0.0)
    v.changing = True
    for i in range(20):                             # changing on the pad, adult's hand sweeps to the left
        assert v.update(20 + i * 0.5, 0.2, 0.5) is None
    v.changing = False                              # not changing: adult putting baby down, body crosses pad
    assert v.update(40, 0.2, 0.5) is None and v.update(40.5, 0.2, 0.5) == "return"


def test_stay_times_out_after_90_minutes_out_of_crib():
    v = TableVisit(peek_s=1e9)                      # timeout only; disable periodic peeks
    v.start(1000, STAY, out_since=100)              # left the cot at 100, camera turned at 1000 s
    ev = run(v, 1000, 6000, 0.0, step=5)
    assert 5500 <= dict(ev)["return"] < 5510 and v.reason == "timeout"


def test_change_detector_reports_each_change():
    det = ChangeDetector()
    for i, s in enumerate([0.9] * 15 + [0.1] * 4 + [0.9] * 15 + [0.1] * 4):
        det.add(i * 5.0, s)
        if i == 17:
            assert det.pop_finished() == (0.0, 70.0)  # first change done
    assert det.pop_finished() == (95.0, 165.0)        # second one
    assert det.pop_finished() is None


def test_change_detector_flush_ongoing_change():
    det = ChangeDetector()
    for i in range(15):
        det.add(i * 5.0, 0.9)
    assert det.pop_finished() is None and det.flush() == (0.0, 70.0)
    assert det.flush() is None


def test_feed_before_change_keeps_both_stretches():
    """12-09 20:47: picked up -> feed first -> 21:09 nappy change -> burping and settling -> 21:36 back in cot."""
    from app import pick_segment
    w = Whereabouts()
    w.put_down(0)
    w.picked_up(1000)
    w.on_table(2300)
    w.off_table(2500)
    segs = w.put_down(3000)
    assert segs == [(1000, 2300), (2500, 3000)]
    assert pick_segment(segs, 1100) == (1000, 2300)   # bottle feed logged at 20:49 -> stretch before the nappy change
    assert pick_segment(segs, 2700) == (2500, 3000)   # change first, then feed
    assert pick_segment(segs, None) == (1000, 2300)   # no bottle feed logged: take the longest stretch


def test_restore_out_of_crib_keeps_pickup_time():
    w = Whereabouts()
    w.restore(ARMS, 1000)
    assert w.where == ARMS and w.since == 1000
    assert w.put_down(2500) == [(1000, 2500)]


def test_stay_peeks_at_crib_every_20_minutes():
    v = TableVisit()
    v.start(0, STAY, out_since=1)
    ev = run(v, 0, 1300, 0.0, step=5)
    assert ("return" in dict(ev)) and v.reason == "peek" and 1200 <= dict(ev)["return"] < 1220


def test_no_peek_during_a_change():
    v = TableVisit()
    v.start(0, STAY, out_since=1)
    run(v, 0, 20, 0.0)
    v.changing = True
    assert run(v, 20, 1300, 0.0, step=5) == []



def test_bath_claims_nearby_out_of_cot_segment():
    """A logged bath keeps the out-of-cot segment around it from being written as a feed (app.drop_bath_segments)."""
    import pytest
    app = pytest.importorskip("app")
    segs = [(0, 600), (4000, 6000)]
    assert app.drop_bath_segments(segs, []) == segs
    assert app.drop_bath_segments(segs, [300]) == [(4000, 6000)]           # bath inside the first segment
    assert app.drop_bath_segments(segs, [600 + 14 * 60]) == [(4000, 6000)]  # just after it, within the margin
    assert app.drop_bath_segments(segs, [2500]) == segs                     # in the gap, > 15 min from both
    assert app.drop_bath_segments(segs, [5000]) == [(0, 600)]
