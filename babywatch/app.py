"""babywatch: pulls the sub-stream from Frigate/go2rtc, analyses activity in the cot region,
combines it with Frigate's cry detection to infer sleep state, publishes to MQTT (Home Assistant
discovery), and optionally writes each sleep period to Baby Buddy.

Sleep is only inferred while the baby is judged to be in the cot (presence.py); an empty cot is never
mistaken for sleep."""

from __future__ import annotations

import json
import logging
import os
import queue
import signal
import threading
import time
from datetime import datetime, timedelta, timezone

import cv2
import paho.mqtt.client as mqtt
import requests

from detector import ASLEEP, AWAY, MotionScorer, SleepTracker, parse_roi
from cry import SR, AudioTap, CryEpisodes, babycry_handle, cleanup, describe, to_wav
from diaper import ARMS, AT_CRIB, AT_TABLE, CRIB, GLANCE, STAY, TABLE, ChangeDetector, TableVisit, VisitRecorder, Whereabouts
from ptz import Ptz
from presence import ABSENT, PRESENT, CribChange, PresenceDetector, PresenceTracker

log = logging.getLogger("babywatch")

STREAM_URL = os.environ.get("STREAM_URL", "rtsp://frigate:8554/nursery_sub")
SAMPLE_INTERVAL = float(os.environ.get("SAMPLE_INTERVAL", "0.5"))
CRIB_ROI = parse_roi(os.environ.get("CRIB_ROI", "0,0,1,1"))
# In-cot detection: how often (seconds) to check; 0 disables it and falls back to "always in the cot"
PRESENCE_INTERVAL = float(os.environ.get("PRESENCE_INTERVAL", "60"))
MODEL_DIR = os.environ.get("MODEL_DIR", "/app/models")

MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
FRIGATE_CAMERA = os.environ.get("FRIGATE_CAMERA", "nursery")

BABYBUDDY_URL = os.environ.get("BABYBUDDY_URL", "http://babybuddy:8000").rstrip("/")
BABYBUDDY_API_KEY = os.environ.get("BABYBUDDY_API_KEY", "")
# When off, only publish state; do not write sleep records to Baby Buddy
LOG_SLEEP = os.environ.get("BABYWATCH_LOG_SLEEP", "1").lower() not in ("0", "false", "no", "off", "")
BABYBUDDY_CHILD_ID = int(os.environ.get("BABYBUDDY_CHILD_ID", "1"))

# After the baby is lifted out of the cot, turn the camera to the changing table for a few minutes
# (see diaper.py). Preset names match those saved in the Tapo app
TABLE_VISIT = os.environ.get("TABLE_VISIT", "0").lower() in ("1", "true", "yes", "on")
PRESET_CRIB = os.environ.get("PRESET_CRIB", "婴儿床")
PRESET_TABLE = os.environ.get("PRESET_TABLE", "尿布台")
VISIT_DIR = os.environ.get("VISIT_DIR", "/data/table")
# Read the camera's current heading (ONVIF) to detect manual turns to the changing table / back to the cot.
# Skipped if no credentials are configured
CAMERA_HOST = os.environ.get("CAMERA_HOST", "")
ONVIF_PORT = int(os.environ.get("ONVIF_PORT", "2020"))
CAMERA_USER = os.environ.get("CAMERA_USER", "")
CAMERA_PASSWORD = os.environ.get("CAMERA_PASSWORD", "")
# Changing-mat region in the changing-table view (x,y,w,h as fractions of the frame). Only motion on the mat
# counts; people walking past or holding up a phone do not
TABLE_ROI = parse_roi(os.environ.get("TABLE_ROI", "0.38,0.2,0.4,0.8"))
# The strip of cot visible on the left of the changing-table view: large changes here when an adult leans in
# to put the baby down → turn back to the cot to confirm
TABLE_CRIB_ROI = parse_roi(os.environ.get("TABLE_CRIB_ROI", "0,0,0.25,1"))
# Write nappy changes seen at the changing table to Baby Buddy (when off, only log them)
LOG_DIAPER = os.environ.get("BABYWATCH_LOG_DIAPER", "1").lower() not in ("0", "false", "no", "off", "")
DIAPER_NOTE = "babywatch 自动记录（尿布台摄像头）：画面看不出大小便，默认记小便，可在记录页改"
# Crying (see cry.py): when Frigate hears crying, babycry confirms the audio and suggests likely causes;
# a note is logged when the episode ends
LOG_CRY = os.environ.get("BABYWATCH_LOG_CRY", "1").lower() not in ("0", "false", "no", "off", "")
# Audio only: go2rtc's ?audio forwards just the audio track (Tapo is PCMA 8 kHz), without pulling 2.8K video
AUDIO_URL = os.environ.get("AUDIO_URL", "rtsp://frigate:8554/nursery?audio")
CRY_DIR = os.environ.get("CRY_DIR", "/data/cry")   # analysed clips (kept 14 days for review)
CRY_TAG = "哭闹"
# With no adult reach-in seen, this many consecutive large-model scores < 0.05 mean an empty cot
EMPTY_STREAK = int(os.environ.get("EMPTY_STREAK", "5"))
# If the camera is off every preset for this long, turn it back to the cot (0 = never)
OFF_PRESET_RETURN_S = float(os.environ.get("OFF_PRESET_RETURN_S", "300")) or float("inf")
CRY_NOTE_MARK = "babywatch 哭声"   # quicklog uses this to identify cry notes; "cry N s" is for stats

T_STATUS = "babywatch/status"
T_STATE = "babywatch/state"
T_ACTIVITY = "babywatch/activity"
T_IN_CRIB_SET = "babywatch/in_crib/set"
T_IN_CRIB_STATE = "babywatch/in_crib/state"
T_PRESENCE = "babywatch/presence"
T_CRYING = f"frigate/{FRIGATE_CAMERA}/audio/crying"
T_PTZ = f"frigate/{FRIGATE_CAMERA}/ptz"
T_TABLE_SET = "babywatch/table/set"      # ON turns to the changing table now, OFF turns back now
T_TABLE_STATE = "babywatch/table/state"
T_WHERE = "babywatch/where"   # {"where": crib|table|arms, "label": ..., "since": ISO}
T_CRY = "babywatch/cry"       # {"crying": bool, "since": ISO, "probability": 0~1, "reason": ..., "last": {...}}

