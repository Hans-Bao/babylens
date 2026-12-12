"""画面活动打分 + 睡眠状态机。不依赖网络，方便单独测试。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

AWAY = "away"      # 宝宝不在床上，不做判断
AWAKE = "awake"
ASLEEP = "asleep"


def parse_roi(text: str) -> tuple[float, float, float, float]:
    """解析 "x,y,w,h"（0~1 的画面比例）。"""
    x, y, w, h = (float(v) for v in text.split(","))
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x and 0 < h <= 1 - y):
        raise ValueError(f"CRIB_ROI 超出画面范围: {text}")
    return x, y, w, h


class MotionScorer:
    """比较相邻两次采样的画面，返回婴儿床区域内发生变化的像素占比（0~1）。"""

    def __init__(self, roi=(0.0, 0.0, 1.0, 1.0), width: int = 320, pixel_delta: int = 25):
        self.roi = roi
        self.width = width
        self.pixel_delta = pixel_delta
        self._prev: np.ndarray | None = None

    def score(self, frame: np.ndarray) -> float:
        h, w = frame.shape[:2]
        rx, ry, rw, rh = self.roi
        crop = frame[int(ry * h):int((ry + rh) * h), int(rx * w):int((rx + rw) * w)]
        scale = self.width / crop.shape[1]
        small = cv2.resize(crop, (self.width, max(1, int(crop.shape[0] * scale))))
        if small.ndim == 3:
            small = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        # 模糊掉夜视画面的噪点，否则红外模式下会一直有"活动"
        small = cv2.GaussianBlur(small, (7, 7), 0)

        prev, self._prev = self._prev, small
        if prev is None or prev.shape != small.shape:
            return 0.0
        changed = cv2.absdiff(prev, small) > self.pixel_delta
        return float(changed.mean())

    def reset(self) -> None:
        self._prev = None


@dataclass
class SleepTracker:
    """根据活动分数和哭声推断 睡着 / 醒着。

    - 最近 window_s 秒内，有活动的采样占比 >= awake_ratio，或者正在哭 → 判为"有动静"
    - 连续 settle_s 秒没有动静 → 睡着，入睡时间记为最后一次有动静的时刻
    - 睡着后再次有动静 → 醒来；这段睡眠 >= min_sleep_s 才算一次有效睡眠
    """

    min_score: float = 0.01    # 低于它视为噪点
    max_score: float = 0.60    # 高于它视为整体光线变化（开关灯、日夜切换），忽略
    window_s: float = 60.0
    awake_ratio: float = 0.2
    settle_s: float = 600.0
    min_sleep_s: float = 1200.0

    state: str = AWAKE
    activity: float = 0.0      # 当前窗口内有活动的采样占比
    _samples: deque = field(default_factory=deque)
    _last_busy: float | None = None
    _sleep_start: float | None = None
    # 摄像头转去尿布台期间看不到婴儿床；若之后判定醒了/抱走了，睡眠结束时间用转走前大人伸手的时刻
    wake_hint: float | None = None

    def update(self, now: float, score: float, crying: bool = False) -> list[tuple]:
        """喂入一次采样，返回事件列表：("state", 新状态) 或 ("sleep", 开始, 结束)。"""
        if self.state == AWAY:
            return []
        if self._last_busy is None:
            self._last_busy = now

        moving = self.min_score <= score <= self.max_score
        self._samples.append((now, moving))
        while self._samples[0][0] < now - self.window_s:
            self._samples.popleft()
        self.activity = sum(m for _, m in self._samples) / len(self._samples)

        busy = crying or self.activity >= self.awake_ratio
        if busy:
            self._last_busy = now

        if self.state == AWAKE and now - self._last_busy >= self.settle_s:
            self.state = ASLEEP
            self._sleep_start = self._last_busy
            return [("state", ASLEEP)]
        if self.state == ASLEEP and busy:
            return self._end_sleep(now) + [("state", AWAKE)]
        return []

    def set_in_crib(self, now: float, in_crib: bool) -> list[tuple]:
        """宝宝被放下 / 抱走。抱走时若正在睡，结束这段睡眠。"""
        if in_crib == (self.state != AWAY):
            return []
        events = self._end_sleep(now) if self.state == ASLEEP else []
        self.state = AWAKE if in_crib else AWAY
        self._samples.clear()
        self.activity = 0.0
        self._last_busy = now
        return events + [("state", self.state)]

    def _end_sleep(self, now: float) -> list[tuple]:
        start, self._sleep_start = self._sleep_start, None
        hint, self.wake_hint = self.wake_hint, None
        if hint is not None and start is not None and start < hint < now:
            now = hint
        self.state = AWAKE
        if start is not None and now - start >= self.min_sleep_s:
            return [("sleep", start, now)]
        return []
