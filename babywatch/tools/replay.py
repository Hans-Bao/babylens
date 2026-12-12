"""把一段录像按 babywatch 的逻辑重放一遍，看它会怎么判断、会写入哪些睡眠。

改了参数或判断逻辑之后，用真实录像验证，而不是等宝宝下一次睡觉。

1. 把 Frigate 录像转成 2 帧/秒、640x360 的视频（和 babywatch 读的子码流一致，重放快很多）：
   ls /media/frigate/recordings/2026-12-07/09/nursery/*.mp4 | sed "s/.*/file '&'/" > list.txt
   ffmpeg -f concat -safe 0 -i list.txt -an -vf fps=2,scale=640:360 -c:v libx264 -crf 18 h09.mp4
   （录像目录按 UTC 小时分；中间断流的几分钟会被压缩掉，时间会略微提前）
2. docker compose run --rm --no-deps -v $PWD/data:/data --entrypoint python babywatch \
       tools/replay.py /data/h09.mp4@<该视频第一帧的 Unix 时间> [/data/h10.mp4@<...> ...]

输出状态变化、会写入的睡眠，以及每分钟一行的明细（在床分数、平滑后、最大画面变化）用 -v 打开。
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from detector import AWAY, MotionScorer, SleepTracker  # noqa: E402
from presence import PRESENT, CribChange, PresenceDetector, PresenceTracker  # noqa: E402

FPS = 2.0
SYD = timezone(timedelta(hours=11))


def hm(t: float) -> str:
    return datetime.fromtimestamp(t, SYD).strftime("%m-%d %H:%M:%S")


def main(args: list[str]) -> None:
    verbose = "-v" in args
    sources = [a for a in args if a != "-v"]
    det = PresenceDetector("/app/models")
    scorer, tracker = MotionScorer(), SleepTracker()
    tracker.state = AWAY
    presence, crib_change = PresenceTracker(), CribChange()
    last_presence = -1e18
    minute_motion = 0.0

    def handle(events):
        for e in events:
            if e[0] == "state":
                print(hm(now), "状态 →", e[1])
            else:
                print(hm(now), f"★ 写入睡眠 {hm(e[1])} → {hm(e[2])}（{(e[2] - e[1]) / 60:.0f} 分钟）")

    for src in sources:
        path, start = src.rsplit("@", 1)
        cap = cv2.VideoCapture(path)
        i = 0
        scorer.reset()                        # 换文件按断流重连处理，和 babywatch 一致
        crib_change.outage(float(start))
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            now = float(start) + i / FPS
            i += 1
            motion = scorer.score(frame)
            ratio = crib_change.update(now, frame, motion)
            if ratio is not None:
                print(hm(now), f"有人动过床，前后变化 {ratio:.1%}", "（变了样）" if ratio >= crib_change.changed else "")
            minute_motion = max(minute_motion, motion)
            if now - last_presence >= 60:
                last_presence = now
                score = det.score(frame)
                change = presence.update(score, can_leave=crib_change.allows_leave(now))
                crib_change.saw_baby(now, score, presence.enter, minute_motion)
                if verbose:
                    print(hm(now), f"分数 {score:.2f} 平滑 {presence.level:.2f} 最大变化 {minute_motion:.3f}",
                          presence.state, tracker.state)
                minute_motion = 0.0
                if change:
                    print(hm(now), f"在床检测 → {change}（{presence.level:.0%}）")
                    handle(tracker.set_in_crib(now, change == PRESENT))
            handle(tracker.update(now, motion))
        cap.release()


if __name__ == "__main__":
    main(sys.argv[1:])
