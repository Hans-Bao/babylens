"""quicklog: a phone quick-log page for Baby Buddy.

The browser only talks to this service; the Baby Buddy API key stays on the server.
All records still go into Baby Buddy, so its reports and dashboards keep working.
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import json
import os
import re
import shutil
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import guide
import records as rec_fmt

BB_URL = os.environ.get("BABYBUDDY_URL", "http://babybuddy:8000").rstrip("/")
BB_KEY = os.environ.get("BABYBUDDY_API_KEY", "")
CHILD_ID = int(os.environ.get("BABYBUDDY_CHILD_ID", "1"))
PIN = os.environ.get("QUICKLOG_PIN", "")
TZ = ZoneInfo(os.environ.get("TZ") or "Australia/Sydney")

PREFIX = "quicklog:"          # every timer created by this page starts with this
FEED_TIMER = PREFIX + "feed"  # names look like quicklog:feed:left,right
SLEEP_TIMER = PREFIX + "sleep"
SIDE_ZH = {"left": "左", "right": "右"}
KINDS = {"feedings", "changes", "sleep", "pumping", "notes"}
COLORS = {"black", "brown", "gray", "green", "orange", "red", "white", "yellow"}
MILKS = {"breast milk", "formula", "fortified breast milk"}
AUTO_TAG = "尿布台摄像头"   # babywatch puts these words in the notes of nappy changes it logs automatically
AUTO_MERGE_MIN = 20
FEED_AUTO_TAG = "babywatch 自动记录（喂奶"   # start of the notes on feeds babywatch logs automatically
FEED_CONFIRMED = "babywatch 自动记录（喂奶时间按摄像头），quicklog 补了奶量"
FEED_PENDING = "quicklog 瓶喂，奶量待补"   # tapped "no amount" first; amount filled in after the feed
CRY_MARK = "babywatch 哭声"   # crying-episode notes written by babywatch (see babywatch/cry.py);
                              # the last line carries "cry 200s reason=hungry"
CRY_LABELS = ["hungry", "burping", "belly_pain", "discomfort", "tired", "diaper", "other", "not_crying"]
# Old notes have no reason=; infer it from babycry's Chinese title (e.g. "maybe: hungry")
CRY_TITLE_PREFIX = {"饿了": "hungry", "胀气": "burping", "肚子": "belly_pain", "不舒服": "discomfort", "困了": "tired"}
BATH_MARK = rec_fmt.BATH_MARK   # bath notes written by this page (see records.py)
CRY_DATASET = Path(os.environ.get("CRY_DATASET", "/babywatch/cry_dataset"))   # parent-confirmed clips (training)
CRY_CLIPS = Path(os.environ.get("CRY_CLIPS", "/babywatch/cry"))               # clips analysed by babywatch (kept 14d)


def _field(text: str, key: str, pattern: str = r"[\w.,:-]+") -> str | None:
    m = re.search(rf"\b{key}=({pattern})", text)
    return m.group(1) if m else None


def cry_rows(notes: list[dict]) -> list[dict]:
    """Pick babywatch's crying episodes out of the notes: [{id, time, duration, reason, actual, clips, context}]."""
    out = []
    for n in notes:
        text = n.get("note") or ""
        if CRY_MARK not in text:
            continue
        m = re.search(r"\bcry (\d+)s", text)
        reason = _field(text, "reason", r"\w+")
        if not reason and (t := re.search(r"可能：(\S+)", text)):
            reason = next((v for k, v in CRY_TITLE_PREFIX.items() if t.group(1).startswith(k)), None)
        ctx = {}
        for part in (_field(text, "ctx") or "").split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                try:
                    ctx[k] = float(v)
                except ValueError:
                    pass
        out.append({"id": n["id"], "time": n["time"], "duration": int(m.group(1)) if m else 0,
                    "reason": reason, "actual": _field(text, "actual", r"\w+"),
                    "clips": [c for c in (_field(text, "clips") or "").split(",") if c], "context": ctx})
    return out

def bath_rows(notes: list[dict]) -> list[dict]:
    """Pick baths out of the notes: [{id, time}]."""
    return [{"id": n["id"], "time": n["time"]} for n in notes if BATH_MARK in (n.get("note") or "")]


STATIC = Path(__file__).parent / "static"
log = logging.getLogger("quicklog")
# Where babywatch says the baby is (cot / changing table / feeding-burping); mounted read-only in docker-compose
WHERE_FILE = Path(os.environ.get("WHERE_FILE", "/babywatch/where.json"))

# The page sends an X-Lang header telling the server which language to use for error messages (zh / en)
LANG: ContextVar[str] = ContextVar("lang", default="zh")


def tr(zh: str, en: str) -> str:
    return en if LANG.get() == "en" else zh

app = FastAPI(title="quicklog", docs_url=None, redoc_url=None)


# ---------------------------------------------------------------- infrastructure

def bb() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=BB_URL, timeout=10,
        headers={"Authorization": f"Token {BB_KEY}"},
    )


async def call(method: str, path: str, **kwargs):
    async with bb() as client:
        try:
            resp = await client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise HTTPException(502, tr(f"连不上 Baby Buddy：{exc}", f"Can't reach Baby Buddy: {exc}")) from exc
    if resp.status_code >= 400:
        raise HTTPException(resp.status_code, bb_error(resp))
    return resp.json() if resp.content else None


def bb_error(resp: httpx.Response) -> str:
    """Turn a Baby Buddy validation error into one sentence."""
    try:
        data = resp.json()
    except ValueError:
        return tr(f"Baby Buddy 返回 {resp.status_code}", f"Baby Buddy returned {resp.status_code}")
    if isinstance(data, dict):
        parts = []
        for key, val in data.items():
            msgs = val if isinstance(val, list) else [val]
            text = "；".join(str(m) for m in msgs)
            parts.append(text if key in ("non_field_errors", "detail") else f"{key}: {text}")
        return re.sub(r"<[^>]+>", "", "；".join(parts)) or str(data)
    return re.sub(r"<[^>]+>", "", str(data))