DEVICE = {"identifiers": ["babywatch"], "name": "Babywatch"}
DISCOVERY = {
    "homeassistant/sensor/babywatch/state/config": {
        "name": "宝宝状态", "unique_id": "babywatch_state", "state_topic": T_STATE,
        "icon": "mdi:sleep",
    },
    "homeassistant/sensor/babywatch/activity/config": {
        "name": "婴儿床活动度", "unique_id": "babywatch_activity", "state_topic": T_ACTIVITY,
        "unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:motion-sensor",
    },
    "homeassistant/switch/babywatch/in_crib/config": {
        "name": "宝宝在床上", "unique_id": "babywatch_in_crib",
        "command_topic": T_IN_CRIB_SET, "state_topic": T_IN_CRIB_STATE,
        # Now detected from the video; toggling manually is only a temporary override, reverted on the next
        # detection change
        "icon": "mdi:cradle",
    },
    "homeassistant/sensor/babywatch/presence/config": {
        "name": "在床置信度", "unique_id": "babywatch_presence", "state_topic": T_PRESENCE,
        "unit_of_measurement": "%", "state_class": "measurement", "icon": "mdi:account-eye",
    },
    "homeassistant/sensor/babywatch/where/config": {
        "name": "宝宝在哪", "unique_id": "babywatch_where", "state_topic": T_WHERE,
        "value_template": "{{ value_json.label }}", "json_attributes_topic": T_WHERE, "icon": "mdi:baby-face-outline",
    },
    "homeassistant/binary_sensor/babywatch/cry/config": {
        "name": "宝宝在哭", "unique_id": "babywatch_cry", "state_topic": T_CRY,
        "value_template": "{{ 'ON' if value_json.crying else 'OFF' }}", "json_attributes_topic": T_CRY,
        "icon": "mdi:emoticon-cry-outline",
    },
    "homeassistant/switch/babywatch/table/config": {
        "name": "摄像头看尿布台", "unique_id": "babywatch_table",
        "command_topic": T_TABLE_SET, "state_topic": T_TABLE_STATE, "icon": "mdi:human-baby-changing-table",
    },
}


def frames(url: str, interval: float):
    """Yield a frame every `interval` seconds; yield None and reconnect when the stream drops."""
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    while True:
        cap = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            log.warning("无法打开视频流 %s，5 秒后重试", url)
        else:
            log.info("视频流已连接")
            last = 0.0
            # grab every frame to avoid building up latency; only decode when the sample interval is reached
            while cap.grab():
                if time.monotonic() - last >= interval:
                    ok, frame = cap.retrieve()
                    if not ok:
                        break
                    last = time.monotonic()
                    yield frame
            log.warning("视频流中断，5 秒后重连")
        cap.release()
        yield None
        time.sleep(5)


def connect_mqtt(inbox: queue.Queue) -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="babywatch")
    client.will_set(T_STATUS, "offline", retain=True)

    def on_connect(client, userdata, flags, reason_code, properties):
        log.info("MQTT 已连接: %s", reason_code)
        client.subscribe([(T_CRYING, 0), (T_IN_CRIB_SET, 0), (T_TABLE_SET, 0)])
        for topic, payload in DISCOVERY.items():
            payload = {**payload, "device": DEVICE, "availability_topic": T_STATUS}
            client.publish(topic, json.dumps(payload, ensure_ascii=False), retain=True)
        client.publish(T_STATUS, "online", retain=True)
        # Clear retained commands left by older versions, otherwise a restart would force "in cot"
        client.publish(T_IN_CRIB_SET, b"", retain=True)
        client.publish(T_TABLE_SET, b"", retain=True)
        inbox.put(("connected", ""))

    def on_message(client, userdata, msg):
        inbox.put((msg.topic, msg.payload.decode(errors="replace").strip().upper()))

    client.on_connect = on_connect
    client.on_message = on_message
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except OSError as exc:
            log.warning("MQTT 连接失败（%s），5 秒后重试", exc)
            time.sleep(5)
    client.loop_start()
    return client


def log_sleep_to_babybuddy(start: float, end: float) -> None:
    if not BABYBUDDY_API_KEY or not LOG_SLEEP:
        log.info("检测到睡眠 %.0f 分钟（自动写入已关闭，未记录）", (end - start) / 60)
        return
    body = {
        "child": BABYBUDDY_CHILD_ID,
        "start": datetime.fromtimestamp(start, timezone.utc).isoformat(),
        "end": datetime.fromtimestamp(end, timezone.utc).isoformat(),
        "notes": "babywatch 自动记录",
    }
    try:
        resp = requests.post(
            f"{BABYBUDDY_URL}/api/sleep/", json=body, timeout=10,
            headers={"Authorization": f"Token {BABYBUDDY_API_KEY}"},
        )
        if resp.status_code == 400 and "intersects" in resp.text:
            # A manual record (quicklog) already covers this period; the manual one wins
            log.info("这段睡眠已有手动记录，跳过自动写入")
            return
        resp.raise_for_status()
        log.info("已写入 Baby Buddy：睡眠 %.0f 分钟", (end - start) / 60)
    except requests.RequestException as exc:
        log.error("写入 Baby Buddy 失败: %s", exc)


