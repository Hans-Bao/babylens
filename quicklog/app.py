"""quicklog：给 Baby Buddy 用的手机快速录入页面。

浏览器只和这个服务通信，Baby Buddy 的 API Key 只保存在服务端。
所有记录仍然写进 Baby Buddy，报告和看板照常可用。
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

PREFIX = "quicklog:"          # 本页面创建的计时器都以此开头
FEED_TIMER = PREFIX + "feed"  # 名称形如 quicklog:feed:left,right
SLEEP_TIMER = PREFIX + "sleep"
SIDE_ZH = {"left": "左", "right": "右"}
KINDS = {"feedings", "changes", "sleep", "pumping", "notes"}
COLORS = {"black", "brown", "gray", "green", "orange", "red", "white", "yellow"}
MILKS = {"breast milk", "formula", "fortified breast milk"}
AUTO_TAG = "尿布台摄像头"   # babywatch 自动记录的换尿布备注里带这几个字
AUTO_MERGE_MIN = 20
FEED_AUTO_TAG = "babywatch 自动记录（喂奶"   # babywatch 自动记的喂奶备注开头
FEED_CONFIRMED = "babywatch 自动记录（喂奶时间按摄像头），quicklog 补了奶量"
FEED_PENDING = "quicklog 瓶喂，奶量待补"   # 先点"未记量"，喂完再补
CRY_MARK = "babywatch 哭声"   # babywatch 记的哭闹笔记（见 babywatch/cry.py），最后一行带 "cry 200s reason=hungry"
CRY_LABELS = ["hungry", "burping", "belly_pain", "discomfort", "tired", "diaper", "other", "not_crying"]
# 旧笔记没有 reason=，从"可能：饿了"这样的中文标题反推（babycry 的标题）
CRY_TITLE_PREFIX = {"饿了": "hungry", "胀气": "burping", "肚子": "belly_pain", "不舒服": "discomfort", "困了": "tired"}
CRY_DATASET = Path(os.environ.get("CRY_DATASET", "/babywatch/cry_dataset"))   # 家长确认过原因的片段（训练用）
CRY_CLIPS = Path(os.environ.get("CRY_CLIPS", "/babywatch/cry"))               # babywatch 分析过的片段（保留 14 天）


def _field(text: str, key: str, pattern: str = r"[\w.,:-]+") -> str | None:
    m = re.search(rf"\b{key}=({pattern})", text)
    return m.group(1) if m else None


def cry_rows(notes: list[dict]) -> list[dict]:
    """从笔记里挑出 babywatch 记的哭闹：[{id, time, duration, reason, actual, clips, context}]。"""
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

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("quicklog")
# babywatch 写的"宝宝在哪"（婴儿床 / 尿布台 / 喂奶拍嗝），docker-compose 里只读挂载
WHERE_FILE = Path(os.environ.get("WHERE_FILE", "/babywatch/where.json"))

# 页面通过 X-Lang 头告诉服务端用哪种语言返回错误提示（zh / en）
LANG: ContextVar[str] = ContextVar("lang", default="zh")


def tr(zh: str, en: str) -> str:
    return en if LANG.get() == "en" else zh

app = FastAPI(title="quicklog", docs_url=None, redoc_url=None)


# ---------------------------------------------------------------- 基础设施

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
    """把 Baby Buddy 的校验错误整理成一句话。"""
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


# ---------------------------------------------------------------- 读取状态

@app.get("/api/config")
async def config():
    return {"pin_required": bool(PIN)}


@app.get("/api/state")
async def state():
    t_now = now()
    day_start = t_now.replace(hour=0, minute=0, second=0, microsecond=0)
    since = t_now - timedelta(hours=24)

    # 单个宝宝的接口按 slug 查找，这里从列表里按编号取
    kids = await call("GET", "/api/children/", params={"limit": 50})
    child = next((k for k in kids["results"] if k["id"] == CHILD_ID), None)
    if not child:
        raise HTTPException(404, tr(f"Baby Buddy 里没有编号为 {CHILD_ID} 的宝宝", f"No child with id {CHILD_ID} in Baby Buddy"))
    feeds = await results("/api/feedings/", end_min=iso(since), limit=100)
    changes = await results("/api/changes/", date_min=iso(since), limit=100)
    sleeps = await results("/api/sleep/", end_min=iso(since), limit=100)
    pumps = await results("/api/pumping/", end_min=iso(since), limit=100)
    cries = cry_rows(await results("/api/notes/", date_min=iso(since), limit=100))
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
    )
    # Baby Buddy 有时返回 UTC（…Z），有时返回本地时区（+11:00），按字符串排会乱，必须按真实时间排
    # 页面上喂奶显示开始时间、其他显示 time，排序必须用同一个时间，否则看起来顺序是乱的（19:57 排在 20:07 上面）
    recent.sort(key=lambda r: datetime.fromisoformat(r["start"] if r["kind"] == "feedings" else r["time"]),
                reverse=True)

    return {
        "now": iso(t_now),
        "child": {"name": child["first_name"], "birth_date": child["birth_date"]},
        "last": {"feeding": last_feed, "change": last_change, "sleep": last_sleep},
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
    """建议下次从哪侧开始：上次最后一侧的另一侧。"""
    if not last_feed:
        return None
    notes = last_feed.get("notes") or ""
    if notes.startswith("quicklog ") and notes[-1] in ("左", "右"):
        return "right" if notes[-1] == "左" else "left"
    return {"left breast": "right", "right breast": "left"}.get(last_feed.get("method"))


# ---------------------------------------------------------------- 喂养

class Side(BaseModel):
    side: str = Field(pattern="^(left|right)$")


class TimerRef(BaseModel):
    timer_id: int


class SwitchSide(TimerRef, Side):
    pass


class Bottle(BaseModel):
    milk: str = "breast milk"
    amount: float = Field(0, ge=0, le=500)   # 0 = 未记量：先记下开始时间，喂完再补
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
    # 摄像头（babywatch）把"离床 → 放回"记成了一条没有奶量的瓶喂：时刻落在
    # [开始 - 10 分钟, 结束 + 60 分钟] 里就把奶量补进那一条，不新增（否则时间重叠也会被拒）
    near = await results("/api/feedings/", end_min=iso(t - timedelta(minutes=60)),
                         start_max=iso(t + timedelta(minutes=10)), limit=20)
    # 同样，之前点了"未记量"的瓶喂（60 分钟内），这次点奶量就补进那一条，结束时间记成现在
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
                    patch["end"] = iso(t)   # 先点未记量（开始）、喂完补奶量（结束）= 这次喂了多久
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
    """给瓶喂补 / 改奶量（摄像头自动记的，或先点了"未记量"的）。"""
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
    """撤销"补进摄像头记录"：改回原样。"""
    # end 只有"补进未记量瓶喂"时才改过，撤销时一起改回
    return await call("PATCH", f"/api/feedings/{entry_id}/", json=body.model_dump(exclude=set() if body.end else {"end"}))


# ---------------------------------------------------------------- 泵奶

class Pump(BaseModel):
    amount: float = Field(0, ge=0, le=1000)   # 0 = 量没记，之后可以在列表里补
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


# ---------------------------------------------------------------- 尿布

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
    # 摄像头（babywatch）在尿布台看到换尿布会先记一笔"小便"；前后 20 分钟内有这样的记录，
    # 就用这次手动选的大小便更新它，不再新增一条重复的。时间保留摄像头的（更准）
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
    label: str | None = None    # None / "" = 撤销确认


@app.post("/api/cry/{note_id}/reason")
async def cry_reason(note_id: int, body: CryReason):
    """家长确认这次哭闹的实际原因：写回 Baby Buddy 笔记（actual=…），并把分析过的片段存进训练数据。"""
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
        # 追加写：同一条笔记以最后一次为准（撤销时 label 为 null）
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
    """撤销"合并到摄像头记录"：把那条记录改回原样。"""
    return await call("PATCH", f"/api/changes/{entry_id}/", json=body.model_dump())


@app.patch("/api/diaper/{entry_id}/color")
async def diaper_color(entry_id: int, body: Color):
    if body.color not in COLORS:
        raise HTTPException(400, tr("颜色不对", "Invalid colour"))
    return await call("PATCH", f"/api/changes/{entry_id}/", json={"color": body.color})


# ---------------------------------------------------------------- 睡眠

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
    """结束睡眠计时。

    计时期间 babywatch 可能已经把婴儿床里的那几段睡眠自动记了下来，直接写会和它们重叠被拒。
    这里把所有重叠的记录合并成一条连续睡眠：起点取最早、终点取最晚，旧记录删除。
    """
    timer = await get_timer(body.timer_id, SLEEP_TIMER)
    start = datetime.fromisoformat(timer["start"])
    end = now()

    overlaps: dict[int, dict] = {}
    while True:   # 合并后区间变大，可能又碰到更早/更晚的记录，直到不再变化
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
        # 写失败就把删掉的原样放回，不丢数据
        for r in overlaps.values():
            await call("POST", "/api/sleep/", json={
                "child": CHILD_ID, "start": r["start"], "end": r["end"],
                "nap": r.get("nap"), "notes": r.get("notes") or ""})
        raise
    await call("DELETE", f"/api/timers/{timer['id']}/")
    return entry


# ---------------------------------------------------------------- 取消 / 撤销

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


# ---------------------------------------------------------------- 日报

def _overlap(s: datetime, e: datetime, lo: datetime, hi: datetime) -> float:
    return max(0.0, (min(e, hi) - max(s, lo)).total_seconds())


def _day_stats(day: date, sleeps, feeds, changes, pumps, cries=()) -> dict:
    lo = datetime.combine(day, datetime.min.time(), TZ)
    hi = lo + timedelta(days=1)
    t = lambda v: datetime.fromisoformat(v)
    sl = [(t(x["start"]), t(x["end"]), x) for x in sleeps if t(x["end"]) > lo and t(x["start"]) < hi]
    night = lambda s, e: sum(_overlap(s, e, lo + timedelta(hours=h0), lo + timedelta(hours=h1))
                             for h0, h1 in ((-5, 7), (19, 31)))   # 夜里 = 19:00–07:00
    fd = sorted((t(x["start"]), t(x["end"]), x) for x in feeds if lo <= t(x["start"]) < hi)
    starts = [s for s, _, _ in fd]
    gaps = [(b - a).total_seconds() for a, b in zip(starts, starts[1:])]
    ch = [x for x in changes if lo <= t(x["time"]) < hi]
    pm = [x for x in pumps if lo <= t(x["end"]) < hi]
    crx = [x for x in cries if lo <= t(x["time"]) < hi]
    cr = [(t(x["time"]).astimezone(TZ), x["duration"]) for x in crx]   # 笔记时间是 UTC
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
    }


def _n(k: int, one: str, many: str) -> str:
    """英文单复数：_n(1, "feed", "feeds") → "1 feed"。"""
    return f"{k} {one if k == 1 else many}"


def _assess(d: dict, rng: dict, complete: bool, age_days: int) -> list[dict]:
    """把一天的数据和参考范围比，给出 ok / note / warn。少于参考值先怀疑是不是没记全。"""
    zh = LANG.get() != "en"
    out = []

    def add(level, z, e):
        out.append({"level": level, "text": z if zh else e})

    lo_h, hi_h = rng["sleep_h"]
    h = d["sleep_s"] / 3600
    if complete:
        if h < lo_h:
            add("note", f"记录到的睡眠 {h:.1f} 小时，少于这个月龄常见的 {lo_h}–{hi_h} 小时。在怀里、推车里睡的只有手动记了才算——可能是没记全。",
                f"Recorded sleep {h:.1f} h, below the usual {lo_h}–{hi_h} h. Sleep in arms or the pram only counts if logged manually.")
        elif h > hi_h + 1:
            add("note", f"睡了 {h:.1f} 小时，比常见的 {lo_h}–{hi_h} 小时多。精神好、吃得好就不用担心；嗜睡叫不醒要看医生。",
                f"Slept {h:.1f} h, more than the usual {lo_h}–{hi_h} h. Fine if alert and feeding well; see a doctor if hard to wake.")
        else:
            add("ok", f"睡眠 {h:.1f} 小时，在这个月龄常见的 {lo_h}–{hi_h} 小时范围内。",
                f"Sleep {h:.1f} h, within the usual {lo_h}–{hi_h} h for this age.")
    if d["longest_sleep_s"] >= 3 * 3600:
        add("ok", f"最长一觉 {d['longest_sleep_s'] / 3600:.1f} 小时。", f"Longest stretch {d['longest_sleep_s'] / 3600:.1f} h.")

    if complete and age_days >= 7:
        if d["wet"] < rng["wet_min"]:
            if d["changes"] < rng["wet_min"]:
                add("note", f"只记了 {d['changes']} 次换尿布（湿 {d['wet']} 片）。出生一周后通常每天 6 片以上湿尿布——多半是没记全；"
                            f"如果真的只有这么少，要尽快联系医生或助产士。",
                    f"Only {_n(d['changes'], 'change', 'changes')} logged ({d['wet']} wet). Babies usually have 6+ wet nappies a day after the first week — "
                    f"probably not all logged; if it really was this few, contact your GP or midwife soon.")
            else:
                add("warn", f"湿尿布只有 {d['wet']} 片，少于每天 6 片的参考。请留意吃奶量，尽快联系医生或助产士。",
                    f"Only {_n(d['wet'], 'wet nappy', 'wet nappies')}, fewer than the 6 a day to expect. Watch feeding and contact your GP or midwife soon.")
        else:
            add("ok", f"湿尿布 {d['wet']} 片，达到每天 6 片以上。", f"{d['wet']} wet nappies — at least 6.")
    bad = [c for c in d["colors"] if c in ("red", "white", "gray", "black")]
    if bad and age_days > 5:
        add("warn", "记录到红色/白色/灰色/黑色大便：过了胎便期出现这些颜色要尽快看医生。",
            "Red, white, grey or black poo was logged: after the meconium stage, see a doctor promptly.")

    f0, f1 = rng["feeds"]
    if complete:
        if d["feeds"] < f0:
            add("note", f"记录到 {d['feeds']} 次喂奶，少于这个月龄常见的 {f0}–{f1} 次——确认一下是不是都记了。",
                f"{_n(d['feeds'], 'feed', 'feeds')} logged, fewer than the usual {f0}–{f1} — check they were all logged.")
        else:
            add("ok", f"喂奶 {d['feeds']} 次。", f"{_n(d['feeds'], 'feed', 'feeds')}.")
    # 喂奶没记全时"最长间隔"其实是漏记造成的，不提（12-09 只记了 5 次，算出来隔了 10 小时）
    if complete and d["feeds"] >= f0 and d["max_gap_s"] and d["max_gap_s"] > rng["max_gap_h"] * 3600:
        add("note", f"两次喂奶最长隔了 {d['max_gap_s'] / 3600:.1f} 小时。新生儿一般不宜隔太久没吃，间隔多长合适可以问助产士或儿童健康护士。",
            f"Longest gap between feeds {d['max_gap_s'] / 3600:.1f} h. Newborns shouldn't go too long without a feed — ask your midwife or child health nurse what's right.")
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
    cries = cry_rows(await results("/api/notes/", date_min=iso(lo), date_max=iso(hi), **q))
    days = [_day_stats(first + timedelta(days=i), sleeps, feeds, changes, pumps, cries) for i in range(7)]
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
        "advice": guide.advice(birth, target, lang),
    }


# ---------------------------------------------------------------- 页面

# ---------------------------------------------------------------- 导入 / 导出（babylens.records v1）

EXPORT_DIR = Path(os.environ.get("EXPORT_DIR", "/exports"))   # 每天自动导出前一天（docker-compose 挂载 data/exports）
EXPORT_KINDS = {  # Baby Buddy 接口 → 按哪个时间归到某一天
    "sleep": ("/api/sleep/", "start_min", "start_max"),
    "feedings": ("/api/feedings/", "start_min", "start_max"),
    "changes": ("/api/changes/", "date_min", "date_max"),
    "pumping": ("/api/pumping/", "start_min", "start_max"),
    "notes": ("/api/notes/", "date_min", "date_max"),
}


async def build_bundle(first: date, last: date) -> dict:
    """first..last（本地日期，含两端）的全部记录。每条只属于开始（或发生）那一天，按天导出不会重复。"""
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
    """导出 JSON：?day=YYYY-MM-DD（默认今天），或 ?from=…&to=…（最多 92 天）。"""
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
    """导入 JSON。同类型、开始时间（到分钟）相同的记录视为已存在，跳过——重复导入同一个文件不会多出记录。"""
    if not bundle.records:
        return {"dry_run": dry_run, "created": 0, "skipped": 0, "errors": []}
    times = [r.time if r.type == "diaper" else r.start for r in bundle.records]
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
    """每天 00:10 之后把前一天导出到 EXPORT_DIR/YYYY-MM-DD.json（已存在就不重写）。"""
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
        except Exception as exc:  # noqa: BLE001  导出失败下一轮再试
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