def now() -> datetime:
    return datetime.now(TZ)


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def at(minutes_ago: int) -> datetime:
    return now() - timedelta(minutes=minutes_ago)


@app.middleware("http")
async def require_pin(request: Request, call_next):
    LANG.set("en" if request.headers.get("x-lang") == "en" else "zh")
    if PIN and request.url.path.startswith("/api/") and request.url.path != "/api/config":
        given = request.headers.get("x-pin", "")
        if not hmac.compare_digest(given, PIN):
            return JSONResponse({"detail": tr("PIN 不正确", "Wrong PIN")}, status_code=401)
    return await call_next(request)


async def results(path: str, **params) -> list[dict]:
    data = await call("GET", path, params={"child": CHILD_ID, **params})
    return data.get("results", []) if isinstance(data, dict) else data


async def our_timers() -> list[dict]:
    data = await call("GET", "/api/timers/", params={"limit": 100})
    rows = data.get("results", []) if isinstance(data, dict) else data
    return [
        t for t in rows
        if (t.get("name") or "").startswith(PREFIX) and t.get("child") in (CHILD_ID, None)
    ]


async def get_timer(timer_id: int, kind: str) -> dict:
    for t in await our_timers():
        if t["id"] == timer_id and t["name"].startswith(kind):
            return t
    raise HTTPException(404, tr("计时器不存在，可能已在另一台设备上结束", "Timer not found; it may have been finished on another device"))


def feed_sides(timer: dict) -> list[str]:
    tail = timer["name"][len(FEED_TIMER):].lstrip(":")
    return [s for s in tail.split(",") if s in SIDE_ZH]


# ---------------------------------------------------------------- reading state

# ---------------------------------------------------------------- settings (region)
# The family's region decides which feeding guides and helplines the report shows. It is picked once on the
# phone page and kept on the server so every carer's phone sees the same; REGION in .env is the default.

SETTINGS_FILE = Path(os.environ.get("SETTINGS_FILE", "/data/settings.json"))
OTHER_REGION = "OTHER"   # not in regions.json: WHO guidance, no local contact numbers


def _valid_region(code: str | None) -> str | None:
    code = (code or "").strip().upper()
    return code if code in guide.regions() or code == OTHER_REGION else None


def current_region() -> str | None:
    try:
        saved = json.loads(SETTINGS_FILE.read_text()).get("region")
    except (OSError, ValueError, AttributeError):
        saved = None
    return _valid_region(saved) or _valid_region(os.environ.get("REGION"))


class Settings(BaseModel):
    region: str


@app.get("/api/settings")
async def get_settings():
    return {"region": current_region(), "regions": guide.region_list(LANG.get())}


@app.post("/api/settings")
async def set_settings(body: Settings):
    region = _valid_region(body.region)
    if not region:
        raise HTTPException(400, tr("不认识这个地区", "Unknown region"))
    try:
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if SETTINGS_FILE.exists():
            data = json.loads(SETTINGS_FILE.read_text() or "{}")
        data["region"] = region
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False))
    except (OSError, ValueError) as exc:
        raise HTTPException(500, tr(f"保存设置失败：{exc}", f"Could not save the setting: {exc}"))
    return {"region": region}


@app.get("/api/config")
async def config():
    return {"pin_required": bool(PIN)}