def log_diaper_to_babybuddy(start: float, end: float) -> None:
    """Write a nappy change to Baby Buddy, unless one (e.g. manual) already exists within 20 minutes."""
    when = datetime.fromtimestamp(start, timezone.utc)
    if not BABYBUDDY_API_KEY or not LOG_DIAPER:
        log.info("看到换尿布 %s（自动写入已关闭，未记录）", when.astimezone().strftime("%H:%M"))
        return
    headers = {"Authorization": f"Token {BABYBUDDY_API_KEY}"}
    try:
        near = requests.get(f"{BABYBUDDY_URL}/api/changes/", headers=headers, timeout=10, params={
            "child": BABYBUDDY_CHILD_ID, "limit": 10,
            "date_min": (when - timedelta(minutes=20)).isoformat(),
            "date_max": (when + timedelta(minutes=20)).isoformat(),
        })
        near.raise_for_status()
        if near.json().get("results"):
            log.info("这次换尿布已有记录，跳过自动写入")
            return
        resp = requests.post(f"{BABYBUDDY_URL}/api/changes/", headers=headers, timeout=10, json={
            "child": BABYBUDDY_CHILD_ID, "time": when.isoformat(),
            "wet": True, "solid": False, "notes": DIAPER_NOTE,
        })
        resp.raise_for_status()
        log.info("已写入 Baby Buddy：换尿布 %s（持续 %.0f 秒）", when.astimezone().strftime("%H:%M"), end - start)
    except requests.RequestException as exc:
        log.error("写入换尿布失败: %s", exc)


FEED_NOTE = "，时长按摄像头（离床/换完尿布 → 放回婴儿床）"
BATH_MARK = "quicklog 洗澡"   # bath notes written by quicklog: time out of the cot around a bath isn't a feed
BATH_MARGIN_S = 15 * 60       # a bath logged within this margin of an out-of-cot segment claims that segment
FEED_AUTO_NOTE = "babywatch 自动记录（喂奶时间按摄像头：离床/换完尿布 → 放回婴儿床），奶量待补"
# Automatic feed logging (when off, only fill in durations for manually logged bottle feeds; no new records)
LOG_FEED = os.environ.get("BABYWATCH_LOG_FEED", "1").lower() not in ("0", "false", "no", "off", "")


def pick_segment(segments: list[tuple[float, float]], at: float | None) -> tuple[float, float]:
    """Given a bottle-feed time, pick the segment containing it (or nearest to it); otherwise the longest."""
    if at is None:
        return max(segments, key=lambda seg: seg[1] - seg[0])
    return min(segments, key=lambda seg: 0 if seg[0] <= at <= seg[1] else min(abs(at - seg[0]), abs(at - seg[1])))


def drop_bath_segments(segments: list[tuple[float, float]], baths: list[float]) -> list[tuple[float, float]]:
    """Remove out-of-cot segments that contain (or are within BATH_MARGIN_S of) a logged bath."""
    return [(s, e) for s, e in segments
            if not any(s - BATH_MARGIN_S <= b <= e + BATH_MARGIN_S for b in baths)]


def log_feed_window(segments: list[tuple[float, float]]) -> None:
    """Write feed time while out of the cot (excluding nappy changes) to Baby Buddy.

    - A bottle feed was logged manually (the quick-entry page records a single instant): pick the segment it
      falls in and fill in its start/end times
    - A feed with a duration already exists (breastfeed timer): leave it alone
    - Neither: create a bottle feed from the longest segment (amount blank); tapping an amount on the
      quick-entry page later fills it in
    """
    if not BABYBUDDY_API_KEY or not segments:
        return
    headers = {"Authorization": f"Token {BABYBUDDY_API_KEY}"}
    utc = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    hm = lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
    first, last = segments[0][0], segments[-1][1]
    try:
        resp = requests.get(f"{BABYBUDDY_URL}/api/notes/", headers=headers, timeout=10, params={
            "child": BABYBUDDY_CHILD_ID, "limit": 50,
            "date_min": utc(first - BATH_MARGIN_S), "date_max": utc(last + BATH_MARGIN_S)})
        resp.raise_for_status()
        baths = [datetime.fromisoformat(n["time"]).timestamp() for n in resp.json().get("results", [])
                 if BATH_MARK in (n.get("note") or "")]
        if baths:
            kept = drop_bath_segments(segments, baths)
            if not kept:
                log.info("这段离床时间记了洗澡，不记为喂奶")
                return
            if len(kept) < len(segments):
                log.info("离床期间有 %d 段挨着洗澡记录，不算喂奶", len(segments) - len(kept))
            segments = kept
            first, last = segments[0][0], segments[-1][1]
        resp = requests.get(f"{BABYBUDDY_URL}/api/feedings/", headers=headers, timeout=10, params={
            "child": BABYBUDDY_CHILD_ID, "limit": 50, "end_min": utc(first - 600), "start_max": utc(last)})
        resp.raise_for_status()
        rows = resp.json().get("results", [])
        instant = [f for f in rows if f.get("method") == "bottle" and f["start"] == f["end"]]
        timed = [f for f in rows if f["start"] != f["end"]]
        if timed:
            log.info("这段时间已有带时长的喂奶记录，不再记")
            return
        if len(instant) > 1:
            log.info("这段时间里有 %d 条瓶喂，不知道该补哪条，跳过", len(instant))
            return
        if instant:
            feed = instant[0]
            start, end = pick_segment(segments, datetime.fromisoformat(feed["start"]).timestamp())
            resp = requests.patch(f"{BABYBUDDY_URL}/api/feedings/{feed['id']}/", headers=headers, timeout=10, json={
                "start": utc(start), "end": utc(end), "notes": ((feed.get("notes") or "") + FEED_NOTE).lstrip("，")})
            resp.raise_for_status()
            log.info("瓶喂 %s ml 补上时间：%s → %s（%.0f 分钟）", feed.get("amount"), hm(start), hm(end), (end - start) / 60)
            return
        start, end = pick_segment(segments, None)
        if not LOG_FEED:
            log.info("喂奶 %s → %s（自动写入已关闭，未记录）", hm(start), hm(end))
            return
        last_feed = requests.get(f"{BABYBUDDY_URL}/api/feedings/", headers=headers, timeout=10,
                                 params={"child": BABYBUDDY_CHILD_ID, "limit": 1}).json().get("results", [])
        milk = (last_feed[0]["type"] if last_feed and last_feed[0].get("type") in
                ("breast milk", "formula", "fortified breast milk") else "breast milk")
        resp = requests.post(f"{BABYBUDDY_URL}/api/feedings/", headers=headers, timeout=10, json={
            "child": BABYBUDDY_CHILD_ID, "start": utc(start), "end": utc(end),
            "type": milk, "method": "bottle", "notes": FEED_AUTO_NOTE})
        if resp.status_code == 400:
            log.info("自动记录喂奶被拒（%s），跳过", resp.text[:200])
            return
        resp.raise_for_status()
        log.info("已写入 Baby Buddy：喂奶 %s → %s（%.0f 分钟，奶量待补）", hm(start), hm(end), (end - start) / 60)
    except requests.RequestException as exc:
        log.error("写入喂奶失败: %s", exc)


