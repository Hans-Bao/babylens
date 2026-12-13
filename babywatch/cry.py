"""Cry detection and logging.

Division of labour:
- Frigate's YAMNet listens continuously and decides **when crying starts and stops** (always on, few false positives);
- babycry (github.com/Hans-Bao/babycry) **double-checks** the clip (is it really the baby crying?) and,
  using the care log (time since last feed, time awake, time since last nappy change, age in months),
  gives **possible reasons**. babycry's validation on public data: is-crying AUC 0.98; judging the reason from
  sound alone is not significantly better than chance, so reasons come mainly from the care log.

On its own babycry has ~8% false positives per clip, too many for round-the-clock use, so it is only called
when Frigate hears crying. Without babycry installed, episodes are still logged from Frigate's results,
just without confirmation or reasons.
"""

from __future__ import annotations

import collections
import io
import logging
import os
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field

import numpy as np

log = logging.getLogger("babywatch.cry")

SR = 8000          # babycry's input sample rate, which is also Tapo's audio (PCMA 8 kHz)
CHUNK = SR // 10   # 0.1 s

try:
    from babycry.plugin import handle as babycry_handle
except ImportError:      # babycry not installed: use Frigate's results only
    babycry_handle = None


class AudioTap(threading.Thread):
    """Pull audio from RTSP with ffmpeg (8 kHz mono 16-bit), keeping the last `seconds` seconds.
    Reconnects automatically when the stream drops."""

    def __init__(self, url: str, seconds: float = 60.0):
        super().__init__(daemon=True, name="audio-tap")
        self.url = url
        self.buf: collections.deque = collections.deque(maxlen=int(seconds * 10))
        self.lock = threading.Lock()
        self.connected = False

    def run(self) -> None:
        cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", self.url,
               "-vn", "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
        while True:
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except FileNotFoundError:
                log.error("找不到 ffmpeg，哭声确认关闭")
                return
            log.info("音频流已连接")
            self.connected = True
            while True:
                data = proc.stdout.read(CHUNK * 2)
                if len(data) < CHUNK * 2:
                    break
                with self.lock:
                    self.buf.append((time.time(), np.frombuffer(data, dtype=np.int16)))
            self.connected = False
            proc.kill()
            proc.wait()
            log.warning("音频流中断，5 秒后重连")
            time.sleep(5)

    def clip(self, seconds: float) -> np.ndarray | None:
        """Audio from the last `seconds` seconds; None if less than half is available or it is stale
        (no new data for > 3 s)."""
        with self.lock:
            chunks = list(self.buf)[-int(seconds * 10):]
        if len(chunks) < seconds * 5 or time.time() - chunks[-1][0] > 3:
            return None
        return np.concatenate([c for _, c in chunks])


def to_wav(x: np.ndarray, sr: int = SR) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(x.astype(np.int16).tobytes())
    return out.getvalue()


@dataclass
class Episode:
    start: float
    end: float | None = None          # when Frigate reported it stopped, minus its wait time
    closed_at: float | None = None
    analyses: list = field(default_factory=list)   # [(time, babycry result)]

    @property
    def duration(self) -> float:
        return max(0.0, (self.end or self.start) - self.start)

    @property
    def confirmed(self) -> bool | None:
        """Whether babycry confirmed crying; None if no analysis has run."""
        ok = [r for _, r in self.analyses if r.get("status") != "error"]
        if not ok:
            return None
        return any(r.get("is_crying") for r in ok)

    @property
    def probability(self) -> float:
        return max((r.get("cry_probability") or 0.0 for _, r in self.analyses), default=0.0)

    @property
    def best(self) -> dict | None:
        """The analysis judged as crying with the highest cry probability (includes possible reasons)."""
        crying = [r for _, r in self.analyses if r.get("is_crying")]
        return max(crying, key=lambda r: r.get("cry_probability") or 0.0) if crying else None


class CryEpisodes:
    """Merge Frigate's crying ON/OFF into "one crying episode" and schedule when babycry analyses it.

    - Frigate sends OFF only tail_s seconds after it stops hearing crying, so the end time is moved back by tail_s;
    - crying again within merge_gap_s of stopping counts as the same episode (a pause while soothing);
    - analyse once first_after_s seconds after the start, then every every_s seconds, at most max_analyses times.
    """

    def __init__(self, tail_s: float = 30, merge_gap_s: float = 120, first_after_s: float = 4,
                 every_s: float = 30, max_analyses: int = 8, lead_s: float = 2):
        self.tail_s, self.merge_gap_s = tail_s, merge_gap_s
        self.first_after_s, self.every_s, self.max_analyses, self.lead_s = first_after_s, every_s, max_analyses, lead_s
        self.current: Episode | None = None

    @property
    def active(self) -> bool:
        return self.current is not None and self.current.closed_at is None

    def frigate(self, now: float, crying: bool) -> None:
        ep = self.current
        if crying:
            if ep is None:
                self.current = Episode(start=now - self.lead_s)
            elif ep.closed_at is not None:      # crying again within the merge gap
                ep.end, ep.closed_at = None, None
        elif ep is not None and ep.closed_at is None:
            ep.closed_at = now
            ep.end = max(ep.start + 1, now - self.tail_s)

    def analysis_due(self, now: float) -> bool:
        ep = self.current
        if ep is None or ep.closed_at is not None or len(ep.analyses) >= self.max_analyses:
            return False
        if not ep.analyses:
            return now - ep.start >= self.first_after_s + self.lead_s
        return now - ep.analyses[-1][0] >= self.every_s

    def add_analysis(self, now: float, result: dict) -> None:
        if self.current is not None:
            self.current.analyses.append((now, result))

    def pop_finished(self, now: float) -> Episode | None:
        ep = self.current
        if ep is not None and ep.closed_at is not None and now - ep.closed_at >= self.merge_gap_s:
            self.current = None
            return ep
        return None


def describe(ep: Episode) -> tuple[str, str]:
    """(one-line summary, details) for the log and Baby Buddy notes."""
    m, s = divmod(int(round(ep.duration)), 60)
    length = f"{m} 分 {s} 秒" if m else f"{s} 秒"
    best = ep.best
    if best and best.get("predictions"):
        preds = " · ".join(f"{p['title']} {p['probability']:.0%}" for p in best["predictions"][:3])
        conf = {"high": "高", "medium": "中", "low": "低"}.get(best.get("confidence"), "低")
        reasons = "；".join(best.get("context_reasons") or [])
        detail = f"可能原因（置信度{conf}）：{preds}" + (f"\n依据：{reasons}" if reasons else "")
        return f"哭了 {length}，可能：{best['predictions'][0]['title']}", detail
    return f"哭了 {length}", ""


def cleanup(directory: str, keep_days: float = 14) -> None:
    """Delete saved cry clips older than keep_days days."""
    if not os.path.isdir(directory):
        return
    cutoff = time.time() - keep_days * 86400
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if name.endswith(".wav") and os.path.getmtime(path) < cutoff:
            os.remove(path)