@app.get("/api/state")
async def state():
    t_now = now()
    day_start = t_now.replace(hour=0, minute=0, second=0, microsecond=0)
    since = t_now - timedelta(hours=24)

    # The single-child endpoint looks up by slug, so pick by id from the list here
    kids = await call("GET", "/api/children/", params={"limit": 50})
    child = next((k for k in kids["results"] if k["id"] == CHILD_ID), None)
    if not child:
        raise HTTPException(404, tr(f"Baby Buddy 里没有编号为 {CHILD_ID} 的宝宝", f"No child with id {CHILD_ID} in Baby Buddy"))
    feeds = await results("/api/feedings/", end_min=iso(since), limit=100)
    changes = await results("/api/changes/", date_min=iso(since), limit=100)
    sleeps = await results("/api/sleep/", end_min=iso(since), limit=100)
    pumps = await results("/api/pumping/", end_min=iso(since), limit=100)
    notes = await results("/api/notes/", date_min=iso(since), limit=100)
    cries, baths = cry_rows(notes), bath_rows(notes)
    last_feed = (await results("/api/feedings/", limit=1) or [None])[0]
    last_change = (await results("/api/changes/", limit=1) or [None])[0]
    last_sleep = (await results("/api/sleep/", limit=1) or [None])[0]
    timers = await our_timers()

    def today(rows, field):
        return [r for r in rows if datetime.fromisoformat(r[field]) >= day_start]

    sleep_today = sum(
        (min(datetime.fromisoformat(s["end"]), t_now)
         - max(datetime.fromisoformat(s["start"]), day_start)).total_seconds()
        for s in sleeps if datetime.fromisoformat(s["end"]) > day_start
    )

    recent = (
        [{"kind": "feedings", "id": f["id"], "time": f["end"], "start": f["start"],
          "type": f["type"], "method": f["method"], "amount": f["amount"], "notes": f.get("notes")}
         for f in feeds]
        + [{"kind": "changes", "id": c["id"], "time": c["time"], "wet": c["wet"],
            "solid": c["solid"], "color": c["color"], "notes": c.get("notes")} for c in changes]
        + [{"kind": "sleep", "id": s["id"], "time": s["end"], "start": s["start"],
            "nap": s.get("nap"), "notes": s.get("notes")} for s in sleeps]
        + [{"kind": "pumping", "id": p["id"], "time": p["end"], "start": p["start"],
            "amount": p["amount"], "notes": p.get("notes")} for p in pumps]
        + [{"kind": "notes", "id": c["id"], "time": c["time"], "cry": True,
            "duration": c["duration"], "reason": c["reason"], "actual": c["actual"]} for c in cries]
        + [{"kind": "notes", "id": b["id"], "time": b["time"], "bath": True} for b in baths]
    )
    # Baby Buddy sometimes returns UTC (…Z) and sometimes local time (+11:00); sorting as strings gets it wrong,
    # so sort by the actual time
    # The page shows feeds by start time and everything else by time, so sort on the same time or the order
    # looks wrong (19:57 above 20:07)
    recent.sort(key=lambda r: datetime.fromisoformat(r["start"] if r["kind"] == "feedings" else r["time"]),
                reverse=True)

    return {
        "now": iso(t_now),
        "child": {"name": child["first_name"], "birth_date": child["birth_date"]},
        "last": {"feeding": last_feed, "change": last_change, "sleep": last_sleep,
                 "bath": max(baths, key=lambda b: datetime.fromisoformat(b["time"]), default=None)},
        "next_side": next_side(last_feed),
        "today": {
            "feedings": len(today(feeds, "start")),
            "wet": sum(1 for c in today(changes, "time") if c["wet"]),
            "solid": sum(1 for c in today(changes, "time") if c["solid"]),
            "sleep_seconds": int(sleep_today),
            "pumps": len(today(pumps, "end")),
            "pump_ml": sum(p["amount"] or 0 for p in today(pumps, "end")),
            "cries": len(today(cries, "time")),
            "cry_seconds": sum(c["duration"] for c in today(cries, "time")),
            "baths": len(today(baths, "time")),
        },
        "timers": [
            {"id": t["id"], "kind": "feed" if t["name"].startswith(FEED_TIMER) else "sleep",
             "start": t["start"], "sides": feed_sides(t) if t["name"].startswith(FEED_TIMER) else []}
            for t in timers
        ],
        "recent": recent[:40],
        "where": read_where(),
    }


def read_where() -> dict | None:
    try:
        return json.loads(WHERE_FILE.read_text())
    except (OSError, ValueError):
        return None


def next_side(last_feed: dict | None) -> str | None:
    """Suggest which side to start on next: the opposite of the last side used last time."""
    if not last_feed:
        return None
    notes = last_feed.get("notes") or ""
    if notes.startswith("quicklog ") and notes[-1] in ("左", "右"):
        return "right" if notes[-1] == "左" else "left"
    return {"left breast": "right", "right breast": "left"}.get(last_feed.get("method"))


# ---------------------------------------------------------------- feeding

class Side(BaseModel):
    side: str = Field(pattern="^(left|right)$")


class TimerRef(BaseModel):
    timer_id: int


class SwitchSide(TimerRef, Side):
    pass


class Bottle(BaseModel):
    milk: str = "breast milk"
    amount: float = Field(0, ge=0, le=500)   # 0 = no amount: log the start time now, fill in after the feed
    minutes_ago: int = Field(0, ge=0, le=7 * 24 * 60)


@app.post("/api/feed/start")
async def feed_start(body: Side):
    if any(t["name"].startswith(FEED_TIMER) for t in await our_timers()):
        raise HTTPException(409, tr("已经有一个亲喂计时在进行中", "A breastfeeding timer is already running"))
    return await call("POST", "/api/timers/", json={"child": CHILD_ID, "name": f"{FEED_TIMER}:{body.side}"})


@app.post("/api/feed/switch")
async def feed_switch(body: SwitchSide):
    timer = await get_timer(body.timer_id, FEED_TIMER)
    sides = feed_sides(timer)
    if sides and sides[-1] == body.side:
        return timer
    name = f"{FEED_TIMER}:{','.join(sides + [body.side])}"
    return await call("PATCH", f"/api/timers/{timer['id']}/", json={"name": name})


@app.post("/api/feed/finish")
async def feed_finish(body: TimerRef):
    timer = await get_timer(body.timer_id, FEED_TIMER)
    sides = feed_sides(timer) or ["left"]
    used = set(sides)
    method = "both breasts" if len(used) > 1 else f"{sides[0]} breast"
    notes = "quicklog " + "→".join(SIDE_ZH[s] for s in sides)
    return await call("POST", "/api/feedings/", json={
        "timer": timer["id"], "type": "breast milk", "method": method, "notes": notes,
    })


@app.post("/api/feed/bottle")
async def feed_bottle(body: Bottle):
    if body.milk not in MILKS:
        raise HTTPException(400, tr("奶的类型不对", "Invalid milk type"))
    t = at(body.minutes_ago)
    # The camera (babywatch) logs "out of cot -> back in" as a bottle feed with no amount: if it falls within
    # [start - 10 min, end + 60 min], fill the amount into that one instead of adding a new one
    # (an overlapping one would be rejected anyway)
    near = await results("/api/feedings/", end_min=iso(t - timedelta(minutes=60)),
                         start_max=iso(t + timedelta(minutes=10)), limit=20)
    # Likewise, a bottle feed logged earlier with "no amount" (within 60 min) gets this amount, with its end set to now
    if body.amount:
        pending = [f for f in near if not f.get("amount") and f.get("method") == "bottle"
                   and (FEED_AUTO_TAG in (f.get("notes") or "") or FEED_PENDING in (f.get("notes") or ""))]
        if pending:
            prev = pending[0]
            patch = {"amount": body.amount, "type": body.milk}
            notes = prev.get("notes") or ""
            if FEED_AUTO_TAG in notes:
                patch["notes"] = FEED_CONFIRMED
            else:
                patch["notes"] = notes.replace(FEED_PENDING, "").lstrip("，")
                if datetime.fromisoformat(prev["start"]) == datetime.fromisoformat(prev["end"]) \
                        and t > datetime.fromisoformat(prev["end"]):
                    patch["end"] = iso(t)   # no amount (start), then amount (end) = feed length
            entry = await call("PATCH", f"/api/feedings/{prev['id']}/", json=patch)
            return {**entry, "merged": True,
                    "previous": {k: prev.get(k) for k in ("amount", "type", "notes", "end")}}
    return await call("POST", "/api/feedings/", json={
        "child": CHILD_ID, "start": iso(t), "end": iso(t),
        "type": body.milk, "method": "bottle", "amount": body.amount or None,
        "notes": "" if body.amount else FEED_PENDING,
    })


