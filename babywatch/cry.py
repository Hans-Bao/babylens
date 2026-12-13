"""哭声识别与记录。

分工：
- Frigate 的 YAMNet 一直在听，决定**什么时候开始哭、什么时候停**（连续运行、误报低）；
- babycry（github.com/Hans-Bao/babycry）对这段声音做**二次确认**（是不是宝宝在哭），
  并结合照护记录（距上次喂奶、醒了多久、距上次换尿布、月龄）给出**可能原因**。
  babycry 的公开数据验证：是否在哭 AUC 0.98；仅凭声音判断原因与随机无显著差异，所以原因主要来自照护记录。

babycry 单独对每个片段有约 8% 的误报，不适合全天候自己判断，所以只在 Frigate 听到哭声时才调用。
没装 babycry 时照常按 Frigate 的结果记录，只是没有确认和原因。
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

SR = 8000          # babycry 的输入采样率，也正好是 Tapo 的音频（PCMA 8 kHz）
CHUNK = SR // 10   # 0.1 秒

try:
    from babycry.plugin import handle as babycry_handle
except ImportError:      # 没装 babycry：只用 Frigate 的结果
    babycry_handle = None


class AudioTap(threading.Thread):
    """用 ffmpeg 从 RTSP 拉音频（8 kHz 单声道 16 bit），保留最近 seconds 秒。断流自动重连。"""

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
        """最近 seconds 秒的音频；不够一半或太旧（> 3 秒没新数据）返回 None。"""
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
    end: float | None = None          # Frigate 说停了的时刻减去它的等待时间
    closed_at: float | None = None
    analyses: list = field(default_factory=list)   # [(时刻, babycry 结果)]

    @property
    def duration(self) -> float:
        return max(0.0, (self.end or self.start) - self.start)

    @property
    def confirmed(self) -> bool | None:
        """babycry 有没有确认是哭声；没做过分析返回 None。"""
        ok = [r for _, r in self.analyses if r.get("status") != "error"]
        if not ok:
            return None
        return any(r.get("is_crying") for r in ok)

    @property
    def probability(self) -> float:
        return max((r.get("cry_probability") or 0.0 for _, r in self.analyses), default=0.0)

    @property
    def best(self) -> dict | None:
        """判断为哭、哭声概率最高的那次分析（带可能原因）。"""
        crying = [r for _, r in self.analyses if r.get("is_crying")]
        return max(crying, key=lambda r: r.get("cry_probability") or 0.0) if crying else None


class CryEpisodes:
    """把 Frigate 的 crying ON/OFF 合成"一次哭闹"，并安排什么时候让 babycry 分析。

    - Frigate 停止听到哭声 tail_s 秒后才发 OFF，结束时间往回算 tail_s；
    - 停了不到 merge_gap_s 又哭，算同一次（哄的间隙）；
    - 开始 first_after_s 秒后分析一次，之后每 every_s 秒一次，最多 max_analyses 次。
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
            elif ep.closed_at is not None:      # 合并间隙内又哭了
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
    """(一句话摘要, 详细说明) 用于日志和 Baby Buddy 笔记。"""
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
    """删除 keep_days 天前保存的哭声片段。"""
    if not os.path.isdir(directory):
        return
    cutoff = time.time() - keep_days * 86400
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if name.endswith(".wav") and os.path.getmtime(path) < cutoff:
            os.remove(path)
