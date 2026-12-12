"""判断宝宝是否在婴儿床里：人体检测（YOLOX）+ 人脸检测（YuNet），再做时间平滑。

为什么需要它：只看画面静不静，空床是最静的画面，会被当成"睡着"。
参数来自 2026-12-06~07 两天录像的人工标注评估（每分钟一帧，775 个已标注分钟）：
窗口 3 次、进入 ≥0.5、离开 <0.3、人脸 ≥0.7 时只错 4 分钟，都在放下/抱起前后一分钟内。
重新评估见 tools/eval_presence.py。

但模型会漏：包着包被、只露头顶、昏暗暖光下分数可以连续一个半小时只有 0.01（2026-12-07 夜里）。
所以离开床还要 CribChange 确认"有大人伸手进来、之后床里变了样"。整体效果用 tools/replay.py 在录像上重放验证。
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
    """对单帧打分：0~1，越高越像床里有人。"""

    SIZE = 640  # YOLOX 输入边长

    def __init__(self, model_dir: str | Path, face_threshold: float = 0.7):
        model_dir = Path(model_dir)
        self.net = cv2.dnn.readNet(str(model_dir / "yolox_s.onnx"))
        # 大模型只在"要判定宝宝离开了"时用（verify），没有这个文件就退回小模型
        x = model_dir / "yolox_x.onnx"
        self.big = cv2.dnn.readNet(str(x)) if x.exists() else None
        self.face = cv2.FaceDetectorYN.create(str(model_dir / "yunet.onnx"), "", (1280, 720), 0.3, 0.3, 50)
        self.face_threshold = face_threshold

    def person(self, img: np.ndarray, net=None) -> float:
        """COCO "person" 类的最高置信度（objectness × 类别分）。"""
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
        """用大模型（YOLOX-X）再认一次：小模型认不出包被里的宝宝时它多半认得出（12-09 21:50 侧脸裹着：
        小模型中位 0.17，大模型 0.74；空床大模型全部 ≤ 0.01）。约 1 秒。"""
        return self.person(img, self.big) if self.big is not None else self.score(img)

    def score(self, img: np.ndarray) -> float:
        # 侧脸、盖着被子时人体分偏低，这时清晰的人脸可以补上
        if self.face_score(img) >= self.face_threshold:
            return 1.0
        return self.person(img)


@dataclass
class PresenceTracker:
    """对最近 window 次打分取平均，带滞回，避免一帧误判来回跳。"""

    window: int = 3
    enter: float = 0.5
    leave: float = 0.3

    state: str | None = None   # 攒够一次打分之前未知
    level: float = 0.0
    _scores: deque = field(default_factory=deque)

    def update(self, score: float, can_leave=True) -> str | None:
        """喂入一次打分；状态变化时返回新状态，否则返回 None。

        can_leave=False 时不会从"在床"变成"空床"：宝宝自己出不了婴儿床，
        床里没变样（见 CribChange）时分数掉下去，是模型没认出来，不是人走了。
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
            new = ABSENT   # can_leave 可以是函数：只有真要判成空床时才调用（大模型确认比较慢）
        if new != self.state:
            self.state = new
            return new
        return None

    def force(self, state: str) -> None:
        """手动开关覆盖：直接设定状态，并把历史填成对应分数。"""
        self.state = state
        fill = 1.0 if state == PRESENT else 0.0
        self._scores = deque([fill] * self.window)
        self.level = fill


