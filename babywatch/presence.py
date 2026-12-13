"""Decide whether the baby is in the cot: person detection (YOLOX) + face detection (YuNet), smoothed over time.

Why it's needed: judging only by how still the image is, an empty cot is the stillest image of all and would be
taken as "asleep". Parameters come from an evaluation against hand labels on two days of recordings, 2026-12-06~07
(one frame per minute, 775 labelled minutes): window 3, enter >=0.5, leave <0.3, face >=0.7 gets only 4 minutes
wrong, all within a minute of being put down / picked up. To re-evaluate, see tools/eval_presence.py.

But the model misses: swaddled, only the top of the head showing, dim warm light — the score can stay at 0.01 for
an hour and a half (night of 2026-12-07). So leaving the cot also needs CribChange to confirm "an adult reached in,
and afterwards the cot looks different". Overall behaviour is validated by replaying recordings with tools/replay.py.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

PRESENT = "present"
ABSENT = "absent"


class PresenceDetector:
    """Score a single frame: 0-1, higher means more likely someone is in the cot."""

    SIZE = 640  # YOLOX input side length

    def __init__(self, model_dir: str | Path, face_threshold: float = 0.7):
        model_dir = Path(model_dir)
        self.net = cv2.dnn.readNet(str(model_dir / "yolox_s.onnx"))
        # The large model is only used when about to decide the baby has left (verify); without this file,
        # fall back to the small model
        x = model_dir / "yolox_x.onnx"
        self.big = cv2.dnn.readNet(str(x)) if x.exists() else None
        self.face = cv2.FaceDetectorYN.create(str(model_dir / "yunet.onnx"), "", (1280, 720), 0.3, 0.3, 50)
        self.face_threshold = face_threshold

    def person(self, img: np.ndarray, net=None) -> float:
        """Highest confidence for the COCO "person" class (objectness × class score)."""
        net = net or self.net
        h, w = img.shape[:2]
        r = min(self.SIZE / h, self.SIZE / w)
        pad = np.full((self.SIZE, self.SIZE, 3), 114, np.uint8)
        pad[:int(h * r), :int(w * r)] = cv2.resize(img, (int(w * r), int(h * r)))
        net.setInput(cv2.dnn.blobFromImage(pad, 1.0, (self.SIZE, self.SIZE)))
        out = net.forward()[0]
        return float((out[:, 4] * out[:, 5]).max())

    def face_score(self, img: np.ndarray) -> float:
        _, faces = self.face.detect(cv2.resize(img, (1280, 720)))
        return 0.0 if faces is None else float(faces[:, -1].max())

    def verify(self, img: np.ndarray) -> float:
        """Re-check with the large model (YOLOX-X): it usually recognises a swaddled baby the small model misses
        (12-09 21:50, swaddled, face turned sideways: small model median 0.17, large model 0.74; on an empty cot the
        large model is always ≤ 0.01). Takes about 1 second."""
        return self.person(img, self.big) if self.big is not None else self.score(img)

    def score(self, img: np.ndarray) -> float:
        # With the face turned sideways or under a blanket the person score runs low; a clear face makes up for it
        if self.face_score(img) >= self.face_threshold:
            return 1.0
        return self.person(img)


@dataclass
class PresenceTracker:
    """Average the last `window` scores with hysteresis, so a single misjudged frame doesn't flip the state."""

    window: int = 3
    enter: float = 0.5
    leave: float = 0.3

    state: str | None = None   # unknown until the first score arrives
    level: float = 0.0
    _scores: deque = field(default_factory=deque)

    def update(self, score: float, can_leave=True) -> str | None:
        """Feed one score; returns the new state when it changes, otherwise None.

        With can_leave=False the state never goes from "in cot" to "empty cot": the baby can't leave the cot alone,
        so a score drop while the cot hasn't changed (see CribChange) means the model missed, not that the baby left.
        """
        self._scores.append(score)
        while len(self._scores) > self.window:
            self._scores.popleft()
        self.level = sum(self._scores) / len(self._scores)
        new = self.state
        if self.state != PRESENT and self.level >= self.enter:
            new = PRESENT
        elif self.state != ABSENT and self.level < self.leave and (
                self.state is None or (can_leave() if callable(can_leave) else can_leave)):
            # can_leave may be a function, called only when actually about to declare the cot empty
            # (large-model confirmation is slow)
            new = ABSENT
        if new != self.state:
            self.state = new
            return new
        return None

    def force(self, state: str) -> None:
        """Manual override: set the state directly and fill the history with the matching score."""
        self.state = state
        fill = 1.0 if state == PRESENT else 0.0
        self._scores = deque([fill] * self.window)
        self.level = fill


