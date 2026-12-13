# BabyLens records format (`babylens.records` v1)

The data exchange format for BabyLens: export, import, and the daily backup each night (`data/exports/YYYY-MM-DD.json`). It doesn't depend on any backend; the Baby Buddy conversion lives in `quicklog/records.py`. Machine-readable definition: [`schema/babylens-records.v1.json`](schema/babylens-records.v1.json) (JSON Schema 2020-12).

```json
{
  "format": "babylens.records",
  "version": 1,
  "exported_at": "2026-12-13T06:45:00+11:00",
  "timezone": "Australia/Sydney",
  "child": {"name": "Mia", "birth_date": "2026-01-15"},
  "range": {"from": "2026-12-12", "to": "2026-12-12"},
  "records": [
    {"type": "sleep",  "start": "2026-12-12T23:15:00+11:00", "end": "2026-12-13T00:36:00+11:00", "nap": false, "source": "camera", "note": ""},
    {"type": "feed",   "start": "…", "end": "…", "method": "bottle", "milk": "breast_milk", "amount_ml": 90, "source": "manual", "note": ""},
    {"type": "diaper", "time": "…", "wet": true, "solid": true, "color": "yellow", "source": "camera", "note": ""},
    {"type": "pump",   "start": "…", "end": "…", "amount_ml": 120, "source": "manual", "note": ""},
    {"type": "cry",    "start": "…", "duration_s": 639, "predicted": "burping", "actual": "diaper",
                       "probability": 0.94, "clips": ["20261213-061947"], "context": {"feed": 15, "awake": 66, "diaper": 53, "age": 3.0},
                       "source": "camera", "note": "…"},
    {"type": "bath",   "time": "…", "source": "manual", "note": ""}
  ]
}
```

| Field | Notes |
|---|---|
| times | ISO 8601 with UTC offset (local time). A record belongs to the day of its `start` (`time` for diapers and baths), so daily files never overlap |
| `source` | `manual` (logged by a person), `camera` (babywatch), `backfill` (reconstructed from recordings), `import` |
| `ref` | Optional id in the system it came from (e.g. `babybuddy:sleep:68`); informational, ignored on import |
| `feed.method` | `bottle`, `left_breast`, `right_breast`, `both_breasts`, `parent_fed`, `self_fed` |
| `feed.milk` | `breast_milk`, `formula`, `fortified_breast_milk`, `solid_food` |
| `diaper.color` | `black`, `brown`, `gray`, `green`, `orange`, `red`, `white`, `yellow`, or `null` |
| `cry.predicted` / `cry.actual` | `hungry`, `burping`, `belly_pain`, `discomfort`, `tired`, `diaper`, `other`, `not_crying`; `actual` is the parent's correction (training label) |
| `bath` | A bath at `time`. Stored in Baby Buddy as a note tagged `洗澡` (it has no bath type). Added in v1 without a version bump: older BabyLens builds reject files that contain baths |
| `cry.context` | Care context when analysed: minutes since `feed` / `diaper`, minutes `awake`, `age` in weeks |

**API** (quicklog): `GET /api/export?day=YYYY-MM-DD` or `?from=…&to=…` (≤ 92 days) · `POST /api/import[?dry_run=true]` with the JSON as body → `{"created", "skipped", "errors": [{"index", "type", "error"}]}`.
Import is idempotent: a record whose type and start minute already exist is skipped, so the same file can be imported twice. Unknown fields or values are rejected (HTTP 422).
