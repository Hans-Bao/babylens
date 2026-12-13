"""Replay a recording through babywatch's logic to see how it judges and which sleeps it would write.

After changing parameters or logic, validate on real recordings instead of waiting for the baby's next sleep.

1. Convert Frigate recordings to 2 fps, 640x360 video (same as the substream babywatch reads; replays much faster):
   ls /media/frigate/recordings/2026-12-07/09/nursery/*.mp4 | sed "s/.*/file '&'/" > list.txt
   ffmpeg -f concat -safe 0 -i list.txt -an -vf fps=2,scale=640:360 -c:v libx264 -crf 18 h09.mp4
   (recording directories are per UTC hour; minutes lost to stream outages get squeezed out, so times run
   slightly early)
2. docker compose run --rm --no-deps -v $PWD/data:/data --entrypoint python babywatch \
       tools/replay.py /data/h09.mp4@<Unix time of the video's first frame> [/data/h10.mp4@<...> ...]

Prints state changes and the sleeps that would be written; -v adds a per-minute line (in-cot score, smoothed,
max image change).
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
        scorer.reset()                        # a new file is treated as a stream reconnect, as in babywatch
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
