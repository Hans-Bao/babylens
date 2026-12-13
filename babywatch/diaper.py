"""While the baby is out of the cot, point the camera at the changing table and detect nappy changes;
turn back when someone is seen putting the baby into the cot.

The camera (Tapo C230) can pan and has two presets: cot and changing table (just to the right of the cot).

1. Picked up from the cot (cot changed a lot) → first "glance" at the changing table: after min_s seconds with
   nobody there, or quiet_s seconds of quiet after a change, turn back to the cot to confirm. If the baby is actually
   still in the cot (tucking in), stay on the cot; if not → go back to the changing table and "stay".
2. While staying: part of the cot is visible on the left of the frame; big motion there (an adult leaning in to
   put the baby down) → turn back to the cot to confirm (reason = "crib"); out of the cot for more than max_out_s
   (1.5 hours) → turn back regardless (reason = "timeout").
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

AT_CRIB = "crib"
GOING = "going"        # turning towards the changing table
AT_TABLE = "table"
RETURNING = "returning"
GLANCE, STAY = "glance", "stay"


class TableVisit:
    def __init__(self, min_s: float = 180.0, quiet_s: float = 60.0, max_s: float = 900.0,
                 move_s: float = 10.0, active: float = 0.03, edge_busy: float = 0.05,
                 edge_frames: int = 2, max_out_s: float = 5400.0, peek_s: float = 1200.0):
        self.min_s, self.quiet_s, self.max_s = min_s, quiet_s, max_s
        self.move_s = move_s        # time to pan + let the image settle; frames during it are ignored
        self.active = active        # MotionScorer score >= this means someone is moving on the changing table
        # change in the cot area on the left of the frame >= this for edge_frames frames in a row
        # = someone putting the baby into the cot
        self.edge_busy = edge_busy
        self.edge_frames = edge_frames
        self.max_out_s = max_out_s  # out of the cot this long without being put back → turn back to the cot
        # While staying, turn back to peek at the cot this often: when an adult puts the baby down from the far side
        # of the cot, only a hand shows on the left of the changing-table view
        # (12-10 08:16 put down, left-side change only 0.06; didn't turn back until the 1.5 h timeout,
        # missing 20 minutes of sleep)
        self.peek_s = peek_s
        self.state = AT_CRIB
        self.mode = GLANCE
        self.reason = ""            # reason for the latest turn back: glanced / crib / timeout / manual
        self.out_since = 0.0        # when the baby left the cot this time (timeout counts from here)
        self.started = 0.0          # when the camera started turning over
        self.arrived = 0.0
        self.last_motion = 0.0
        self.max_motion = 0.0
        self.busy_samples = 0
        self.edge_at = 0.0          # when the cot area started moving (time the baby was put down)
        # a nappy change is in progress on the mat (set externally from person detection); left-side motion
        # doesn't count meanwhile
        self.changing = False
        self._edge_run = 0
        self._moved_at = 0.0

    @property
    def away(self) -> bool:
        """The camera is not currently on the cot (including while panning either way)."""
        return self.state != AT_CRIB

    def start(self, now: float, mode: str = GLANCE, out_since: float | None = None) -> bool:
        """Call when turning to the changing table; True means a pan command must be sent."""
        if self.state != AT_CRIB:
            return False
        self.state, self.mode, self.started, self._moved_at = GOING, mode, now, now
        if out_since is not None:
            self.out_since = out_since
        self.max_motion, self.busy_samples, self._edge_run = 0.0, 0, 0
        return True

    def arrive(self, now: float, out_since: float | None = None) -> bool:
        """The camera was turned to the changing table by hand (not by babywatch): start watching as
        "arrived at the changing table, staying"."""
        if self.state != AT_CRIB:
            return False
        self.state, self.mode = AT_TABLE, STAY
        self.started = self.arrived = self.last_motion = now
        self.out_since = out_since if out_since is not None else now
        self.max_motion, self.busy_samples, self._edge_run = 0.0, 0, 0
        return True

    def stop(self, now: float) -> bool:
        """End early (manual); True means a turn-back command must be sent."""
        if self.state not in (GOING, AT_TABLE):
            return False
        self.state, self._moved_at, self.reason = RETURNING, now, "manual"
        return True

    def _return(self, now: float, reason: str) -> str:
        self.state, self._moved_at, self.reason = RETURNING, now, reason
        return "return"

    def update(self, now: float, motion: float, edge: float = 0.0) -> str | None:
        # reason: "glanced" glance done / "crib" motion at the cot / "peek" periodic check / "timeout" / "manual"
        """Call every frame while the camera is not on the cot. motion is the change on the changing mat, edge is
        the change in the cot area on the left of the frame.
        Returns an event: "arrived" at the changing table, "return" time to turn back (send the command; see
        reason), "back" returned to the cot, or None.
        """
        if self.state == GOING:
            if now - self._moved_at < self.move_s:
                return None
            self.state, self.arrived, self.last_motion = AT_TABLE, now, now
            return "arrived"
        if self.state == AT_TABLE:
            if motion >= self.active:
                self.last_motion = now
                self.busy_samples += 1
            self.max_motion = max(self.max_motion, motion)
            stayed = now - self.arrived
            if self.mode == GLANCE:
                if stayed >= self.max_s or (stayed >= self.min_s and now - self.last_motion >= self.quiet_s):
                    return self._return(now, "glanced")
                return None
            if self.out_since and now - self.out_since >= self.max_out_s:
                return self._return(now, "timeout")
            if not self.changing and now - self.arrived >= self.peek_s and now - self.last_motion > 30:
                return self._return(now, "peek")
            # During a nappy change on the mat an adult's hand may sweep into the left area; ignore that.
            # Check "changing" rather than "mat moving": an adult leaning over to put the baby in the cot
            # may also sweep across the mat
            if edge >= self.edge_busy and not self.changing:
                if self._edge_run == 0:
                    self.edge_at = now
                self._edge_run += 1
                if self._edge_run >= self.edge_frames:
                    return self._return(now, "crib")
            else:
                self._edge_run = 0
            return None
        if self.state == RETURNING and now - self._moved_at >= self.move_s:
            self.state = AT_CRIB
            return "back"
        return None


class ChangeDetector:
    """Decide whether a nappy change happened on this changing-table visit: person score >= threshold
    continuously for at least min_s seconds.

    Measured on two nappy changes on 2026-12-09 (12:41, 16:36): every check during the change was >= 0.56
    (mostly ~0.85); with the mat empty it is mostly below 0.3, and an adult walking past or holding up a phone
    occasionally spikes to 0.75, but never more than 2 checks in a row (10 seconds).
    A baby lying on the mat for over a minute is almost always a nappy change (or a clothes change, which is
    logged the same way and can be deleted on the records page).
    """

    def __init__(self, threshold: float = 0.5, every_s: float = 5.0, min_s: float = 60.0,
                 gap_s: float = 12.0):
        self.threshold, self.every_s, self.min_s = threshold, every_s, min_s
        self.gap_s = gap_s          # one missed check is allowed between two "person present" checks
        self.reset()

    def reset(self) -> None:
        self._finished: tuple[float, float] | None = None
        self._last_check = -1e18
        self._run: tuple[float, float] | None = None   # current run (start, last "person present")
        self.best: tuple[float, float] | None = None   # longest run
        self.max_score = 0.0

    def due(self, now: float) -> bool:
        return now - self._last_check >= self.every_s

    def add(self, now: float, score: float) -> None:
        self._last_check = now
        self.max_score = max(self.max_score, score)
        if score < self.threshold:
            if self._run and now - self._run[1] > self.gap_s:
                if self._run[1] - self._run[0] >= self.min_s:
                    self._finished = self._run
                self._run = None
            return
        if self._run and now - self._run[1] <= self.gap_s:
            self._run = (self._run[0], now)
        else:
            self._run = (now, now)
        if self.best is None or self._run[1] - self._run[0] > self.best[1] - self.best[0]:
            self.best = self._run

    def current(self) -> tuple[float, float] | None:
        """The "person present" run still in progress."""
        return self._run

    def pop_finished(self) -> tuple[float, float] | None:
        """The nappy change that just finished (start, end); cleared once taken. There may be several changes
        while staying at the changing table; each is logged separately."""
        done, self._finished = self._finished, None
        return done

    def flush(self) -> tuple[float, float] | None:
        """Leaving the changing table: a run still in progress that is already long enough also counts as finished."""
        done = self.pop_finished()
        if done is None and self._run and self._run[1] - self._run[0] >= self.min_s:
            done = self._run
        self._run = None
        return done

    def result(self) -> tuple[float, float] | None:
        """(start, end) of the nappy change; None if there was none."""
        if self.best and self.best[1] - self.best[0] >= self.min_s:
            return self.best
        return None


CRIB, TABLE, ARMS = "crib", "table", "arms"
WHERE_ZH = {CRIB: "婴儿床", TABLE: "尿布台", ARMS: "喂奶 / 拍嗝"}


class Whereabouts:
    """Where the baby is: cot, changing table, or neither = in an adult's arms for a feed / burping.

    Time out of the cot is split by nappy changes into several "in arms" segments (feed then change, or change
    then feed; 12-09 20:47 was feed then change). When the baby is put back in the cot all segments are handed over,
    and the caller picks the feed segment using manually logged bottle feeds.
    """

    # A feed plus burping is usually 10+ minutes; shorter is mostly a quick cuddle or tucking in
    # (12-09 20:15 was wrongly logged as a 4-minute feed)
    def __init__(self, min_feed_s: float = 600.0, max_feed_s: float = 5400.0):
        self.where: str | None = None
        self.since: float | None = None
        self.min_feed_s, self.max_feed_s = min_feed_s, max_feed_s
        self._seg_start: float | None = None
        self._segments: list[tuple[float, float]] = []

    def _set(self, where: str, at: float | None) -> bool:
        if where == self.where:
            return False
        self.where, self.since = where, at
        return True

    def picked_up(self, at: float) -> bool:
        if self.where not in (None, CRIB):
            return False
        self._seg_start, self._segments = at, []
        return self._set(ARMS, at)

    def on_table(self, at: float) -> bool:
        if self.where == TABLE:
            return False
        if self.where == ARMS and self._seg_start is not None:
            self._segments.append((self._seg_start, at))
        self._seg_start = None
        return self._set(TABLE, at)

    def off_table(self, at: float) -> bool:
        if self.where != TABLE:
            return False
        self._seg_start = at
        return self._set(ARMS, at)

    def put_down(self, at: float) -> list[tuple[float, float]] | None:
        """Put back in the cot. Returns the "in arms" segments while out of the cot (excluding nappy changes);
        None if all are too short or the whole thing looks like an outing."""
        if self.where == ARMS and self._seg_start is not None:
            self._segments.append((self._seg_start, at))
        segments = [seg for seg in self._segments if seg[1] - seg[0] >= 60]
        first = self._segments[0][0] if self._segments else None
        self._set(CRIB, at)
        self._seg_start, self._segments = None, []
        if first is None or at - first > self.max_feed_s:
            return None
        if not any(e - s >= self.min_feed_s for s, e in segments):
            return None
        return segments

    def still_in_crib(self, at: float) -> bool:
        """Never actually left (the baby was in the cot when the camera turned back): back to cot, no feed window."""
        self._seg_start, self._segments = None, []
        return self._set(CRIB, self.since if self.where == CRIB else at)

    def restore(self, where: str, since: float | None) -> None:
        """Restore from where.json after a babywatch restart (if out of the cot, continue from when the baby left;
        the nappy-change segments are lost)."""
        self.where, self.since = where, since
        self._segments = []
        self._seg_start = since if where in (ARMS, TABLE) else None
        if where == TABLE:
            self.where = ARMS

    def unknown_absent(self, at: float) -> bool:
        """Not in the cot at startup: unknown when the baby left, so just show "not in the cot"."""
        return self._set(ARMS, None)

    def payload(self) -> dict:
        since = datetime.fromtimestamp(self.since).astimezone().isoformat(timespec="seconds") if self.since else None
        return {"where": self.where, "label": WHERE_ZH.get(self.where, "未知"), "since": since}


class VisitRecorder:
    """Save frames from each changing-table visit (one every every_s seconds) for analysing and tuning the rules."""

    def __init__(self, root: str | Path, every_s: float = 5.0):
        self.root, self.every_s = Path(root), every_s
        self.dir: Path | None = None
        self._last = 0.0

    def begin(self, now: float) -> None:
        self.dir = self.root / datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S")
        self.dir.mkdir(parents=True, exist_ok=True)
        self._last = 0.0

    def frame(self, now: float, frame: np.ndarray) -> None:
        if self.dir is None or now - self._last < self.every_s:
            return
        self._last = now
        name = datetime.fromtimestamp(now).strftime("%H%M%S") + ".jpg"
        cv2.imwrite(str(self.dir / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])

    def end(self, info: dict) -> None:
        if self.dir is None:
            return
        with open(self.root / "visits.jsonl", "a") as f:
            f.write(json.dumps({"dir": self.dir.name, **info}, ensure_ascii=False) + "\n")
        self.dir = None
