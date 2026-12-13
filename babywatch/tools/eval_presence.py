"""Evaluate in-cot detection against hand-labelled recording frames (re-run after moving the cot or as the baby grows).

1. Extract one frame **every 1 minute** from Frigate recordings into a directory (the smoothing window assumes
   babywatch checks once a minute; a longer interval stretches the window and skews results), named by Unix
   timestamp: <ts>.jpg
   docker compose exec -T frigate curl -s \
       "http://127.0.0.1:5000/api/nursery/recordings/<ts>/snapshot.jpg?height=720" > frames/<ts>.jpg
2. Write labels.json: {"<ts>.jpg": "P" | "A" | "X"}   P in cot, A empty cot, X skip (adult in frame, privacy mode)
3. docker compose run --rm --no-deps -v $PWD/data:/data --entrypoint python babywatch \
       tools/eval_presence.py /data/frames /data/labels.json

Prints "in-cot recall / empty-cot false positives" at several thresholds, then counts right/wrong per frame
using PresenceTracker's parameters.
"""

import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from presence import PresenceDetector, PresenceTracker  # noqa: E402


def main(frames: str, labels: str, model_dir: str = "/app/models") -> None:
    lab = json.loads(Path(labels).read_text())
    det = PresenceDetector(model_dir)
    rows = []
    for name in sorted(lab):
        img = cv2.imread(str(Path(frames) / name))
        if img is None:
            continue
        img = cv2.resize(img, (640, 360), interpolation=cv2.INTER_AREA)   # same as the substream babywatch uses
        rows.append((name, lab[name], det.score(img)))

    for th in (0.2, 0.3, 0.4, 0.5):
        tp = sum(1 for _, l, s in rows if l == "P" and s >= th)
        fp = sum(1 for _, l, s in rows if l == "A" and s >= th)
        n_p = sum(1 for _, l, _ in rows if l == "P")
        n_a = sum(1 for _, l, _ in rows if l == "A")
        print(f"单帧阈值 {th}: 在床识别率 {tp}/{n_p}  空床误报 {fp}/{n_a}")

    tracker = PresenceTracker()
    ok = bad = 0
    for name, label, score in rows:
        tracker.update(score)
        if label == "X" or tracker.state is None:
            continue
        if (tracker.state == "present") == (label == "P"):
            ok += 1
        else:
            bad += 1
            print("  判断错误:", name, "标注", label, "平滑后", round(tracker.level, 2))
    print(f"平滑后（窗口 {tracker.window}，进入 ≥{tracker.enter}，离开 <{tracker.leave}）：对 {ok}，错 {bad}")


if __name__ == "__main__":
    main(*sys.argv[1:])