def care_context(now: float) -> dict:
    """Care log for babycry: time since last feed (start), time awake, time since last nappy change, age in weeks.
    Fields that cannot be fetched are omitted."""
    if not BABYBUDDY_API_KEY:
        return {}
    headers = {"Authorization": f"Token {BABYBUDDY_API_KEY}"}

    def latest(kind: str) -> dict | None:
        r = requests.get(f"{BABYBUDDY_URL}/api/{kind}/", headers=headers, timeout=5,
                         params={"child": BABYBUDDY_CHILD_ID, "limit": 1})
        r.raise_for_status()
        rows = r.json().get("results", [])
        return rows[0] if rows else None

    def mins_since(iso: str) -> float:
        return max(0.0, (now - datetime.fromisoformat(iso).timestamp()) / 60)

    ctx: dict = {}
    try:
        if feed := latest("feedings"):
            ctx["minutes_since_feed"] = round(mins_since(feed["start"]))
        if change := latest("changes"):
            ctx["minutes_since_diaper"] = round(mins_since(change["time"]))
        if (sleep := latest("sleep")) and datetime.fromisoformat(sleep["end"]).timestamp() <= now:
            ctx["minutes_awake"] = round(mins_since(sleep["end"]))
        # The single-child endpoint is keyed by slug, not id: find it by id in the list
        kids = requests.get(f"{BABYBUDDY_URL}/api/children/", headers=headers, timeout=5, params={"limit": 50}).json()
        child = next((k for k in kids.get("results", []) if k.get("id") == BABYBUDDY_CHILD_ID), {})
        if child.get("birth_date"):
            born = datetime.fromisoformat(child["birth_date"]).replace(tzinfo=timezone.utc).timestamp()
            ctx["age_weeks"] = round((now - born) / 86400 / 7, 1)
    except (requests.RequestException, KeyError, ValueError) as exc:
        log.warning("读取照护记录失败（%s），哭声原因只看声音", exc)
    return ctx


