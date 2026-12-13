"""BabyLens 统一记录格式（babylens.records v1）与 Baby Buddy 之间的转换。

这是 BabyLens 自己的数据格式，不依赖任何后端：导入导出、每日备份都用它；
以后把存储从 Baby Buddy 换成自己的数据库时，也用它做迁移。格式说明见 docs/records-format.md，
JSON Schema 见 docs/schema/babylens-records.v1.json。

时间一律是带时区偏移的 ISO 8601（本地时间，例如 2026-12-13T05:43:00+11:00）。
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

FORMAT = "babylens.records"
VERSION = 1

# Baby Buddy ↔ BabyLens 取值
METHODS = {"bottle": "bottle", "left breast": "left_breast", "right breast": "right_breast",
           "both breasts": "both_breasts", "parent fed": "parent_fed", "self fed": "self_fed"}
MILKS = {"breast milk": "breast_milk", "formula": "formula", "fortified breast milk": "fortified_breast_milk",
         "solid food": "solid_food"}
COLORS = ["black", "brown", "gray", "green", "orange", "red", "white", "yellow"]
CRY_LABELS = ["hungry", "burping", "belly_pain", "discomfort", "tired", "diaper", "other", "not_crying"]
CRY_MARK = "babywatch 哭声"


class _Rec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["manual", "camera", "backfill", "import"] = "manual"
    note: str = ""
    ref: str | None = None        # 来源系统里的编号，例如 "babybuddy:sleep:68"（导入时忽略，只作追溯）


class Sleep(_Rec):
    type: Literal["sleep"]
    start: datetime
    end: datetime
    nap: bool | None = None


class Feed(_Rec):
    type: Literal["feed"]
    start: datetime
    end: datetime
    method: Literal[tuple(METHODS.values())]
    milk: Literal[tuple(MILKS.values())]
    amount_ml: float | None = Field(None, ge=0, le=1000)


class Diaper(_Rec):
    type: Literal["diaper"]
    time: datetime
    wet: bool
    solid: bool
    color: Literal[tuple(COLORS)] | None = None


class Pump(_Rec):
    type: Literal["pump"]
    start: datetime
    end: datetime
    amount_ml: float | None = Field(None, ge=0, le=2000)


class Cry(_Rec):
    type: Literal["cry"]
    start: datetime
    duration_s: int = Field(ge=0)
    predicted: Literal[tuple(CRY_LABELS)] | None = None   # 系统猜的原因
    actual: Literal[tuple(CRY_LABELS)] | None = None      # 家长确认的实际原因
    clips: list[str] = []                                 # babywatch 保存的声音片段名
    context: dict[str, float] = {}                        # 当时的照护记录（feed/awake/diaper 分钟，age 周）
    probability: float | None = Field(None, ge=0, le=1)   # babycry 判断是哭声的最高概率


Record = Annotated[Union[Sleep, Feed, Diaper, Pump, Cry], Field(discriminator="type")]


class Child(BaseModel):
    name: str | None = None
    birth_date: str | None = None


class Bundle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    format: Literal["babylens.records"] = FORMAT
    version: Literal[1] = VERSION
    exported_at: datetime | None = None
    timezone: str | None = None
    child: Child | None = None
    range: dict[str, str] | None = None     # {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}，本地日期，含两端
    records: list[Record] = []


# ---------------------------------------------------------------- Baby Buddy → BabyLens

def _source(notes: str) -> str:
    if "补录" in notes:
        return "backfill"
    return "camera" if "babywatch" in notes else "manual"


def _local(v: str, tz) -> str:
    return datetime.fromisoformat(v).astimezone(tz).isoformat(timespec="seconds")


def from_babybuddy(kind: str, row: dict, tz) -> dict | None:
    """把 Baby Buddy 的一行转换成 BabyLens 记录（dict）。不认识的笔记返回 None。"""
    notes = row.get("notes") or ""
    base = {"ref": f"babybuddy:{kind}:{row['id']}"}
    if kind == "sleep":
        return {"type": "sleep", "start": _local(row["start"], tz), "end": _local(row["end"], tz),
                "nap": row.get("nap"), "source": _source(notes), "note": notes, **base}
    if kind == "feedings":
        return {"type": "feed", "start": _local(row["start"], tz), "end": _local(row["end"], tz),
                "method": METHODS.get(row["method"], "bottle"), "milk": MILKS.get(row["type"], "breast_milk"),
                "amount_ml": row.get("amount"), "source": _source(notes), "note": notes, **base}
    if kind == "changes":
        return {"type": "diaper", "time": _local(row["time"], tz), "wet": bool(row["wet"]), "solid": bool(row["solid"]),
                "color": row.get("color") or None, "source": _source(notes), "note": notes, **base}
    if kind == "pumping":
        return {"type": "pump", "start": _local(row["start"], tz), "end": _local(row["end"], tz),
                "amount_ml": row.get("amount"), "source": _source(notes), "note": notes, **base}
    if kind == "notes":
        text = row.get("note") or ""
        if CRY_MARK not in text:
            return None
        field = lambda k, p=r"[\w.,:-]+": (m.group(1) if (m := re.search(rf"\b{k}=({p})", text)) else None)  # noqa: E731
        dur = re.search(r"\bcry (\d+)s", text)
        ctx = {}
        for part in (field("ctx") or "").split(","):
            if ":" in part:
                k, v = part.split(":", 1)
                try:
                    ctx[k] = float(v)
                except ValueError:
                    pass
        prob = re.search(r"哭声概率 (\d+)%", text)
        rec = {"type": "cry", "start": _local(row["time"], tz), "duration_s": int(dur.group(1)) if dur else 0,
               "predicted": field("reason", r"\w+"), "actual": field("actual", r"\w+"),
               "clips": [c for c in (field("clips") or "").split(",") if c], "context": ctx,
               "source": "camera", "note": text, **base}
        if prob:
            rec["probability"] = int(prob.group(1)) / 100   # 只导出，不在 schema 里强制
        for k in ("predicted", "actual"):
            if rec[k] not in CRY_LABELS:
                rec[k] = None
        return rec
    return None


# ---------------------------------------------------------------- BabyLens → Baby Buddy

def cry_note_text(rec: Cry) -> str:
    """没有原始笔记时，按 babywatch 的格式拼一条哭闹笔记（quicklog 和日报靠它识别）。"""
    m, s = divmod(rec.duration_s, 60)
    head = f"哭了 {m} 分 {s} 秒" if m else f"哭了 {s} 秒"
    parts = [f"cry {rec.duration_s}s"]
    if rec.actual:
        parts.append(f"actual={rec.actual}")
    if rec.predicted:
        parts.append(f"reason={rec.predicted}")
    if rec.clips:
        parts.append("clips=" + ",".join(rec.clips))
    if rec.context:
        parts.append("ctx=" + ",".join(f"{k}:{v:g}" for k, v in rec.context.items()))
    return f"{head}\n{CRY_MARK} · {' '.join(parts)} · 导入"


def to_babybuddy(rec, child_id: int) -> tuple[str, dict]:
    """BabyLens 记录 → (Baby Buddy 接口, 请求体)。"""
    iso = lambda t: t.isoformat()  # noqa: E731
    if rec.type == "sleep":
        body = {"child": child_id, "start": iso(rec.start), "end": iso(rec.end), "notes": rec.note}
        if rec.nap is not None:
            body["nap"] = rec.nap
        return "/api/sleep/", body
    if rec.type == "feed":
        inv_m = {v: k for k, v in METHODS.items()}
        inv_k = {v: k for k, v in MILKS.items()}
        return "/api/feedings/", {"child": child_id, "start": iso(rec.start), "end": iso(rec.end),
                                  "method": inv_m[rec.method], "type": inv_k[rec.milk],
                                  "amount": rec.amount_ml, "notes": rec.note}
    if rec.type == "diaper":
        return "/api/changes/", {"child": child_id, "time": iso(rec.time), "wet": rec.wet, "solid": rec.solid,
                                 "color": rec.color or "", "notes": rec.note}
    if rec.type == "pump":
        return "/api/pumping/", {"child": child_id, "start": iso(rec.start), "end": iso(rec.end),
                                 "amount": rec.amount_ml, "notes": rec.note}
    if rec.type == "cry":
        text = rec.note if CRY_MARK in rec.note else cry_note_text(rec)
        return "/api/notes/", {"child": child_id, "time": iso(rec.start), "note": text, "tags": ["哭闹"]}
    raise ValueError(rec.type)


def key(rec) -> tuple[str, str]:
    """去重用：同类型、开始时间（到分钟）相同算同一条。"""
    t = rec.time if rec.type == "diaper" else rec.start
    return rec.type, t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
