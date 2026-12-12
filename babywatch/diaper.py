"""宝宝不在婴儿床时，摄像头对着尿布台，识别换尿布；看到有人往婴儿床里放宝宝再转回来。

摄像头（Tapo C230）可以转动，存了两个预置位：婴儿床、尿布台（就在婴儿床右边）。

1. 抱出床（床里大变样）→ 先去尿布台"看一眼"（glance）：没人 min_s 秒、或换完安静 quiet_s 秒就转回
   婴儿床确认——宝宝其实还在床上（掖被子）就留在婴儿床；不在 → 回尿布台"守着"（stay）。
2. 守着期间：画面左边能看到一部分婴儿床，那里大幅度动起来（大人俯身放宝宝）→ 转回婴儿床确认
   （reason = "crib"）；离床超过 max_out_s（1.5 小时）不管怎样都转回（reason = "timeout"）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

AT_CRIB = "crib"
GOING = "going"        # 正在转向尿布台
AT_TABLE = "table"
RETURNING = "returning"
GLANCE, STAY = "glance", "stay"


class TableVisit:
    def __init__(self, min_s: float = 180.0, quiet_s: float = 60.0, max_s: float = 900.0,
                 move_s: float = 10.0, active: float = 0.03, edge_busy: float = 0.05,
                 edge_frames: int = 2, max_out_s: float = 5400.0, peek_s: float = 1200.0):
        self.min_s, self.quiet_s, self.max_s = min_s, quiet_s, max_s
        self.move_s = move_s        # 转动 + 画面稳定需要的时间，期间的画面不用
        self.active = active        # MotionScorer 分数 >= 它算尿布台上有人在动
        self.edge_busy = edge_busy  # 画面左边婴儿床那一块的变化 >= 它，连续 edge_frames 帧 = 有人往床里放宝宝
        self.edge_frames = edge_frames
        self.max_out_s = max_out_s  # 离床这么久还没放回，转回婴儿床
        # 守着时每隔这么久转回婴儿床看一眼：大人从婴儿床另一边放宝宝时，尿布台视角左边只露出一只手
        # （12-10 08:16 放下，左边变化只有 0.06，一直到 1.5 小时超时才转回去，漏了 20 分钟睡眠）
        self.peek_s = peek_s
        self.state = AT_CRIB
        self.mode = GLANCE
        self.reason = ""            # 最近一次转回的原因：glanced / crib / timeout / manual
        self.out_since = 0.0        # 这次离床的时刻（超时从这里算）
        self.started = 0.0          # 开始转过去的时刻
        self.arrived = 0.0
        self.last_motion = 0.0
        self.max_motion = 0.0
        self.busy_samples = 0
        self.edge_at = 0.0          # 婴儿床那一块开始动的时刻（放宝宝的时间）
        self.changing = False       # 垫子上正在换尿布（由外面根据人体检测设置），这时左边的动静不算
        self._edge_run = 0
        self._moved_at = 0.0

    @property
    def away(self) -> bool:
        """摄像头当前不在婴儿床（包括来回转动途中）。"""
        return self.state != AT_CRIB

    def start(self, now: float, mode: str = GLANCE, out_since: float | None = None) -> bool:
        """要转去尿布台时调用；返回 True 表示需要发转动命令。"""
        if self.state != AT_CRIB:
            return False
        self.state, self.mode, self.started, self._moved_at = GOING, mode, now, now
        if out_since is not None:
            self.out_since = out_since
        self.max_motion, self.busy_samples, self._edge_run = 0.0, 0, 0
        return True

    def arrive(self, now: float, out_since: float | None = None) -> bool:
        """摄像头被手动转到了尿布台（不是 babywatch 转的）：直接按"已到尿布台、守着"开始看。"""
        if self.state != AT_CRIB:
            return False
        self.state, self.mode = AT_TABLE, STAY
        self.started = self.arrived = self.last_motion = now
        self.out_since = out_since if out_since is not None else now
        self.max_motion, self.busy_samples, self._edge_run = 0.0, 0, 0
        return True

    def stop(self, now: float) -> bool:
        """提前结束（手动）；返回 True 表示需要发转回命令。"""
        if self.state not in (GOING, AT_TABLE):
            return False
        self.state, self._moved_at, self.reason = RETURNING, now, "manual"
        return True

    def _return(self, now: float, reason: str) -> str:
        self.state, self._moved_at, self.reason = RETURNING, now, reason
        return "return"

    def update(self, now: float, motion: float, edge: float = 0.0) -> str | None:
        # reason："glanced" 看一眼 / "crib" 婴儿床那边有动静 / "peek" 定时回去看 / "timeout" 超时 / "manual"
        """摄像头不在婴儿床时每帧调用。motion 是换尿布垫上的变化，edge 是画面左边婴儿床那一块的变化。
        返回事件："arrived" 到了尿布台、"return" 该转回去了（需要发命令，原因见 reason）、"back" 已回到婴儿床、None。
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
            # 垫子上正在换尿布时大人的手可能扫到左边，不算。只看"正在换"而不是"垫子在动"：
            # 大人俯身往婴儿床里放宝宝时身体也可能扫过垫子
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
    """判断这次在尿布台有没有换尿布：人体检测分数连续 >= threshold 至少 min_s 秒。

    2026-12-09 两次换尿布（12:41、16:36）实测：换的全程每次检查都 >= 0.56（多在 0.85 左右）；
    垫子空着时多在 0.3 以下，大人路过、举手机偶尔冲到 0.75，但连续不超过 2 次（10 秒）。
    宝宝在垫子上躺 1 分钟以上，基本就是在换尿布（或换衣服，同样记一笔，可以在记录页删掉）。
    """

    def __init__(self, threshold: float = 0.5, every_s: float = 5.0, min_s: float = 60.0,
                 gap_s: float = 12.0):
        self.threshold, self.every_s, self.min_s = threshold, every_s, min_s
        self.gap_s = gap_s          # 两次"有人"之间允许漏掉一次检查
        self.reset()

    def reset(self) -> None:
        self._finished: tuple[float, float] | None = None
        self._last_check = -1e18
        self._run: tuple[float, float] | None = None   # 当前连续段（开始, 最后一次有人）
        self.best: tuple[float, float] | None = None   # 最长的一段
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
        """当前还在持续的"有人"连续段。"""
        return self._run

    def pop_finished(self) -> tuple[float, float] | None:
        """刚结束的一次换尿布（开始, 结束）；取一次就清掉。守在尿布台期间可能换好几次，每次都单独记。"""
        done, self._finished = self._finished, None
        return done

    def flush(self) -> tuple[float, float] | None:
        """要离开尿布台了：还在进行、已经够长的那次也算结束。"""
        done = self.pop_finished()
        if done is None and self._run and self._run[1] - self._run[0] >= self.min_s:
            done = self._run
        self._run = None
        return done

    def result(self) -> tuple[float, float] | None:
        """换尿布的（开始, 结束）；没有则 None。"""
        if self.best and self.best[1] - self.best[0] >= self.min_s:
            return self.best
        return None


