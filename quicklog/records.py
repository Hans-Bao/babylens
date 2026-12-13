"""Conversion between the BabyLens unified record format (babylens.records v1) and Baby Buddy.

This is BabyLens's own backend-independent data format, used for import/export and daily backups;
it will also be used for migration when storage moves from Baby Buddy to our own database.
Format: docs/records-format.md,
JSON Schema: docs/schema/babylens-records.v1.json.

All times are ISO 8601 with a timezone offset (local time, e.g. 2026-12-13T05:43:00+11:00).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

FORMAT = "babylens.records"
VERSION = 1

# Baby Buddy <-> BabyLens values
METHODS = {"bottle": "bottle", "left breast": "left_breast", "right breast": "right_breast",
           "both breasts": "both_breasts", "parent fed": "parent_fed", "self fed": "self_fed"}
MILKS = {"breast milk": "breast_milk", "formula": "formula", "fortified breast milk": "fortified_breast_milk",
         "solid food": "solid_food"}
COLORS = ["black", "brown", "gray", "green", "orange", "red", "white", "yellow"]
CRY_LABELS = ["hungry", "burping", "belly_pain", "discomfort", "tired", "diaper", "other", "not_crying"]
CRY_MARK = "babywatch 哭声"
BATH_MARK = "quicklog 洗澡"   # bath notes written by quicklog


class _Rec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["manual", "camera", "backfill", "import"] = "manual"
    note: str = ""
    ref: str | None = None        # source-system id, e.g. "babybuddy:sleep:68" (ignored on import; for tracing)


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
    predicted: Literal[tuple(CRY_LABELS)] | None = None   # cause guessed by the system
    actual: Literal[tuple(CRY_LABELS)] | None = None      # actual cause confirmed by a parent
    clips: list[str] = []                                 # names of sound clips saved by babywatch
    context: dict[str, float] = {}                        # care log then (feed/awake/diaper minutes, age in weeks)
    probability: float | None = Field(None, ge=0, le=1)   # babycry's highest probability that it is crying


class Bath(_Rec):
    type: Literal["bath"]
    time: datetime


Record = Annotated[Union[Sleep, Feed, Diaper, Pump, Cry, Bath], Field(discriminator="type")]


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
    range: dict[str, str] | None = None     # {"from": "YYYY-MM-DD", "to": "YYYY-MM-DD"}, local dates, inclusive
    records: list[Record] = []


# ---------------------------------------------------------------- Baby Buddy → BabyLens

def _source(notes: str) -> str:
    if "补录" in notes:
        return "backfill"
    return "camera" if "babywatch" in notes else "manual"


def _local(v: str, tz) -> str:
    return datetime.fromisoformat(v).astimezone(tz).isoformat(timespec="seconds")


def from_babybuddy(kind: str, row: dict, tz) -> dict | None:
    """Convert a Baby Buddy row into a BabyLens record (dict). Returns None for unrecognised notes."""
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
        if BATH_MARK in text:
            return {"type": "bath", "time": _local(row["time"], tz), "source": "manual", "note": text, **base}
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
            rec["probability"] = int(prob.group(1)) / 100   # export only; not enforced in the schema
        for k in ("predicted", "actual"):
            if rec[k] not in CRY_LABELS:
                rec[k] = None
        return rec
    return None


# ---------------------------------------------------------------- BabyLens → Baby Buddy

def cry_note_text(rec: Cry) -> str:
    """Without an original note, build a crying note in babywatch's format (quicklog and the report rely on it)."""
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


BATH_TAG = "洗澡"


def bath_note_text() -> str:
    """Note text for a bath: a readable first line, then the marker quicklog and the report look for."""
    return f"洗澡 Bath\n{BATH_MARK}"


def to_babybuddy(rec, child_id: int) -> tuple[str, dict]:
    """BabyLens record -> (Baby Buddy endpoint, request body)."""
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
    if rec.type == "bath":
        text = rec.note if BATH_MARK in rec.note else bath_note_text()
        return "/api/notes/", {"child": child_id, "time": iso(rec.time), "note": text, "tags": [BATH_TAG]}
    raise ValueError(rec.type)


def key(rec) -> tuple[str, str]:
    """For de-duplication: same type and same start time (to the minute) count as the same record."""
    t = rec.time if rec.type in ("diaper", "bath") else rec.start
    return rec.type, t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")