class CribChange:
    """判断"有大人伸手进床之后，床里是不是变了样"，变了才允许判成空床。

    宝宝自己出不了婴儿床，在床检测的分数掉下去多半是模型没认出来（包被裹着、只露头顶、昏暗的暖光下）。
    只看"有没有大人伸手"也不够：大人凑过来看一眼、掖一下被子，宝宝还在床上（12-07 21:34）。
    所以：画面大面积变化时记下变化前那一帧；等画面重新安静 settle_s 秒，和它比较——
    抱走了，宝宝那一块整个变了；看一眼、掖被子，几乎没变。
    断流也按"有人伸手"处理（断流期间可能被抱走了），重连安静下来后同样比较。

    另一种情况也允许：伸手之前模型刚刚还认得出宝宝（seen_s 秒内），伸手之后分数掉下去——这是正常抱走。
    "变化前那一帧"有时已经是大人弯腰挡住宝宝的画面，比较不出来（12-07 15:51）；而看一眼/掖被子
    的那次（21:34），模型已经一个小时没认出宝宝了，不会被这条放过。
    """

    def __init__(self, roi=(0.0, 0.0, 1.0, 1.0), busy: float = 0.15, active: float = 0.03,
                 settle_s: float = 20.0, changed: float = 0.12, hold_s: float = 240.0,
                 open_s: float = 900.0, seen_s: float = 180.0, width: int = 320, pixel_delta: int = 25):
        self.roi, self.width, self.pixel_delta = roi, width, pixel_delta
        self.busy = busy            # MotionScorer 分数 >= 它，视为有大人伸手
        # 伸手之后，>= active 的小动作也算这次动静还没结束（大人慢慢弯腰、抱着宝宝站起来）
        self.active = active
        self.settle_s = settle_s    # 之后安静这么久再比较
        # 前后两帧变化像素占比 >= 它，视为床里变了样。12-07 夜里实测：大人看一眼/掖被子 1.7~3.3%，
        # 宝宝自己挣开包被 10.5%，抱走 15~49%
        self.changed = changed
        # 床里变了样之后，一直允许判成空床，直到再次认出宝宝（放下的情况）或者 open_s 秒后
        self.open_s = open_s
        # "伸手前刚认出宝宝"这条规则：动静结束后 hold_s 秒内允许（平滑窗口最多 3 分钟降下来）
        self.hold_s = hold_s
        self.seen_s = seen_s
        self.last: float | None = None      # 最近一次"变了样"的时刻
        self.last_change: float = 0.0       # 最近一次比较的结果（日志用）
        self._quiet: np.ndarray | None = None   # 最近一帧安静的画面
        self._before: np.ndarray | None = None  # 这次动静之前的画面；None 表示当前没有动静
        self._last_busy: float | None = None
        self._seen: float | None = None          # 最近一次模型认出宝宝的时刻
        self._seen_at_start: float | None = None  # 这次动静开始时的 _seen
        self._episode_start = 0.0

    def saw_baby(self, now: float, score: float, enter: float, max_motion: float) -> None:
        """每次在床检测后调用：score 是这一帧的分数，max_motion 是上次检测以来最大的画面变化。"""
        if score < enter:
            return
        self._seen = now
        # 床里变样之后又认出了宝宝、而且画面安静：是放下或者重新包了一下，不是抱走。
        # 画面不安静时多半是大人还站在床边（模型认出的是大人），不算（12-06 18:22）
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
        """丢掉正在进行的比较、从下一帧安静画面重新开始。确认宝宝刚放回床上时用：
        转回来时开始的那次比较拿的是空床，比完会"变了样"，不能当成又被抱走（12-09 23:50）。"""
        self._before = None
        self._quiet = None

    def outage(self, now: float) -> None:
        """视频流断开：当成一次有人伸手，拿断流前最后一帧做比较基准。"""
        self._start(now)
        self._last_busy = now

    def update(self, now: float, frame: np.ndarray, motion: float) -> float | None:
        """每帧调用。一次动静结束时返回前后变化占比，否则返回 None。"""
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
        """最近一次大人伸手（或断流）开始的时刻。"""
        return self._episode_start or None

    def recent(self, now: float) -> bool:
        """最近是否"伸手之后床里变了样"。"""
        return self.last is not None and now - self.last <= self.open_s

    def allows_leave(self, now: float) -> bool:
        if self.recent(now):
            return True
        return (self._last_busy is not None and now - self._last_busy <= self.hold_s
                and self._seen_at_start is not None
                and self._episode_start - self._seen_at_start <= self.seen_s)