class FeedAmount(BaseModel):
    amount: float = Field(gt=0, le=500)


@app.patch("/api/feed/{entry_id}/amount")
async def feed_amount(entry_id: int, body: FeedAmount):
    """Fill in / change the amount of a bottle feed (logged by the camera, or tapped "no amount" first)."""
    prev = await call("GET", f"/api/feedings/{entry_id}/")
    notes = prev.get("notes") or ""
    notes = FEED_CONFIRMED if FEED_AUTO_TAG in notes else notes.replace(FEED_PENDING, "").lstrip("，")
    return await call("PATCH", f"/api/feedings/{entry_id}/", json={"amount": body.amount, "notes": notes})


class FeedRestore(BaseModel):
    amount: float | None = None
    type: str = "breast milk"
    notes: str = ""
    end: str | None = None


@app.post("/api/feed/{entry_id}/restore")
async def feed_restore(entry_id: int, body: FeedRestore):
    """Undo "filled into the camera record": restore the original."""
    # end is only changed when filling a "no amount" bottle feed, so restore it too on undo
    return await call("PATCH", f"/api/feedings/{entry_id}/", json=body.model_dump(exclude=set() if body.end else {"end"}))


# ---------------------------------------------------------------- pumping

class Pump(BaseModel):
    amount: float = Field(0, ge=0, le=1000)   # 0 = amount not recorded; can be filled in from the list later
    minutes_ago: int = Field(0, ge=0, le=7 * 24 * 60)


class PumpAmount(BaseModel):
    amount: float = Field(ge=0, le=1000)


@app.post("/api/pump")
async def pump(body: Pump):
    t = at(body.minutes_ago)
    return await call("POST", "/api/pumping/", json={
        "child": CHILD_ID, "start": iso(t), "end": iso(t), "amount": body.amount,
        "notes": "" if body.amount else "量未记录",
    })


@app.patch("/api/pump/{entry_id}/amount")
async def pump_amount(entry_id: int, body: PumpAmount):
    return await call("PATCH", f"/api/pumping/{entry_id}/", json={
        "amount": body.amount, "notes": "" if body.amount else "量未记录"})


# ---------------------------------------------------------------- bath

class Bath(BaseModel):
    minutes_ago: int = Field(0, ge=0, le=7 * 24 * 60)


@app.post("/api/bath")
async def bath(body: Bath | None = None):
    """Log a bath (Baby Buddy has no bath type, so it is a note tagged 洗澡). Delete with /api/entry/notes/{id}."""
    t = at(body.minutes_ago if body else 0)
    return await call("POST", "/api/notes/", json={
        "child": CHILD_ID, "time": iso(t), "note": rec_fmt.bath_note_text(), "tags": [rec_fmt.BATH_TAG]})


# ---------------------------------------------------------------- nappies

class Diaper(BaseModel):
    wet: bool = False
    solid: bool = False
    color: str = ""
    minutes_ago: int = Field(0, ge=0, le=7 * 24 * 60)


class Color(BaseModel):
    color: str


@app.post("/api/diaper")
async def diaper(body: Diaper):
    if not (body.wet or body.solid):
        raise HTTPException(400, tr("至少选小便或大便", "Choose wet or solid"))
    if body.color and body.color not in COLORS:
        raise HTTPException(400, tr("颜色不对", "Invalid colour"))
    t = at(body.minutes_ago)
    # When the camera (babywatch) sees a nappy change on the changing table it first logs a "wet"; if there is such
    # a record within 20 min, update it with the wet/solid chosen here instead of adding a duplicate.
    # Keep the camera's time (more accurate)
    near = await results("/api/changes/", date_min=iso(t - timedelta(minutes=AUTO_MERGE_MIN)),
                         date_max=iso(t + timedelta(minutes=AUTO_MERGE_MIN)), limit=20)
    auto = [c for c in near if AUTO_TAG in (c.get("notes") or "")]
    if auto:
        prev = auto[0]
        entry = await call("PATCH", f"/api/changes/{prev['id']}/", json={
            "wet": body.wet, "solid": body.solid, "color": body.color or prev.get("color") or "",
            "notes": "babywatch 自动记录（尿布台摄像头），quicklog 确认了大小便",
        })
        return {**entry, "merged": True, "previous": {k: prev.get(k) for k in ("wet", "solid", "color", "notes")}}
    return await call("POST", "/api/changes/", json={
        "child": CHILD_ID, "time": iso(t),
        "wet": body.wet, "solid": body.solid, "color": body.color,
    })


class Restore(BaseModel):
    wet: bool
    solid: bool
    color: str = ""
    notes: str = ""


class CryReason(BaseModel):
    label: str | None = None    # None / "" = undo the confirmation


