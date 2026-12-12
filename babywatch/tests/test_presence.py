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
    assert feed(t, [0.0, 0.0, 0.9]) == [ABSENT, None, None]   # 平均 0.3，不够进入
    assert feed(t, [0.9]) == [PRESENT]                         # 最近三次平均 0.6


def test_single_bad_frame_does_not_flip():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    assert t.state == PRESENT
    assert t.update(0.05) is None      # 平均 0.55，仍在床
    assert t.state == PRESENT


def test_leaves_after_sustained_low_scores():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    changes = feed(t, [0.1, 0.1, 0.1])
    assert ABSENT in changes and t.state == ABSENT


def test_hysteresis_band_keeps_state():
    t = PresenceTracker()
    feed(t, [0.8, 0.8, 0.8])
    feed(t, [0.4, 0.4, 0.4])           # 介于 0.3 和 0.5 之间，保持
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
    assert t.update(0.0) is None       # 平均 0.67，手动设置不会被下一帧立刻推翻


def test_cannot_leave_without_disturbance():
    """2026-12-07 夜里包着包被、只露头顶，模型分数掉到 0.01 持续 90 分钟，但人一直在床上。"""
    t = PresenceTracker()
    feed(t, [1.0, 1.0, 1.0])
    for _ in range(90):
        assert t.update(0.01, can_leave=False) is None
    assert t.state == PRESENT
    assert t.update(0.01, can_leave=True) == ABSENT     # 有人伸手进来之后才允许离开


def test_first_judgement_is_not_blocked():
    t = PresenceTracker()
    assert t.update(0.0, can_leave=False) == ABSENT     # 刚启动、状态未知时照常判断


def _crib(baby: bool, arm: bool = False) -> np.ndarray:
    img = np.full((360, 640, 3), 200, np.uint8)
    if baby:
        img[100:280, 180:420] = 90         # 包被里的宝宝（约占画面 19%）
    if arm:
        img[0:300, 0:300] = 30             # 大人的手臂和身体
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
    # 大人凑过来看一眼，宝宝还在：不允许判空床
    t = _run(c, 0, quiet + arm + [_crib(True)] * 60)
    assert c.last is None and c.last_change < 0.01
    # 抱走：安静之后床里少了一块
    t = _run(c, t, arm + [_crib(False)] * 60)
    assert c.recent(t) and c.last_change >= c.changed
    assert not c.recent(t + c.open_s + 1)
    c.saw_baby(t + 20, 1.0, 0.5, 0.2)                  # 大人还在床边、模型认出的是大人 → 照样放行
    assert c.recent(t + 21)
    c.saw_baby(t + 30, 0.9, 0.5, 0.0)                  # 画面安静时又认出宝宝（其实是放下）→ 不再放行
    assert not c.recent(t + 31)


def test_crib_change_across_outage():
    c = CribChange()
    t = _run(c, 0, [_crib(True)] * 10)
    c.outage(t)                                          # 断流期间被抱走
    t = _run(c, t + 120, [_crib(False)] * 60)
    assert c.recent(t)


def test_leave_allowed_when_baby_was_seen_just_before():
    """伸手前模型刚认出宝宝：即使前后画面比较不出来（大人已经挡住），也允许判空床。"""
    c = CribChange()
    t = _run(c, 0, [_crib(True)] * 10)
    c.saw_baby(t, 1.0, 0.5, 0.0)
    t = _run(c, t + 60, [_crib(True)] + [_crib(True, arm=True)] * 4 + [_crib(True)] * 60)   # 前后看起来一样
    assert c.last is None and c.allows_leave(t)
    # 很久没认出宝宝时，同样的动静不放行（大人看一眼）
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
    assert 0.0 <= s < 0.3              # 纯色画面不应判为有人


def test_leave_check_is_lazy_and_can_block():
    """can_leave 传函数：只有平均分真的掉下去要判空床时才调用（大模型确认约 1 秒）。"""
    t = PresenceTracker()
    feed(t, [1.0, 1.0, 1.0])
    calls = []

    def big_model_sees_baby():
        calls.append(1)
        return False                       # 大模型认出宝宝 → 不许判空床

    assert t.update(0.8, can_leave=big_model_sees_baby) is None and calls == []   # 平均还高，不调用
    for _ in range(3):
        assert t.update(0.01, can_leave=big_model_sees_baby) is None
    assert t.state == PRESENT and len(calls) >= 1
    assert t.update(0.01, can_leave=lambda: True) == ABSENT


def test_discard_drops_pending_comparison():
    """确认放回后丢掉"空床 vs 放了宝宝"的那次比较，不能被当成又抱走了。"""
    c = CribChange()
    t = _run(c, 0, [_crib(False)] * 10)              # 空床
    c.outage(t)                                        # 摄像头从尿布台转回来
    t = _run(c, t + 1, [_crib(True, arm=True)] * 4)   # 大人放宝宝
    c.discard()                                        # 认出宝宝、确认放回
    t = _run(c, t, [_crib(True)] * 60)
    assert c.last is None