def log_cry_to_babybuddy(ep) -> None:
    """A crying episode has ended: write a note tagged CRY_TAG (crying)."""
    summary, detail = describe(ep)
    if not BABYBUDDY_API_KEY or not LOG_CRY:
        log.info("%s（自动写入已关闭，未记录）", summary)
        return
    t0 = datetime.fromtimestamp(ep.start).strftime("%H:%M")
    t1 = datetime.fromtimestamp(ep.end or ep.start).strftime("%H:%M")
    check = ("" if ep.confirmed is None else f" · babycry 哭声概率 {ep.probability:.0%}")
    best = ep.best
    reason = f" reason={best['predictions'][0]['label']}" if best and best.get("predictions") else ""
    clips = [r["_clip"] for _, r in ep.analyses if r.get("_clip")]
    ctx = next((r["_context"] for _, r in reversed(ep.analyses) if r.get("_context")), {})
    short = {"minutes_since_feed": "feed", "minutes_awake": "awake", "minutes_since_diaper": "diaper", "age_weeks": "age"}
    extra = (f" clips={','.join(clips)}" if clips else "") + \
            (" ctx=" + ",".join(f"{short[k]}:{v}" for k, v in ctx.items() if k in short) if ctx else "")
    note = f"{summary}（{t0}–{t1}）" + (f"\n{detail}" if detail else "") + \
           f"\n{CRY_NOTE_MARK} · cry {int(round(ep.duration))}s{reason}{extra}{check} · 原因只是参考，不是诊断"
    try:
        resp = requests.post(f"{BABYBUDDY_URL}/api/notes/", timeout=10,
                             headers={"Authorization": f"Token {BABYBUDDY_API_KEY}"},
                             json={"child": BABYBUDDY_CHILD_ID, "note": note, "tags": [CRY_TAG],
                                   "time": datetime.fromtimestamp(ep.start, timezone.utc).isoformat()})
        resp.raise_for_status()
        log.info("已写入 Baby Buddy：%s（%s–%s）", summary, t0, t1)
    except requests.RequestException as exc:
        log.error("写入哭声记录失败: %s", exc)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    inbox: queue.Queue = queue.Queue()
    client = connect_mqtt(inbox)
    scorer = MotionScorer(roi=CRIB_ROI)
    tracker = SleepTracker()
    crying = False
    last_activity_pub = 0.0
    last_sleep_save = 0.0

    detector = None
    if PRESENCE_INTERVAL > 0:
        try:
            detector = PresenceDetector(MODEL_DIR)
            tracker.state = AWAY      # don't infer sleep until presence in the cot is confirmed
            log.info("在床检测已启用，每 %.0f 秒判断一次", PRESENCE_INTERVAL)
        except cv2.error as exc:
            log.error("加载在床检测模型失败（%s），退回到始终视为在床上", exc)
    presence = PresenceTracker()
    crib_change = CribChange(roi=CRIB_ROI)
    max_motion = 0.0   # largest frame change since the last presence check
    empty_streak = 0   # consecutive near-zero large-model scores (see can_leave)
    last_presence = 0.0

    visit = TableVisit()
    table_motion = MotionScorer(roi=TABLE_ROI)
    edge_motion = MotionScorer(roi=TABLE_CRIB_ROI)   # the strip of cot visible on the left of the changing-table view
    recorder = VisitRecorder(VISIT_DIR)
    change_det = ChangeDetector()
    if TABLE_VISIT:
        log.info("尿布台查看已启用：宝宝不在婴儿床时摄像头对着「%s」，放回床上时转回「%s」", PRESET_TABLE, PRESET_CRIB)

    # ---- Crying (cry.py)
    tap = None
    if babycry_handle is not None:
        tap = AudioTap(AUDIO_URL)
        tap.start()
        log.info("哭声确认已启用（babycry）：Frigate 听到哭声时分析声音、结合照护记录给出可能原因")
    else:
        log.info("没装 babycry：哭声只按 Frigate 的检测记录，不做确认和原因")
    cries = CryEpisodes()
    cry_busy = threading.Event()

    def publish_cry() -> None:
        ep = cries.current
        payload: dict = {"crying": cries.active,
                         "since": datetime.fromtimestamp(ep.start).astimezone().isoformat(timespec="seconds")
                         if cries.active else None}
        best = ep.best if ep else None
        if best:
            payload.update(probability=best.get("cry_probability"), reason=best["predictions"][0]["title"],
                           confidence=best.get("confidence"), context_reasons=best.get("context_reasons") or [])
        client.publish(T_CRY, json.dumps(payload, ensure_ascii=False), retain=True)

    def analyze_cry(at: float) -> None:
        """Background thread: send the last 6 s of audio to babycry and hand the result back to the main loop."""
        try:
            x = tap.clip(6)
            if x is None:
                result = {"status": "error", "error": "音频流没有数据"}
            else:
                ctx = care_context(at)
                result = babycry_handle({"audio": to_wav(x), "context": ctx, "top_k": 3})
                os.makedirs(CRY_DIR, exist_ok=True)
                name = datetime.fromtimestamp(at).strftime("%Y%m%d-%H%M%S")
                with open(os.path.join(CRY_DIR, f"{name}.wav"), "wb") as f:
                    f.write(to_wav(x))
                # Record the clip name and the care log at the time: when parents correct the cause in quicklog,
                # these form training data
                result = {**result, "_clip": name, "_context": ctx}
            inbox.put(("cry_result", (at, result)))
        except Exception as exc:  # noqa: BLE001  a failed analysis must not take down the main loop
            log.error("哭声分析失败：%s", exc)
            inbox.put(("cry_result", (at, {"status": "error", "error": str(exc)})))

    def cry_tick(now: float) -> None:
        if tap is not None and not cry_busy.is_set() and cries.analysis_due(now):
            cry_busy.set()
            threading.Thread(target=analyze_cry, args=(now,), daemon=True).start()
        ep = cries.pop_finished(now)
        if ep is None:
            return
        publish_cry()
        cleanup(CRY_DIR)
        if ep.confirmed is False:
            log.info("Frigate 听到 %.0f 秒哭声，但 babycry 没确认是宝宝在哭（最高 %.0f%%），不记录",
                     ep.duration, ep.probability * 100)
            return
        threading.Thread(target=log_cry_to_babybuddy, args=(ep,), daemon=True).start()

    def ptz(preset: str) -> None:
        client.publish(T_PTZ, f"preset_{preset}")
        client.publish(T_TABLE_STATE, "ON" if preset == PRESET_TABLE else "OFF", retain=True)

    visited = False   # visited the changing table since the baby was last in the cot? (reset on put-down)
    wake_hint_until = 0.0      # still asleep past this time → it was just tucking in; sleep continues
    # Confirmation after turning back from the changing table to the cot:
    #   "glanced": back from a quick look after a pick-up; check whether the baby is actually still in the cot
    #              (tucking in); if not → go back and wait at the changing table
    #   "putdown": while waiting, motion at the cot edge / timeout / manual turn back; check whether the baby
    #              was put back in the cot
    check_mode: str | None = None
    check_until = 0.0
    last_check = 0.0
    check_scores: list[float] = []   # large-model scores during this confirmation
    putdown_changed = False          # during put-down confirmation, the cot looks different from when empty
    confirmed_at = 0.0               # last time the baby was confirmed in the cot; no "picked up" within 60 s after

    def go_table(now: float, why: str, mode: str = GLANCE) -> None:
        nonlocal visited
        visited = True
        if visit.start(now, mode, out_since=where.since or now):
            change_det.reset()
            visit.arrived = 0.0
            log.info("转到尿布台%s（%s）", "看看" if mode == GLANCE else "守着", why)
            ptz(PRESET_TABLE)

    def log_change(found: tuple[float, float]) -> None:
        if where.where == TABLE:
            where.off_table(found[1])
            publish_where()
        log_diaper_to_babybuddy(*found)

    def go_crib(now: float, why: str) -> None:
        log.info("转回婴儿床（%s；在尿布台 %.0f 秒）", why, now - visit.arrived if visit.arrived else 0)
        found = change_det.flush()
        if where.where == TABLE:
            where.off_table(found[1] if found else now)
            publish_where()
        recorder.end({"start": visit.started, "arrived": visit.arrived, "end": now, "why": why,
                      "mode": visit.mode, "max_motion": round(visit.max_motion, 4),
                      "busy_samples": visit.busy_samples, "max_person": round(change_det.max_score, 3),
                      "change": found})
        ptz(PRESET_CRIB)
        if found:
            log_diaper_to_babybuddy(*found)

    if TABLE_VISIT:
        ptz(PRESET_CRIB)   # on startup, make sure the camera faces the cot

    camera = None
    if TABLE_VISIT and CAMERA_USER and CAMERA_HOST:
        try:
            camera = Ptz(CAMERA_HOST, ONVIF_PORT, CAMERA_USER, CAMERA_PASSWORD)
            log.info("摄像头预置位：%s", camera.load_presets())
        except Exception as exc:   # noqa: BLE001  failing to read the heading does not affect anything else
            log.warning("读不到摄像头朝向（%s），手动转动将无法识别", exc)
            camera = None
    last_cam_check = 0.0
    cam_elsewhere = False   # camera was manually turned somewhere other than a preset
    off_preset_since = None   # when the camera left all presets (after OFF_PRESET_RETURN_S it turns back to the cot)

    where = Whereabouts()
    where_file = os.path.join(os.path.dirname(VISIT_DIR), "where.json")

    def publish_where() -> None:
        payload = json.dumps(where.payload(), ensure_ascii=False)
        client.publish(T_WHERE, payload, retain=True)
        try:
            with open(where_file, "w") as f:      # the quick-entry page reads this file to show status
                f.write(payload)
        except OSError:
            pass
        log.info("宝宝在：%s", where.payload()["label"])

    def reach_in_start(now: float, fallback: float) -> float:
        """Start of the latest adult reach-in (the real pick-up / put-down time); use fallback if too long ago."""
        t = crib_change.episode_start
        return t if t and now - t <= 600 else now - fallback

    def picked_up(now: float) -> None:
        if where.picked_up(reach_in_start(now, 120)):
            publish_where()

    def put_down(now: float, at: float | None = None) -> None:
        segments = where.put_down(at if at is not None else reach_in_start(now, 60))
        publish_where()
        if segments:
            log.info("离床期间在怀里的时间：%s", "、".join(
                f"{datetime.fromtimestamp(s0).strftime('%H:%M')}–{datetime.fromtimestamp(s1).strftime('%H:%M')}"
                for s0, s1 in segments))
            log_feed_window(segments)

    def publish_in_crib() -> None:
        client.publish(T_IN_CRIB_STATE, "OFF" if tracker.state == AWAY else "ON", retain=True)

    sleep_file = os.path.join(os.path.dirname(VISIT_DIR), "sleep.json")

    def save_sleep() -> None:
        """Persist sleep state so it resumes after a restart (otherwise sleep in progress at restart is lost)."""
        try:
            with open(sleep_file, "w") as f:
                json.dump({"state": tracker.state, "sleep_start": tracker._sleep_start, "saved": time.time()}, f)
        except OSError:
            pass

    def handle(events: list[tuple]) -> None:
        for event in events:
            if event[0] == "state":
                log.info("状态 → %s", event[1])
                client.publish(T_STATE, event[1], retain=True)
                save_sleep()
            elif event[0] == "sleep":
                log_sleep_to_babybuddy(event[1], event[2])

    def confirm_in_crib(now: float, why: str, at: float | None = None) -> None:
        """Confirm the baby is in the cot: resume presence and sleep tracking; if it had been out, end that
        out-of-cot period (logging the feed)."""
        nonlocal check_mode, visited, confirmed_at
        check_mode, visited, confirmed_at = None, False, now
        crib_change.discard()
        log.info("确认宝宝在婴儿床上（%s）", why)
        presence.force(PRESENT)
        handle(tracker.set_in_crib(now, True))
        publish_in_crib()
        if where.where != CRIB:
            put_down(now, at)

    def confirm_out(now: float, why: str) -> None:
        """Confirm the baby is not in the cot: set presence to absent (otherwise an empty cot would keep counting
        as occupied because no reach-in was seen)."""
        log.info("确认宝宝不在婴儿床（%s）", why)
        presence.force(ABSENT)
        handle(tracker.set_in_crib(now, False))
        publish_in_crib()

    # State before restart (where.json): in cot → start as in cot (the "baby can't leave the cot alone"
    # safeguard applies immediately; otherwise a swaddled baby at night may be judged an empty cot on the first
    # check, 12-09 20:23); out of cot → keep waiting at the changing table
    restored_out = False
    try:
        with open(where_file) as f:
            saved = json.load(f)
        since = datetime.fromisoformat(saved["since"]).timestamp() if saved.get("since") else None
        if saved.get("where") == CRIB and (since is None or time.time() - since < 24 * 3600):
            where.restore(CRIB, since)
            presence.force(PRESENT)
            tracker.set_in_crib(time.time(), True)
            try:
                with open(sleep_file) as f:
                    slept = json.load(f)
                if (slept.get("state") == ASLEEP and slept.get("sleep_start")
                        and time.time() - slept.get("saved", 0) < 600):
                    tracker.state, tracker._sleep_start = ASLEEP, slept["sleep_start"]
            except (OSError, ValueError):
                pass
            log.info("按重启前的状态：宝宝在婴儿床（%s）", tracker.state)
        elif saved.get("where") in (ARMS, TABLE) and since and time.time() - since < visit.max_out_s:
            where.restore(saved["where"], since)
            presence.force(ABSENT)
            restored_out = True
            log.info("按重启前的状态：宝宝 %s 起不在婴儿床", datetime.fromtimestamp(since).strftime("%H:%M"))
    except (OSError, ValueError, KeyError):
        pass

    def flush_cry() -> None:
        """On stop (docker stop / redeploy), log the crying episode in progress or awaiting merge right away,
        otherwise it is lost (12-13 06:31)."""
        ep = cries.current
        if ep is None:
            return
        cries.current = None
        if ep.closed_at is None:
            ep.end = max(ep.start + 1, time.time())
        if ep.confirmed is False:
            return
        log.info("停止前记下进行中的哭闹")
        log_cry_to_babybuddy(ep)

    def on_sigterm(signum, frame_):
        # In the container python is PID 1 and ignores SIGTERM by default: docker stop waits 10 s then kills it,
        # leaving no time to do anything
        log.info("收到停止信号")
        try:
            flush_cry()
            save_sleep()
            client.publish(T_STATUS, "offline", retain=True)
        finally:
            raise SystemExit(0)

    signal.signal(signal.SIGTERM, on_sigterm)

    for frame in frames(STREAM_URL, SAMPLE_INTERVAL):

        now = time.time()
        if restored_out:
            restored_out = False
            if TABLE_VISIT:
                go_table(now, "重启前宝宝就不在婴儿床", STAY)

        while not inbox.empty():
            topic, payload = inbox.get()
            if topic == T_CRYING:
                was = cries.active
                crying = payload == "ON"
                cries.frigate(now, crying)
                if cries.active != was:
                    log.info("哭声：%s", "Frigate 听到宝宝在哭" if cries.active else "停了")
                    publish_cry()
            elif topic == "cry_result":
                at, result = payload
                cry_busy.clear()
                cries.add_analysis(at, result)
                if result.get("status") == "error":
                    log.warning("babycry 分析出错：%s", result.get("error"))
                else:
                    top = (result.get("predictions") or [{}])[0].get("title", "—")
                    log.info("babycry：哭声概率 %.0f%%，%s，可能：%s", (result.get("cry_probability") or 0) * 100,
                             "是哭声" if result.get("is_crying") else "不像哭声", top)
                    publish_cry()
            elif topic == T_IN_CRIB_SET and payload in ("ON", "OFF"):
                log.info("手动设置在床：%s", payload)
                put_down(now) if payload == "ON" else picked_up(now)
                presence.force(PRESENT if payload == "ON" else ABSENT)
                handle(tracker.set_in_crib(now, payload == "ON"))
                publish_in_crib()
            elif topic == T_TABLE_SET and payload == "ON":
                go_table(now, "手动", STAY)
            elif topic == T_TABLE_SET and payload == "OFF" and visit.stop(now):
                go_crib(now, "手动")
            elif topic == "connected":
                client.publish(T_STATE, tracker.state, retain=True)
                publish_in_crib()

        cry_tick(now)

        if frame is None:
            scorer.reset()  # don't compare against stale frames after a stream drop
            table_motion.reset()
            edge_motion.reset()
            crib_change.outage(now)
            continue

        # Poll the camera heading every 5 s to detect manual turns in the Tapo app (not while babywatch is turning it)
        if camera and visit.state in (AT_CRIB, AT_TABLE) and now - last_cam_check >= 5:
            last_cam_check = now
            try:
                cam = camera.where()
            except Exception:   # noqa: BLE001
                cam = PRESET_CRIB if visit.state == AT_CRIB else PRESET_TABLE
            # Off every preset for too long (turned in the app and not turned back, or knocked): return to the cot.
            # If the baby isn't actually in the cot, it will confirm the empty cot as usual and go back to wait at
            # the changing table
            if cam is None:
                off_preset_since = off_preset_since or now
                if now - off_preset_since >= OFF_PRESET_RETURN_S:
                    log.info("摄像头离开预置位已 %.0f 分钟，自动转回「%s」", (now - off_preset_since) / 60, PRESET_CRIB)
                    ptz(PRESET_CRIB)
                    off_preset_since = now     # if the turn failed, retry in 5 minutes
            else:
                off_preset_since = None
            if visit.state == AT_CRIB and cam == PRESET_TABLE:
                log.info("发现摄像头被手动转到了尿布台，开始看换尿布")
                if presence.state == PRESENT:
                    picked_up(now)
                visited = True
                check_mode = None
                visit.arrive(now, out_since=where.since or now)
                table_motion.reset()
                edge_motion.reset()
                change_det.reset()
                recorder.begin(now)
                client.publish(T_TABLE_STATE, "ON", retain=True)
                cam_elsewhere = False
            elif visit.state == AT_TABLE and cam == PRESET_CRIB:
                log.info("发现摄像头被手动转回了婴儿床")
                visit.stop(now)
                go_crib(now, "手动转回")
            elif visit.state == AT_CRIB and cam is None and not cam_elsewhere:
                cam_elsewhere = True
                log.info("摄像头被转到了别处，暂停婴儿床判断")
            elif visit.state == AT_CRIB and cam == PRESET_CRIB and cam_elsewhere:
                cam_elsewhere = False
                scorer.reset()
                crib_change.outage(now)
                log.info("摄像头转回了婴儿床")
        if cam_elsewhere:
            continue

        if visit.away:
            # Camera not facing the cot: watch only the changing table; all cot logic is paused
            at_table = visit.state == AT_TABLE
            event = visit.update(now, table_motion.score(frame) if at_table else 0.0,
                                 edge_motion.score(frame) if at_table else 0.0)
            if visit.state == AT_TABLE:
                recorder.frame(now, frame)
                if detector and change_det.due(now):
                    change_det.add(now, detector.person(frame))
                    run = change_det.current()
                    visit.changing = run is not None
                    if run and run[1] - run[0] >= 30 and where.where != TABLE:
                        where.on_table(run[0])
                        publish_where()
                    done = change_det.pop_finished()
                    if done:
                        log_change(done)            # while waiting, log each completed change
                    elif not run and where.where == TABLE:
                        where.off_table(now)
                        publish_where()
            if event == "arrived":
                table_motion.reset()
                edge_motion.reset()
                change_det.reset()
                recorder.begin(now)
            elif event == "return":
                why = {"glanced": "看完了", "crib": "婴儿床那边有人在放宝宝", "timeout": "离床超过 1.5 小时",
                       "peek": "定时回去看一眼"}
                go_crib(now, why.get(visit.reason, visit.reason))
            elif event == "back":
                # Treat coming back like a stream drop: compare against the last quiet cot frame before leaving
                scorer.reset()
                crib_change.outage(now)
                check_mode = "glanced" if visit.reason == "glanced" else "putdown"
                check_until = now + (30 if check_mode == "glanced" or visit.reason == "peek" else 180)
                check_scores = []
                putdown_changed = False
                log.info("已回到婴儿床")
            continue

        motion = scorer.score(frame)
        max_motion = max(max_motion, motion)

        # Just turned back from the changing table: when the frame is quiet, use the large model to check for the baby
        if check_mode and detector and now - last_check >= 5 and motion < 0.03:
            last_check = now
            score = detector.verify(frame)
            check_scores.append(score)
            if check_mode == "glanced" and score >= 0.5:
                # 12-09 20:15 a big blanket was laid over, 21:47 re-swaddled: >30% cot change was taken as a pick-up,
                # but the baby was in the cot
                if where.still_in_crib(now):
                    publish_where()
                confirm_in_crib(now, f"转回来认出宝宝就在床上（{score:.2f}），刚才不是抱走")
            elif check_mode == "putdown" and (score >= 0.5 or (putdown_changed and score >= 0.3)):
                confirm_in_crib(now, f"认出了宝宝（{score:.2f}）", visit.edge_at if visit.reason == "crib" else None)
        if check_mode and now >= check_until:
            mode, check_mode = check_mode, None
            scores, check_scores = check_scores, []
            out_long = visit.out_since and now - visit.out_since >= visit.max_out_s
            if mode == "glanced":
                # Only declare absent when clearly empty (at least 3 checks, large model all < 0.1); if unsure,
                # assume in the cot. Better to miss a nappy change than leave a sleeping baby unwatched
                # (12-09 21:50: swaddled, face turned sideways, judged absent)
                if len(scores) >= 3 and max(scores) < 0.1:
                    confirm_out(now, f"转回来看清床是空的（大模型最高 {max(scores):.2f}）")
                    go_table(now, "宝宝不在床上，回尿布台守着", STAY)
                    continue
                if where.still_in_crib(now):
                    publish_where()
                confirm_in_crib(now, f"转回来拿不准（{len(scores)} 次，最高 {max(scores, default=0):.2f}），按在床上算")
            clearly_empty = len(scores) >= 3 and max(scores) < 0.15
            if putdown_changed and not clearly_empty:
                # Cot changed and the large model is unsure: assume put back; better a wrong log than an unwatched
                # sleeping baby
                confirm_in_crib(now, f"床里变了样、拿不准（最高 {max(scores, default=0):.2f}），按放回来算",
                                visit.edge_at if visit.reason == "crib" else None)
            elif visit.reason in ("crib", "peek") and not out_long:
                if visit.reason == "crib":
                    log.info("婴儿床那边有动静，但宝宝没放回床上（%s）", "床里只是铺了被子" if putdown_changed else "床里没变")
                go_table(now, "回尿布台继续守着", STAY)
                continue

        change_ratio = crib_change.update(now, frame, motion)
        if change_ratio is not None:
            log.info("有人动过床，前后画面变化 %.1f%%%s", change_ratio * 100,
                     "（床里变了样）" if change_ratio >= crib_change.changed else "")
            big = change_ratio >= crib_change.changed
            if big and check_mode == "glanced":
                # Cot changed during a glance: the baby was put back (or never taken), either way in the cot
                if where.still_in_crib(now):
                    publish_where()
                confirm_in_crib(now, "转回来床里和离开时不一样了")
            elif big and check_mode == "putdown":
                # Changed versus the empty cot at departure: maybe put back, maybe just bed-making
                # (12-09 22:59 a blanket was spread out, 16% change). Let the large model check: confirm only if
                # it sees the baby; consistently empty means bed-making; still unsure at timeout → in the cot
                putdown_changed = True
                log.info("床里比空床时变了 %.0f%%，再确认是不是放了宝宝", change_ratio * 100)
            elif TABLE_VISIT and big and presence.state == PRESENT and not check_mode and now - confirmed_at > 60:
                # Big cot change while the baby is in = picked up, most likely for a nappy change. Put-downs
                # don't trigger this since the cot was empty before.
                # First let the large model check the changed frame (quiet for 20 s): if it still sees the baby,
                # it was tucking in / re-swaddling, so don't turn
                # (12-10 03:07 re-swaddled a minute after put-down, 39% change, turned away for 3 minutes for nothing)
                big_score = detector.verify(frame) if detector else 0.0
                if big_score >= 0.5:
                    log.info("床里变了 %.0f%%，但大模型认出宝宝还在床上（%.2f），不转", change_ratio * 100, big_score)
                    handle(tracker.update(now, motion, crying))
                    continue
                picked_up(now)
                if tracker.state == ASLEEP:
                    tracker.wake_hint = reach_in_start(now, 60)
                    wake_hint_until = now + 600
                go_table(now, f"床里变化 {change_ratio:.0%}，宝宝可能被抱出来了")
                continue

        if detector and now - last_presence >= PRESENCE_INTERVAL:
            last_presence = now
            score = detector.score(frame)
            if presence.state is None and score < presence.enter:
                score = max(score, detector.verify(frame))   # just started: small model missed it, ask the large one

            def can_leave() -> bool:
                """About to judge the cot empty: require an adult reach-in, and the large model must also not
                see the baby (the small model often misses swaddled babies).

                Fallback: no reach-in seen (turning on the light changes the whole frame and is ignored as a
                lighting change; that is how 12-13 00:36 was missed), but the large model scores near 0 for
                EMPTY_STREAK consecutive checks → also empty. With the baby in the cot the large model's lowest
                was 0.49 (12-13 night, IR, swaddled); empty cot is 0.00–0.02, so 5 in a row < 0.05 is safe.
                """
                nonlocal empty_streak
                big = detector.verify(frame)
                empty_streak = empty_streak + 1 if big < 0.05 else 0
                if big >= 0.3:
                    log.info("小模型认不出，大模型认出宝宝还在床上（%.2f），不判空床", big)
                    return False
                if crib_change.allows_leave(now):
                    return True
                if empty_streak >= EMPTY_STREAK:
                    log.info("没看到有人伸手，但大模型连续 %d 次认不出宝宝（%.2f），按空床算", empty_streak, big)
                    return True
                return False

            before = presence.state
            change = presence.update(score, can_leave=can_leave)
            crib_change.saw_baby(now, score, presence.enter, max_motion)
            max_motion = 0.0
            client.publish(T_PRESENCE, round(presence.level * 100))
            if change:
                log.info("在床检测 → %s（置信度 %.0f%%）", change, presence.level * 100)
                handle(tracker.set_in_crib(now, change == PRESENT))
                publish_in_crib()
                if change == PRESENT:
                    visited, check_mode = False, None
                    put_down(now)
                elif before == PRESENT:
                    picked_up(now)
                elif where.where is None:
                    where.unknown_absent(now)
                    publish_where()
                # Fallback: the cot change wasn't detected (the adult was already blocking the baby when lifting);
                # once judged empty, go straight to wait at the changing table
                if TABLE_VISIT and change == ABSENT and before == PRESENT and not visited:
                    go_table(now, "判断宝宝已不在床上", STAY)
                    continue

        if tracker.wake_hint is not None and now > wake_hint_until:
            tracker.wake_hint = None
        handle(tracker.update(now, motion, crying))

        if now - last_activity_pub >= 5:
            client.publish(T_ACTIVITY, round(tracker.activity * 100))
            last_activity_pub = now
        if now - last_sleep_save >= 60:
            # Save every minute: a restart only accepts saves under 10 minutes old, so saving only on state change
            # would lose a long sleep across a restart (12-13 06:04)
            save_sleep()
            last_sleep_save = now


if __name__ == "__main__":
    main()