@app.post("/api/cry/{note_id}/reason")
async def cry_reason(note_id: int, body: CryReason):
    """A parent confirms the actual cause of this crying episode: write it back to the Baby Buddy note (actual=…)
    and save the analysed clips into the training data."""
    label = body.label or None
    if label and label not in CRY_LABELS:
        raise HTTPException(400, tr("未知的原因", "Unknown reason"))
    note = await call("GET", f"/api/notes/{note_id}/")
    text = note.get("note") or ""
    if CRY_MARK not in text:
        raise HTTPException(400, tr("这条不是哭闹记录", "Not a crying record"))
    text = re.sub(r" actual=\w+", "", text)
    if label:
        text = re.sub(r"(\bcry \d+s)", rf"\1 actual={label}", text, count=1)
    entry = await call("PATCH", f"/api/notes/{note_id}/", json={"note": text})
    row = cry_rows([entry])[0]
    saved = 0
    try:
        (CRY_DATASET / "clips").mkdir(parents=True, exist_ok=True)
        for clip in row["clips"]:
            src, dst = CRY_CLIPS / f"{clip}.wav", CRY_DATASET / "clips" / f"{clip}.wav"
            if src.exists() and not dst.exists():
                shutil.copy2(src, dst)
            saved += dst.exists()
        # Append: for the same note the last entry wins (label is null on undo)
        with open(CRY_DATASET / "labels.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"note_id": note_id, "time": row["time"], "label": label, "predicted": row["reason"],
                                "duration_s": row["duration"], "context": row["context"],
                                "clips": [c for c in row["clips"] if (CRY_DATASET / "clips" / f"{c}.wav").exists()],
                                "labeled_at": iso(now())}, ensure_ascii=False) + "\n")
    except OSError as exc:
        raise HTTPException(500, tr(f"原因已保存，但训练数据写入失败：{exc}", f"Reason saved, but the training data could not be written: {exc}"))
    return {**entry, "actual": label, "saved_clips": saved, "clips": len(row["clips"])}


@app.post("/api/diaper/{entry_id}/restore")
async def diaper_restore(entry_id: int, body: Restore):
    """Undo "merged into the camera record": restore that record to its original state."""
    return await call("PATCH", f"/api/changes/{entry_id}/", json=body.model_dump())


@app.patch("/api/diaper/{entry_id}/color")
async def diaper_color(entry_id: int, body: Color):
    if body.color not in COLORS:
        raise HTTPException(400, tr("颜色不对", "Invalid colour"))
    return await call("PATCH", f"/api/changes/{entry_id}/", json={"color": body.color})


# ---------------------------------------------------------------- sleep

class SleepStart(BaseModel):
    minutes_ago: int = Field(0, ge=0, le=7 * 24 * 60)


@app.post("/api/sleep/start")
async def sleep_start(body: SleepStart | None = None):
    if any(t["name"] == SLEEP_TIMER for t in await our_timers()):
        raise HTTPException(409, tr("已经在计时睡眠了", "A sleep timer is already running"))
    start = at(body.minutes_ago if body else 0)
    return await call("POST", "/api/timers/", json={"child": CHILD_ID, "name": SLEEP_TIMER, "start": iso(start)})


@app.post("/api/sleep/finish")
async def sleep_finish(body: TimerRef):
    """End the sleep timer.

    While the timer ran, babywatch may already have logged the sleep periods in the cot; writing directly would
    overlap them and be rejected. Instead, merge all overlapping records into one continuous sleep: earliest start,
    latest end, and delete the old records.
    """
    timer = await get_timer(body.timer_id, SLEEP_TIMER)
    start = datetime.fromisoformat(timer["start"])
    end = now()

    overlaps: dict[int, dict] = {}
    while True:   # the merged span grows and may hit earlier/later records; repeat until it stops changing
        rows = await results("/api/sleep/", start_max=iso(end), end_min=iso(start), limit=100)
        new = [r for r in rows if r["id"] not in overlaps
               and datetime.fromisoformat(r["start"]) < end and datetime.fromisoformat(r["end"]) > start]
        if not new:
            break
        for r in new:
            overlaps[r["id"]] = r
            start = min(start, datetime.fromisoformat(r["start"]))
            end = max(end, datetime.fromisoformat(r["end"]))

    notes = "quicklog 手动记录"
    if overlaps:
        notes += f"（合并了 {len(overlaps)} 段自动记录）"
    for r in overlaps.values():
        await call("DELETE", f"/api/sleep/{r['id']}/")
    try:
        entry = await call("POST", "/api/sleep/", json={
            "child": CHILD_ID, "start": iso(start), "end": iso(end), "notes": notes})
    except HTTPException:
        # If the write fails, put the deleted records back as they were, so no data is lost
        for r in overlaps.values():
            await call("POST", "/api/sleep/", json={
                "child": CHILD_ID, "start": r["start"], "end": r["end"],
                "nap": r.get("nap"), "notes": r.get("notes") or ""})
        raise
    await call("DELETE", f"/api/timers/{timer['id']}/")
    return entry


# ---------------------------------------------------------------- cancel / undo

@app.delete("/api/timer/{timer_id}")
async def cancel_timer(timer_id: int):
    timer = next((t for t in await our_timers() if t["id"] == timer_id), None)
    if not timer:
        raise HTTPException(404, tr("计时器不存在", "Timer not found"))
    await call("DELETE", f"/api/timers/{timer_id}/")
    return {"ok": True}


@app.delete("/api/entry/{kind}/{entry_id}")
async def delete_entry(kind: str, entry_id: int):
    if kind not in KINDS:
        raise HTTPException(400, tr("未知的记录类型", "Unknown entry type"))
    await call("DELETE", f"/api/{kind}/{entry_id}/")
    return {"ok": True}


# ---------------------------------------------------------------- daily report

