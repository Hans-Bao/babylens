"""用人工标注的录像帧评估在床检测（换了婴儿床位置、宝宝长大后可以重新跑一遍）。

1. 从 Frigate 录像里**每 1 分钟**取一帧到一个目录（平滑窗口按 babywatch 每分钟判断一次来算，
   间隔更大会把窗口拉长、结果偏差），文件名为 Unix 时间戳：<ts>.jpg
   docker compose exec -T frigate curl -s \
       "http://127.0.0.1:5000/api/nursery/recordings/<ts>/snapshot.jpg?height=720" > frames/<ts>.jpg
2. 写 labels.json：{"<ts>.jpg": "P" | "A" | "X"}   P 在床，A 空床，X 不算（大人入画、隐私模式）
3. docker compose run --rm --no-deps -v $PWD/data:/data --entrypoint python babywatch \
       tools/eval_presence.py /data/frames /data/labels.json

输出不同阈值下"在床识别率 / 空床误报"，再按 PresenceTracker 的参数统计每帧判断对错。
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
        img = cv2.resize(img, (640, 360), interpolation=cv2.INTER_AREA)   # 和 babywatch 用的子码流一致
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