class CribChange:
    """Decide "after an adult reached into the cot, does the cot look different?"; only then may it be judged empty.

    The baby can't leave the cot alone, so a drop in the in-cot score usually means the model missed the baby
    (swaddled, only the top of the head showing, dim warm light). Checking only "did an adult reach in" isn't enough
    either: an adult leans over for a look or tucks the blanket in and the baby is still in the cot (12-07 21:34).
    So: on a large-area change, keep the frame from before the change; once the image has been quiet again for
    settle_s seconds, compare against it — picked up, the baby's area has changed entirely; a look or tuck-in,
    almost nothing changed. A stream outage is also treated as "someone reached in" (the baby may have been picked
    up meanwhile), compared the same way once the stream reconnects and settles.

    One more case is allowed: the model recognised the baby just before the reach-in (within seen_s seconds) and the
    score dropped after it — a normal pick-up. The "before" frame is sometimes already an adult bending over and
    hiding the baby, so the comparison can't tell (12-07 15:51); while in the look/tuck-in case (21:34) the model
    hadn't recognised the baby for an hour, so this rule doesn't let it through.
    """

    def __init__(self, roi=(0.0, 0.0, 1.0, 1.0), busy: float = 0.15, active: float = 0.03,
                 settle_s: float = 20.0, changed: float = 0.12, hold_s: float = 240.0,
                 open_s: float = 900.0, seen_s: float = 180.0, width: int = 320, pixel_delta: int = 25):
        self.roi, self.width, self.pixel_delta = roi, width, pixel_delta
        self.busy = busy            # MotionScorer score >= this means an adult reached in
        # after a reach-in, small motions >= active keep the episode going (adult slowly bending, standing up with baby)
        self.active = active
        self.settle_s = settle_s    # then wait this long of quiet before comparing
        # fraction of changed pixels between before/after >= this means the cot looks different. Measured on the
        # night of 12-07: adult looking / tucking in 1.7~3.3%, baby wriggling out of the swaddle 10.5%, picked up 15~49%
        self.changed = changed
        # once the cot looks different, allow "empty" until the baby is recognised again (put down) or open_s passes
        self.open_s = open_s
        # the "baby recognised just before the reach-in" rule: allowed within hold_s seconds after the episode ends
        # (the smoothing window takes up to 3 minutes to drop)
        self.hold_s = hold_s
        self.seen_s = seen_s
        self.last: float | None = None      # when the cot last "looked different"
        self.last_change: float = 0.0       # result of the latest comparison (for logging)
        self._quiet: np.ndarray | None = None   # latest quiet frame
        self._before: np.ndarray | None = None  # frame before this episode; None means no episode in progress
        self._last_busy: float | None = None
        self._seen: float | None = None          # when the model last recognised the baby
        self._seen_at_start: float | None = None  # _seen at the start of this episode
        self._episode_start = 0.0

    def saw_baby(self, now: float, score: float, enter: float, max_motion: float) -> None:
        """Call after each in-cot check: score is this frame's score, max_motion the largest image change since the
        previous check."""
        if score < enter:
            return
        self._seen = now
        # Baby recognised again after the cot changed, and the image is quiet: put down or re-wrapped, not picked up.
        # If the image isn't quiet an adult is probably still at the cot (the model saw the adult); ignore (12-06 18:22)
        if (self.last is not None and self._before is None and now > self.last
                and max_motion < self.active):
            self.last = None

    def _start(self, now: float) -> None:
        if self._before is None:
            self._before = self._quiet if self._quiet is not None else np.zeros(0, np.uint8)
            self._episode_start = now
            self._seen_at_start = self._seen

    def _prep(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        rx, ry, rw, rh = self.roi
        crop = frame[int(ry * h):int((ry + rh) * h), int(rx * w):int((rx + rw) * w)]
        small = cv2.resize(crop, (self.width, max(1, int(crop.shape[0] * self.width / crop.shape[1]))))
        if small.ndim == 3:
            small = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        return cv2.GaussianBlur(small, (7, 7), 0)

    def discard(self) -> None:
        """Drop the comparison in progress and restart from the next quiet frame. Used when the baby is confirmed
        just put back in the cot: the comparison started on turning back used the empty cot, so it would come out as
        "looks different" and must not count as being picked up again (12-09 23:50)."""
        self._before = None
        self._quiet = None

    def outage(self, now: float) -> None:
        """Video stream dropped: treat as a reach-in, using the last frame before the outage as the baseline."""
        self._start(now)
        self._last_busy = now

    def update(self, now: float, frame: np.ndarray, motion: float) -> float | None:
        """Call every frame. Returns the before/after change fraction when an episode ends, otherwise None."""
        img = self._prep(frame)
        if motion >= self.busy or (self._before is not None and motion >= self.active):
            self._start(now)
            self._last_busy = now
            return None
        if self._before is not None:
            if now - self._last_busy < self.settle_s:
                return None
            before, self._before = self._before, None
            result = 0.0
            if before.shape == img.shape:
                result = float((cv2.absdiff(before, img) > self.pixel_delta).mean())
            self.last_change = result
            if result >= self.changed:
                self.last = now
            self._quiet = img
            return result
        self._quiet = img
        return None

    @property
    def episode_start(self) -> float | None:
        """When the latest reach-in (or outage) started."""
        return self._episode_start or None

    def recent(self, now: float) -> bool:
        """Whether the cot recently "looked different after a reach-in"."""
        return self.last is not None and now - self.last <= self.open_s

    def allows_leave(self, now: float) -> bool:
        if self.recent(now):
            return True
        return (self._last_busy is not None and now - self._last_busy <= self.hold_s
                and self._seen_at_start is not None
                and self._episode_start - self._seen_at_start <= self.seen_s)