def _overlap(s: datetime, e: datetime, lo: datetime, hi: datetime) -> float:
    return max(0.0, (min(e, hi) - max(s, lo)).total_seconds())


def _day_stats(day: date, sleeps, feeds, changes, pumps, cries=(), baths=()) -> dict:
    lo = datetime.combine(day, datetime.min.time(), TZ)
    hi = lo + timedelta(days=1)
    t = lambda v: datetime.fromisoformat(v)
    sl = [(t(x["start"]), t(x["end"]), x) for x in sleeps if t(x["end"]) > lo and t(x["start"]) < hi]
    night = lambda s, e: sum(_overlap(s, e, lo + timedelta(hours=h0), lo + timedelta(hours=h1))
                             for h0, h1 in ((-5, 7), (19, 31)))   # night = 19:00–07:00
    fd = sorted((t(x["start"]), t(x["end"]), x) for x in feeds if lo <= t(x["start"]) < hi)
    starts = [s for s, _, _ in fd]
    gaps = [(b - a).total_seconds() for a, b in zip(starts, starts[1:])]
    ch = [x for x in changes if lo <= t(x["time"]) < hi]
    pm = [x for x in pumps if lo <= t(x["end"]) < hi]
    crx = [x for x in cries if lo <= t(x["time"]) < hi]
    cr = [(t(x["time"]).astimezone(TZ), x["duration"]) for x in crx]   # note times are UTC
    cam = lambda x: "babywatch" in (x.get("notes") or "")
    return {
        "date": day.isoformat(),
        "sleep_s": int(sum(_overlap(s, e, lo, hi) for s, e, _ in sl)),
        "sleep_night_s": int(sum(min(_overlap(s, e, lo, hi), night(s, e)) for s, e, _ in sl)),
        "sleeps": len(sl),
        "longest_sleep_s": int(max(((e - s).total_seconds() for s, e, _ in sl), default=0)),
        "sleep_auto": sum(1 for *_, x in sl if cam(x)),
        "feeds": len(fd),
        "bottle_ml": round(sum(x.get("amount") or 0 for *_, x in fd)),
        "feed_missing_ml": sum(1 for *_, x in fd if x.get("method") == "bottle" and not x.get("amount")),
        "avg_gap_s": int(sum(gaps) / len(gaps)) if gaps else None,
        "max_gap_s": int(max(gaps)) if gaps else None,
        "changes": len(ch),
        "wet": sum(1 for x in ch if x["wet"]),
        "solid": sum(1 for x in ch if x["solid"]),
        "colors": sorted({x["color"] for x in ch if x.get("color")}),
        "change_unconfirmed": sum(1 for x in ch if AUTO_TAG in (x.get("notes") or "") and "quicklog" not in (x.get("notes") or "")),
        "pumps": len(pm),
        "pump_ml": round(sum(x.get("amount") or 0 for x in pm)),
        "cries": len(cr),
        "cry_s": sum(d for _, d in cr),
        "cry_night": sum(1 for s, _ in cr if s.hour >= 19 or s.hour < 7),
        "longest_cry_s": max((d for _, d in cr), default=0),
        "cry_unlabeled": sum(1 for x in crx if not x["actual"]),
        "baths": sum(1 for x in baths if lo <= t(x["time"]) < hi),
    }


def _n(k: int, one: str, many: str) -> str:
    """English plurals: _n(1, "feed", "feeds") → "1 feed"."""
    return f"{k} {one if k == 1 else many}"


_COLOR_ZH = {"yellow": "黄", "green": "绿", "brown": "棕", "orange": "橙", "black": "黑", "red": "红", "white": "白", "gray": "灰"}
_COLOR_EN = {"yellow": "yellow", "green": "green", "brown": "brown", "orange": "orange", "black": "black",
             "red": "red", "white": "white", "gray": "grey"}