CRIB, TABLE, ARMS = "crib", "table", "arms"
WHERE_ZH = {CRIB: "婴儿床", TABLE: "尿布台", ARMS: "喂奶 / 拍嗝"}


class Whereabouts:
    """宝宝在哪：婴儿床、尿布台，两处都不在 = 在大人怀里喂奶、拍嗝。

    离床期间被换尿布切成几段"怀里"的时间（可能先喂后换，也可能先换后喂，12-09 20:47 是先喂后换），
    放回婴儿床时把这几段都交出去，由调用方结合手动记的瓶喂挑出喂奶的那一段。
    """

    # 喂奶加拍嗝通常 10 分钟以上；更短的多半是抱起来哄一下、掖被子（12-09 20:15 误记成 4 分钟喂奶）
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
        """放回婴儿床。返回离床期间"怀里"的几段时间（换尿布之外），都太短或整体像出门则 None。"""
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
        """其实没离开过（摄像头转回来时宝宝就在床上）：回到婴儿床，不给喂奶窗口。"""
        self._seg_start, self._segments = None, []
        return self._set(CRIB, self.since if self.where == CRIB else at)

    def restore(self, where: str, since: float | None) -> None:
        """babywatch 重启后从 where.json 恢复（离床的话从离床时刻接着算，换尿布的分段丢失）。"""
        self.where, self.since = where, since
        self._segments = []
        self._seg_start = since if where in (ARMS, TABLE) else None
        if where == TABLE:
            self.where = ARMS

    def unknown_absent(self, at: float) -> bool:
        """刚启动就不在床上：不知道什么时候离开的，只显示"不在床上"。"""
        return self._set(ARMS, None)

    def payload(self) -> dict:
        since = datetime.fromtimestamp(self.since).astimezone().isoformat(timespec="seconds") if self.since else None
        return {"where": self.where, "label": WHERE_ZH.get(self.where, "未知"), "since": since}


class VisitRecorder:
    """把每次去尿布台看到的画面存下来（每 every_s 秒一张），用来分析和调识别规则。"""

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
