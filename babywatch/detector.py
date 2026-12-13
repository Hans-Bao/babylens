"""Image activity scoring + sleep state machine. No network dependency, so it is easy to test on its own."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

AWAY = "away"      # baby not in the cot; no judgement made
AWAKE = "awake"
ASLEEP = "asleep"


def parse_roi(text: str) -> tuple[float, float, float, float]:
    """Parse "x,y,w,h" (fractions of the frame, 0-1)."""
    x, y, w, h = (float(v) for v in text.split(","))
    if not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 - x and 0 < h <= 1 - y):
        raise ValueError(f"CRIB_ROI 超出画面范围: {text}")
    return x, y, w, h


class MotionScorer:
    """Compare two consecutive sampled frames and return the fraction of changed pixels in the cot region (0-1)."""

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
        # Blur out night-vision noise, otherwise IR mode shows constant "activity"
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
    """Infer asleep / awake from activity scores and crying.

    - fraction of active samples in the last window_s seconds >= awake_ratio, or crying → "busy"
    - no busy for settle_s seconds in a row → asleep; sleep start is the last busy moment
    - busy again while asleep → awake; the sleep only counts if it lasted >= min_sleep_s
    """

    min_score: float = 0.01    # below this is noise
    max_score: float = 0.60    # above this is a global lighting change (lights on/off, day/night switch); ignored
    window_s: float = 60.0
    awake_ratio: float = 0.2
    settle_s: float = 600.0
    min_sleep_s: float = 1200.0

    state: str = AWAKE
    activity: float = 0.0      # fraction of active samples in the current window
    _samples: deque = field(default_factory=deque)
    _last_busy: float | None = None
    _sleep_start: float | None = None
    # The cot is out of view while the camera faces the changing table; if the baby is then judged awake/picked up,
    # the sleep ends at the moment an adult reached in before the camera turned away
    wake_hint: float | None = None

    def update(self, now: float, score: float, crying: bool = False) -> list[tuple]:
        """Feed one sample; returns a list of events: ("state", new_state) or ("sleep", start, end)."""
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
        """Baby put down / picked up. If picked up while asleep, end that sleep."""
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