def _assess(d: dict, rng: dict, complete: bool, age_days: int) -> list[dict]:
    """Compare a day's logs with published reference ranges. Levels are ref (comparison), note (logging may be
    incomplete) and todo (a field still to fill in). Nothing here tells a parent to seek care."""
    zh = LANG.get() != "en"
    out = []

    def add(level, z, e, srcs=None):
        item = {"level": level, "text": z if zh else e}
        if srcs:
            item["srcs"] = srcs
        out.append(item)

    lo_h, hi_h = rng["sleep_h"]
    phrase = rng["sleep_zh"] if zh else rng["sleep_en"]
    sleep_srcs = [rng["sleep_src"]]
    h = d["sleep_s"] / 3600
    if complete:
        if h < lo_h:
            add("note",
                f"记录到的睡眠 {h:.1f} 小时，低于公开参考（{phrase}）。在怀里、推车里睡的只有手动记了才算。",
                f"Recorded sleep {h:.1f} h, below the published reference ({phrase}). "
                f"Sleep in arms or the pram only counts if logged manually.",
                sleep_srcs)
        elif h > hi_h + 1:
            add("ref",
                f"记录到的睡眠 {h:.1f} 小时，高于公开参考（{phrase}）。",
                f"Recorded sleep {h:.1f} h, above the published reference ({phrase}).",
                sleep_srcs)
        else:
            add("ref",
                f"记录到的睡眠 {h:.1f} 小时。公开参考：{phrase}。",
                f"Recorded sleep {h:.1f} h. Published reference: {phrase}.",
                sleep_srcs)
    if d["longest_sleep_s"] >= 3 * 3600:
        add("ref", f"最长一觉 {d['longest_sleep_s'] / 3600:.1f} 小时。",
            f"Longest stretch {d['longest_sleep_s'] / 3600:.1f} h.")

    if complete and age_days >= 7:
        wet_zh = "出生一周后的公开参考是每天大约 6 片或更多湿尿布"
        wet_en = "Published reference after the first week: about 6 or more wet nappies a day"
        if d["wet"] < rng["wet_min"] and d["changes"] < rng["wet_min"]:
            add("note",
                f"只记了 {d['changes']} 次换尿布（湿 {d['wet']} 片）。{wet_zh}，记少了常常是没记全。",
                f"Only {_n(d['changes'], 'change', 'changes')} logged ({d['wet']} wet). {wet_en}. "
                f"A lower count is often incomplete logging.",
                rng["wet_srcs"])
        else:
            add("ref", f"湿尿布记了 {d['wet']} 片。{wet_zh}。",
                f"Wet nappies logged: {d['wet']}. {wet_en}.",
                rng["wet_srcs"])
    if d["colors"] and age_days > 5:
        cz = "、".join(_COLOR_ZH.get(c, c) for c in d["colors"])
        ce = ", ".join(_COLOR_EN.get(c, c) for c in d["colors"])
        add("ref",
            f"记录到的大便颜色：{cz}。公开描述：头几次大便之后，颜色可以从芥末黄到绿色，开始吃辅食后会更深。",
            f"Colours logged: {ce}. Published description: after the first poos, colour can range from mustard "
            f"yellow to green, and darker after solids start.",
            [rng["poo_src"]])

    feeds = rng.get("feeds")
    if complete and feeds:
        f0, f1 = feeds
        if d["feeds"] < f0:
            add("note",
                f"记录到 {d['feeds']} 次喂奶。年轻母乳宝宝的公开参考大约是 24 小时 {f0}–{f1} 次，少了也可能是没记全。",
                f"{_n(d['feeds'], 'feed', 'feeds')} logged. Published reference for young breastfed babies: "
                f"about {f0}–{f1} times in 24 hours. Fewer can mean some were not logged.",
                [rng["feeds_src"]])
        else:
            add("ref",
                f"记录到 {d['feeds']} 次喂奶。年轻母乳宝宝的公开参考大约是 24 小时 {f0}–{f1} 次。",
                f"{_n(d['feeds'], 'feed', 'feeds')} logged. Published reference for young breastfed babies: "
                f"about {f0}–{f1} times in 24 hours.",
                [rng["feeds_src"]])
        # If feeds weren't all logged, the longest gap is really missed entries, so skip it
        # (12-09 had only 5 feeds logged, giving a 10-hour gap). The 2–3 h / 5 h figures are only
        # published for babies under 6 weeks.
        if age_days < 42 and d["feeds"] >= f0 and d["max_gap_s"]:
            gap = d["max_gap_s"] / 3600
            add("ref",
                f"两次喂奶最长隔了 {gap:.1f} 小时。公开描述：6 周内，母乳喂养常常大约每 2–3 小时一次，其中一段较长间隔可以到大约 5 小时。",
                f"Longest gap between logged feeds: {gap:.1f} h. Published description for babies under 6 weeks: "
                f"breastfeeds are often about every 2–3 hours, and one longer stretch can be up to about 5 hours.",
                [rng["feeds_src"]])
    elif complete:
        add("ref", f"记录到 {d['feeds']} 次喂奶。", f"{_n(d['feeds'], 'feed', 'feeds')} logged.")
    if d["feed_missing_ml"]:
        add("todo", f"有 {d['feed_missing_ml']} 次瓶喂还没填奶量，在首页「最近 24 小时」里点一下补上。",
            f"{_n(d['feed_missing_ml'], 'bottle feed still needs', 'bottle feeds still need')} an amount — tap {'it' if d['feed_missing_ml'] == 1 else 'them'} in Recent on the home page.")
    if d.get("cry_unlabeled"):
        add("todo", f"有 {d['cry_unlabeled']} 次哭闹还没确认原因。在首页点一下那条哭闹记录选实际原因，用来训练哭声识别。",
            f"{_n(d['cry_unlabeled'], 'crying episode has', 'crying episodes have')} no confirmed reason yet — tap it on the home page "
            "to pick what it really was; this trains the cry model.")
    if d["change_unconfirmed"]:
        add("todo", f"有 {d['change_unconfirmed']} 次摄像头记的换尿布大小便还没确认（默认记成小便）。",
            f"{_n(d['change_unconfirmed'], 'camera-logged change still needs', 'camera-logged changes still need')} wet/solid confirmed (defaulted to wet).")
    return out


@app.get("/api/report")
async def report(day: str | None = None):
    t_now = now()
    target = date.fromisoformat(day) if day else t_now.date()
    first = target - timedelta(days=6)
    lo = datetime.combine(first, datetime.min.time(), TZ)
    hi = datetime.combine(target + timedelta(days=1), datetime.min.time(), TZ)
    kids = await call("GET", "/api/children/", params={"limit": 50})
    child = next((k for k in kids["results"] if k["id"] == CHILD_ID), None)
    if not child:
        raise HTTPException(404, tr(f"Baby Buddy 里没有编号为 {CHILD_ID} 的宝宝", f"No child with id {CHILD_ID} in Baby Buddy"))
    q = dict(limit=1000)
    sleeps = await results("/api/sleep/", end_min=iso(lo), start_max=iso(hi), **q)
    feeds = await results("/api/feedings/", start_min=iso(lo), start_max=iso(hi), **q)
    changes = await results("/api/changes/", date_min=iso(lo), date_max=iso(hi), **q)
    pumps = await results("/api/pumping/", end_min=iso(lo), end_max=iso(hi), **q)
    notes = await results("/api/notes/", date_min=iso(lo), date_max=iso(hi), **q)
    cries, baths = cry_rows(notes), bath_rows(notes)
    days = [_day_stats(first + timedelta(days=i), sleeps, feeds, changes, pumps, cries, baths) for i in range(7)]
    birth = date.fromisoformat(child["birth_date"])
    age = (target - birth).days
    rng = guide.ranges(age)
    complete = target < t_now.date()
    lang = LANG.get()
    return {
        "child": {"name": child["first_name"], "birth_date": child["birth_date"]},
        "date": target.isoformat(), "today": t_now.date().isoformat(), "complete": complete,
        "first_data": min((x["start"] for x in sleeps), key=datetime.fromisoformat, default=None),
        "day": days[-1], "days": days, "ranges": rng,
        "assessment": _assess(days[-1], rng, complete, age),
        "advice": guide.advice(birth, target, lang, current_region()),
    }


# ---------------------------------------------------------------- page

# ---------------------------------------------------------------- import / export (babylens.records v1)

EXPORT_DIR = Path(os.environ.get("EXPORT_DIR", "/exports"))   # daily export of the previous day (mounts data/exports)
EXPORT_KINDS = {  # Baby Buddy endpoint -> which time assigns a record to a day
    "sleep": ("/api/sleep/", "start_min", "start_max"),
    "feedings": ("/api/feedings/", "start_min", "start_max"),
    "changes": ("/api/changes/", "date_min", "date_max"),
    "pumping": ("/api/pumping/", "start_min", "start_max"),
    "notes": ("/api/notes/", "date_min", "date_max"),
}


async def build_bundle(first: date, last: date) -> dict:
    """All records from first..last (local dates, inclusive). Each record belongs only to the day it started (or
    happened), so per-day exports never duplicate."""
    lo = datetime.combine(first, datetime.min.time(), TZ)
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time(), TZ)
    kids = await call("GET", "/api/children/", params={"limit": 50})
    child = next((k for k in kids["results"] if k["id"] == CHILD_ID), {})
    out = []
    for kind, (path, kmin, kmax) in EXPORT_KINDS.items():
        for row in await results(path, **{kmin: iso(lo), kmax: iso(hi - timedelta(microseconds=1))}, limit=1000):
            r = rec_fmt.from_babybuddy(kind, row, TZ)
            if r:
                out.append(r)
    out.sort(key=lambda r: r.get("start") or r.get("time"))
    return {"format": rec_fmt.FORMAT, "version": rec_fmt.VERSION, "exported_at": iso(now()),
            "timezone": str(TZ), "child": {"name": child.get("first_name"), "birth_date": child.get("birth_date")},
            "range": {"from": first.isoformat(), "to": last.isoformat()}, "records": out}


@app.get("/api/export")
async def export(day: str | None = None, start: str | None = Query(None, alias="from"), end: str | None = Query(None, alias="to")):
    """Export JSON: ?day=YYYY-MM-DD (default today), or ?from=…&to=… (at most 92 days)."""
    try:
        first = date.fromisoformat(start or day) if (start or day) else now().date()
        last = date.fromisoformat(end) if end else first
    except ValueError:
        raise HTTPException(400, tr("日期格式应为 YYYY-MM-DD", "Dates must be YYYY-MM-DD"))
    if last < first or (last - first).days > 92:
        raise HTTPException(400, tr("日期范围不对（最多 92 天）", "Invalid date range (max 92 days)"))
    bundle = await build_bundle(first, last)
    name = f"babylens-{first.isoformat()}" + (f"_{last.isoformat()}" if last != first else "") + ".json"
    return Response(json.dumps(bundle, ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.post("/api/import")
async def import_records(bundle: rec_fmt.Bundle, dry_run: bool = False):
    """Import JSON. A record of the same type with the same start time (to the minute) is treated as existing and
    skipped, so importing the same file twice adds nothing."""
    if not bundle.records:
        return {"dry_run": dry_run, "created": 0, "skipped": 0, "errors": []}
    times = [r.time if r.type in ("diaper", "bath") else r.start for r in bundle.records]
    lo, hi = min(times) - timedelta(minutes=2), max(times) + timedelta(minutes=2)
    existing: set = set()
    for kind, (path, kmin, kmax) in EXPORT_KINDS.items():
        for row in await results(path, **{kmin: iso(lo), kmax: iso(hi)}, limit=1000):
            r = rec_fmt.from_babybuddy(kind, row, TZ)
            if r:
                existing.add(rec_fmt.key(rec_fmt.Bundle(records=[r]).records[0]))
    created, skipped, errors = 0, 0, []
    for i, r in enumerate(bundle.records):
        k = rec_fmt.key(r)
        if k in existing:
            skipped += 1
            continue
        existing.add(k)
        if dry_run:
            created += 1
            continue
        path, body = rec_fmt.to_babybuddy(r, CHILD_ID)
        try:
            await call("POST", path, json=body)
            created += 1
        except HTTPException as exc:
            errors.append({"index": i, "type": r.type, "error": exc.detail})
    return {"dry_run": dry_run, "created": created, "skipped": skipped, "errors": errors}


async def nightly_export() -> None:
    """Each day after 00:10, export the previous day to EXPORT_DIR/YYYY-MM-DD.json (not rewritten if it exists)."""
    while True:
        try:
            t = now()
            day = t.date() - timedelta(days=1)
            path = EXPORT_DIR / f"{day.isoformat()}.json"
            if EXPORT_DIR.is_dir() and (t.hour, t.minute) >= (0, 10) and not path.exists():
                bundle = await build_bundle(day, day)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.rename(path)
                log.info("已导出 %s（%d 条）", path.name, len(bundle["records"]))
        except Exception as exc:  # noqa: BLE001  export failed; retry next round
            log.warning("每日导出失败：%s", exc)
        await asyncio.sleep(600)


@app.on_event("startup")
async def _start_nightly_export() -> None:
    asyncio.create_task(nightly_export())


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/report")
async def report_page():
    return FileResponse(STATIC / "report.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
