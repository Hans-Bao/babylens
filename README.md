# BabyLens

**English** | [中文](README.zh-CN.md)

Local-first AI baby monitor. A PTZ camera auto-logs sleep, nappy changes and feeds into
[Baby Buddy](https://github.com/babybuddy/babybuddy), with a one-tap phone log and age-based daily reports.
Built on Frigate, MQTT and Home Assistant. Runs on your own server — video never leaves your home.

> 🤖 **Want a guided setup?** The [BabyLens skill on Agensi](https://www.agensi.io/skills/babylens) has your AI
> agent (Claude Code, Codex, Cursor and others) walk you through hardware, install, camera calibration and Tailscale
> remote access, checking each stage before moving on. The code in this repository stays free and MIT-licensed.

> ⚠️ **Safety notice.** BabyLens is not a medical device or a safety monitor and does not replace adult
> supervision. Detection can be wrong or miss events, and it stops working when power or the network fails.
> Always follow safe-sleep guidelines.

## Features

- **Automatic sleep logging** — recognises whether the baby is in the cot, then uses cot motion and Frigate's
  cry detection to work out falling asleep and waking up.
- **Automatic nappy-change logging** — when the baby is lifted out, the PTZ camera turns to the changing table
  and logs each change it sees (a parent confirms wet / dirty with one tap).
- **Automatic feed windows** — neither in the cot nor on the changing table = feeding / burping. The time window
  is logged when the baby is put back down; a parent fills in the amount.
- **Cry detection and logging** — Frigate's YAMNet hears when crying starts and stops; the optional [babycry](https://github.com/Hans-Bao/babycry) add-on confirms it is really a baby crying and suggests likely reasons from the care log (time since last feed, awake time, nappy). Each episode becomes a "crying" note in Baby Buddy.
- **Quick-log phone page** (`quicklog`) — one tap to log feeds, nappies, pumping, sleep and baths; Chinese / English;
  merges with camera records instead of duplicating them.
- **Daily report** — sleep, feeds and nappies compared with published reference ranges for the baby's age
  (a general reference only, not medical advice), a 7-day sleep trend, and sourced age notes.
- **Live view, recording and cry detection** (Frigate), plus Home Assistant sensors and switches.

> This repository was extracted from a real home deployment. All passwords, keys, IPs, host names and baby
> details have been removed; you fill in your own in `.env`.

## Screenshots

Demo data, phone-sized (390 px). Chinese versions: [`docs/screenshots/`](docs/screenshots/).

| Quick log | Last 24 hours | Daily report |
|---|---|---|
| <img src="docs/screenshots/quicklog-home-en.png" width="260"> | <img src="docs/screenshots/quicklog-recent-en.png" width="260"> | <img src="docs/screenshots/report-en.png" width="260"> |

- **Quick log** — top line shows where the baby is right now (from the camera: cot / changing table / feeding & burping).
  Tap once to log; camera records are tagged "Camera" and can be confirmed or completed later.
- **Daily report** — the day against the published reference range for the baby's age, a 7-day sleep chart and sourced notes.

## Contents

1. [Screenshots](#screenshots)
1. [Architecture](#architecture)
2. [Requirements](#requirements)
3. [Quick start](#quick-start)
4. [Configuration](#configuration-env)
5. [Calibration](#calibration-presets-and-regions)
6. [Services and interfaces](#services-and-interfaces)
7. [How it works](#how-it-works)
8. [Adapting it to your setup](#adapting-it-to-your-setup)
9. [Tests and tuning tools](#tests-and-tuning-tools)
10. [Operations](#operations)
11. [Security and privacy](#security-and-privacy)
12. [Known limitations](#known-limitations)
13. [Repository layout](#repository-layout)
14. [License](#license)

---

## Architecture

```
 PTZ camera ──RTSP──▶ Frigate ──────────────▶ recordings (local disk / NAS)
 (ONVIF PTZ)            │ re-streams sub-stream      cry detection ──MQTT──┐
     ▲                  ▼                                                   │
     │  presets    babywatch ◀──────────────────────────────────────────────┘
     └───MQTT──── (in-cot detection, sleep, changing table, whereabouts)
                        │ REST API writes records     │ MQTT state / switches
                        ▼                             ▼
                   Baby Buddy ◀── quicklog       Home Assistant
                   (record store)  (phone log,   (dashboards, automations)
                                    daily report)
```

| Service | Role | Source |
|---|---|---|
| `frigate` | Camera ingest, recording, live view, cry detection, PTZ control | Official image |
| `mosquitto` | MQTT message bus | Official image |
| `babywatch` | This project: video inference (in cot, sleep, nappy changes, feed windows) and record writing | `babywatch/` |
| `babybuddy` | Record database and web UI | linuxserver image + bilingual locale in `babybuddy-locale/` |
| `quicklog` | This project: phone quick-log page, daily report and JSON import/export | `quicklog/` |
| `homeassistant` | Dashboards and automations (optional) | Official image |
| `zigbee2mqtt` | Zigbee buttons, temperature sensors (optional, starts only with `COMPOSE_PROFILES=zigbee`) | Official image |

Baby Buddy + quicklog alone are enough for manual logging. Automatic logging needs Frigate + Mosquitto +
babywatch. Home Assistant and Zigbee are optional.

## Requirements

| Item | Requirement | Reference deployment |
|---|---|---|
| Server | Always-on machine that runs Docker, 4+ cores / 8 GB+ RAM. babywatch runs on CPU; no GPU needed | Mac mini (Apple Silicon) + Docker Desktop |
| Camera | RTSP. The changing-table features also need **PTZ + ONVIF + presets** | TP-Link Tapo C230 |
| Placement | The "cot" preset shows the whole cot; the "changing table" preset shows the changing mat, ideally with part of the cot at the edge of the frame | — |
| Storage | Continuous recording ≈ 5 GB/day (2.8K main stream); size for your retention | External SSD / NAS |
| Network | Camera and server on the same LAN, camera on a fixed IP | DHCP reservation |
| Remote access (optional) | Tailscale or another VPN. **Do not** port-forward to the internet | Tailscale |

What to buy, with a floor-stand placement guide and an optional spare-Mac-mini setup: [`docs/HARDWARE.md`](docs/HARDWARE.md).

## Quick start

### 1. Try the logging app (no camera needed)

```bash
cp .env.mock .env
docker compose up -d babybuddy quicklog
```

1. Open `http://<server-ip>:8000`, sign in with `admin / admin`, **change the password immediately**, and add your baby.
2. In user settings, set your **time zone** (new accounts default to UTC) and generate an **API key**.
3. Put the key in `.env` as `BABYBUDDY_API_KEY`, then `docker compose up -d quicklog`.
4. On your phone open `http://<server-ip>:8090` and add it to the home screen.

### 2. Full deployment

```bash
cp .env.example .env                 # fill it in; the 【必填】 (required) fields must be set
python3 scripts/render_config.py     # renders frigate/config.yml from .env
docker compose up -d --build
```

Then, in order:

1. **Baby Buddy** — as steps 1–3 above.
2. **Camera** — create an RTSP/ONVIF account in the camera app (put it in `.env`) and save two presets, `婴儿床`
   (cot) and `尿布台` (changing table). Rename them via `PRESET_CRIB` / `PRESET_TABLE` if you like. After saving
   presets, `docker compose restart frigate` so Frigate picks them up.
3. **Frigate** — open `https://<server-ip>:8971`; the first admin password is in `docker compose logs frigate`.
   Check the live view works.
4. **Calibrate** — see [Calibration](#calibration-presets-and-regions).
5. **Home Assistant (optional)** — `http://<server-ip>:8123` → add the MQTT integration with host `mosquitto`,
   port `1883`. babywatch's sensors and switches appear automatically.
6. **Verify** — `docker compose logs -f babywatch`, then put the baby in / lift the baby out of the cot. You
   should see "确认宝宝在婴儿床上" (baby confirmed in cot), "转到尿布台" (turning to changing table) and
   "宝宝在：…" (baby is at: …).

A step-by-step build log (including Zigbee, smart plugs and HACS) is in [`docs/INSTALL.md`](docs/INSTALL.md)
(Chinese).

### 3. Before you publish your fork

```bash
python3 scripts/check_secrets.py . --deny "your baby's name" "your-hostname"
```

## Configuration (`.env`)

All settings live in `.env`. `.env.example` is the annotated template; `.env.mock` is a fake config that runs as-is.

| Variable | Required | Default | Description |
|---|---|---|---|
| `TZ` | ✓ | — | Time zone, e.g. `Australia/Sydney` |
| `FRIGATE_MEDIA_DIR` | ✓ | — | Recordings directory |
| `BABYBUDDY_ORIGINS` | ✓ | — | Full URLs used to reach Baby Buddy, comma-separated (Django CSRF) |
| `CAMERA_USER` / `CAMERA_PASSWORD` | ✓ | — | Camera RTSP / ONVIF account |
| `CAMERA_HOST` | ✓ | — | Camera IP (Frigate streams; babywatch reads PTZ position) |
| `ONVIF_PORT` | | `2020` | 2020 on Tapo; 80 on most other brands |
| `HOST_LAN_IP` | ✓ | — | Server LAN IP (Frigate WebRTC candidate) |
| `HOST_TAILSCALE_IP` | | empty | Server Tailscale IP; omitted when empty |
| `BABYBUDDY_API_KEY` | recommended | empty | Empty = babywatch only publishes MQTT; quicklog won't work |
| `BABYBUDDY_CHILD_ID` | | `1` | Child id in Baby Buddy |
| `CRIB_ROI` | | `0,0,1,1` | Cot region in the frame, `x,y,w,h` as 0–1 fractions |
| `BABYWATCH_LOG_SLEEP` | | `1` | Write sleep records |
| `TABLE_VISIT` | | `1` | Turn to the changing table when the baby leaves the cot; `0` for fixed cameras |
| `PRESET_CRIB` / `PRESET_TABLE` | | `婴儿床` / `尿布台` | Preset names, exactly as saved in the camera |
| `TABLE_ROI` | | `0.38,0.2,0.4,0.8` | Changing-mat region in the changing-table view |
| `TABLE_CRIB_ROI` | | `0,0,0.25,1` | The bit of cot visible in the changing-table view (detects put-downs) |
| `BABYWATCH_LOG_DIAPER` / `BABYWATCH_LOG_FEED` | | `1` | Write nappy-change / feed-window records |
| `BABYWATCH_LOG_CRY` | | `1` | Write crying episodes as Baby Buddy notes |
| `BABYCRY_SRC` | | (none) | Source directory of the optional babycry add-on; empty = not installed |
| `QUICKLOG_PIN` | | empty | PIN for the quick-log page |
| `COMPOSE_PROFILES` / `ZIGBEE_*` | | — | Enable Zigbee2MQTT |

Rarely changed babywatch variables (`SAMPLE_INTERVAL`, `PRESENCE_INTERVAL`, `STREAM_URL`, `FRIGATE_CAMERA`,
`VISIT_DIR`) are at the top of `babywatch/app.py`.

**Frigate config.** `frigate/config.yml` is rendered from `frigate/config.yml.template` by
`scripts/render_config.py`. The camera password never lands in that file — the template uses
`{FRIGATE_RTSP_USER}` / `{FRIGATE_RTSP_PASSWORD}`, which Frigate reads from the environment at runtime. After
changing IPs in `.env`, re-run the script and `docker compose restart frigate`.

## Calibration: presets and regions

Detection accuracy mostly depends on this step.

1. **Cot preset** — make the cot as large and complete in the frame as possible. Take a snapshot in Frigate,
   measure the mattress as a fraction of the frame and set `CRIB_ROI` (e.g. `0.3,0.15,0.6,0.8`). Don't move the
   camera casually afterwards; use the preset to return.
2. **Changing-table preset** — the whole mat in frame; set `TABLE_ROI`. If one edge of the frame shows part of the
   cot, set that strip as `TABLE_CRIB_ROI` — babywatch uses it to notice a parent putting the baby back. Without
   it, put-downs are still caught by the 20-minute cot check and the 1.5-hour timeout.
3. `docker compose up -d babywatch`.
4. For the first few days, compare the automatic records with the recordings once a day; use the
   [tools](#tests-and-tuning-tools) to investigate anything wrong.

## Services and interfaces

| Service | URL | Notes |
|---|---|---|
| quicklog | `http://<server-ip>:8090` | Phone logging; `/report` is the daily report |
| Baby Buddy | `http://<server-ip>:8000` | Default `admin / admin` — change it on first login |
| Frigate | `https://<server-ip>:8971` | Self-signed certificate, with login |
| Home Assistant | `http://<server-ip>:8123` | |
| Zigbee2MQTT | `http://<server-ip>:8080` | Optional |
| MQTT | `127.0.0.1:1883` | Bound to localhost only |

**MQTT topics (babywatch)**

| Topic | Direction | Payload |
|---|---|---|
| `babywatch/state` | publish | `away` / `awake` / `asleep` |
| `babywatch/activity`, `babywatch/presence` | publish | Cot activity, in-cot confidence (%) |
| `babywatch/in_crib/state`, `/set` | publish / subscribe | Baby in cot; `ON` / `OFF` to correct manually |
| `babywatch/where` | publish | `{"where": "crib|table|arms", "label": …, "since": ISO time}` |
| `babywatch/table/state`, `/set` | publish / subscribe | Camera facing the changing table; `ON` turns there, `OFF` turns back |
| `frigate/<camera>/ptz` | sent by babywatch | `preset_<name>` moves the camera |

Home Assistant MQTT discovery creates sensors (baby state, cot activity, in-cot confidence, whereabouts) and
switches (baby in cot, camera on changing table). Entity names are in Chinese by default; see
[Adapting](#adapting-it-to-your-setup).

**quicklog API** — `GET /api/state`, `GET /api/report?day=YYYY-MM-DD`, plus write endpoints for feeds, nappies,
pumping, sleep and baths (see `quicklog/app.py`). With a PIN set, send an `X-Pin` header; `X-Lang: en` returns English
error messages.

## How it works

### In-cot detection

- Every 60 s, **YOLOX-S + YuNet** (person + face) score the `CRIB_ROI`.
- **A baby can't climb out on their own**: the cot is only marked empty after "an adult reaches in + the cot
  changes noticeably afterwards (≥ 12 %)", and the larger **YOLOX-X** model must confirm nobody is there.
  YOLOX-X still finds swaddled babies, side faces and babies under night IR (measured: median 0.74 in the cot,
  ≤ 0.01 when empty). Tucking in or leaning over to look doesn't trigger a false "empty".
- State is saved in `data/babywatch/where.json` and `sleep.json` and restored on restart.

### Sleep

- While the baby is in the cot, frames are compared every 0.5 s and combined with Frigate's cry events: quiet for
  a while → asleep; clear movement or crying → awake.
- Only sleeps ≥ 20 min are written (note: "babywatch 自动记录"). Nap vs night follows Baby Buddy's site settings.

### Changing table and nappy changes

```
in cot ──lifted out──▶ turn to table, "glance" (≤ 15 min) ──▶ back to cot, 30 s check
                                                            ├─ baby seen → just tucking in, stay on cot
                                                            └─ cot empty → back to table and "stay"
stay:  person on the mat (score ≥ 0.5) for ≥ 60 s = one nappy change (checked every 5 s, one miss allowed)
       big change in the cot strip at the frame edge → back to cot to confirm the put-down
         (baby recognised or cot clearly changed within 3 min)
       peek at the cot every 20 min; after 1.5 h out of the cot, return regardless
```

- Changes are logged as "wet" with a note containing "尿布台摄像头"; nothing is written if a record already exists
  within ±20 min.
- When a parent taps wet / dirty / both in quicklog within 20 min, **that record is updated** instead of adding a
  new one; undo restores it.
- During each table visit a frame is saved every 5 s to `data/babywatch/table/<time>/`, with results in
  `visits.jsonl`, for review.

### Whereabouts and feed windows

- Three places: cot, changing table, neither (= feeding / burping).
- On put-down, the time out of the cot is split around nappy changes; the segment containing a manually logged
  bottle (else the longest) is used if it lasts 10 min – 1.5 h:
  an instant bottle record gets start / end times; an existing timed feed is left alone; otherwise a bottle feed
  with an empty amount is created.
- Tapping an amount in quicklog later fills that record. A bottle can also be started with "no amount" and the
  amount added when finished.

### Crying

- Frigate's audio model decides when crying starts and stops (always on, few false alarms). 4 s after it starts and
  every 30 s after that, babywatch sends the last 6 s of audio to **babycry** to confirm it is a baby crying and to rank
  likely reasons. babycry's own validation: cry vs not-cry AUC 0.98; *why* a baby cries cannot be told from sound alone
  (no better than chance), so reasons come mainly from the care log and are shown as hints, not diagnoses.
- Pauses under 2 min count as one episode. When it ends, a note tagged `哭闹` ("crying") is written to Baby Buddy;
  episodes babycry never confirms (adults talking, TV) are skipped. quicklog lists them (😭) and the daily report
  counts episodes, total / longest duration and night-time crying. Home Assistant gets a "baby crying" binary sensor.
- **Correct the reason (training data)** — tap a crying entry in quicklog and pick what it really was (hungry, burping, tummy pain, settling, tired, other, or *not the baby crying*). The label is written back to the Baby Buddy note (`actual=…`) and that episode's analysed clips are copied to `data/babywatch/cry_dataset/` with a `labels.jsonl` line (actual vs predicted reason, care context, clip names) for retraining babycry. Labelled clips are kept; the daily report reminds you of unlabelled episodes.
- **babycry is an optional add-on.** Without it (the default), crying is still logged from Frigate's detection, but
  without confirmation or reason hints (correcting the reason still works). To enable it:
  `git clone https://github.com/Hans-Bao/babycry ../babycry`, set `BABYCRY_SRC=../babycry` in `.env`, then
  `docker compose build babywatch && docker compose up -d babywatch`. Analysed clips are kept
  14 days in `data/babywatch/cry/`.
- Frigate's audio detection can be switched off at runtime and **stays off across restarts** — if no crying is ever
  logged, check that MQTT `frigate/<camera>/audio/state` is `ON`.

### Daily report

`quicklog/app.py` computes the day's figures; `quicklog/guide.py` holds published reference ranges for the baby's
age, each with a source. The report labels them as a general reference only, not medical advice, and does not tell
parents to seek care. When fewer records than the published range were logged, it says they may not all have been
logged. An unfinished day isn't compared on totals.

## Adapting it to your setup

| Your situation | What to change |
|---|---|
| **Not a Tapo camera** | RTSP paths (`/stream1`, `/stream2` on Tapo) and audio settings in `frigate/config.yml.template`; `ONVIF_PORT` in `.env`. PTZ position uses standard ONVIF `GetStatus` / `GetPresets` (`babywatch/ptz.py`); the profile defaults to `profile_1` and may differ by brand |
| **Fixed camera (no PTZ)** | `TABLE_VISIT=0`. Sleep and in-cot detection work; nappy changes and feed windows aren't logged automatically |
| **Two cameras** (cot + changing table) | Code change needed: babywatch assumes one camera switching between presets (`TableVisit` in `babywatch/diaper.py`). Read the table from a second stream and drop the turning logic |
| **Camera not called `nursery`** | Camera and go2rtc stream names in `frigate/config.yml.template`; `STREAM_URL` and `FRIGATE_CAMERA` for babywatch in `docker-compose.yml` |
| **Outside Australia** | Pick your region on the phone page (or `REGION=` in `.env`): the report then lists that region's feeding guides and contact numbers from `quicklog/regions.json` (42 regions, each item with the page it was verified on). Reference ranges in `quicklog/guide.py` follow Australian public sources and are labelled as a general reference only, not medical advice; the immunisation schedule is shown for Australia only, as dates on that schedule. Add or correct a region for your own install in `data/babylens/regions.local.json` (same shape; kept across updates), or upstream in `regions.json`, **keeping a source link on every item** |
| **Language** | quicklog ships Chinese / English (`I18N` in `quicklog/static/app.js`). babywatch logs, Home Assistant entity names and Baby Buddy notes are Chinese — change them in `babywatch/app.py` |
| **Not using Baby Buddy** | babywatch writes records in the `log_*` functions of `babywatch/app.py`; quicklog uses Baby Buddy's REST API. Swap in your record system's API |
| **Server isn't a Mac** | No change needed; on Linux you can enable hardware decoding in Frigate |
| **Baby is older** | After ~3 months (no swaddle, rolling) detection gets easier; re-check thresholds with `babywatch/tools/eval_presence.py` |

## Tests and tuning tools

```bash
# babywatch unit tests (no camera needed)
cd babywatch && uv run --no-project --with-requirements requirements.txt --with pytest pytest -q tests

# quicklog integration tests: need a THROWAWAY Baby Buddy (tests wipe its records)
docker run -d --name bb-test -p 18000:8000 ghcr.io/linuxserver/babybuddy:latest
BABYBUDDY_URL=http://127.0.0.1:18000 BABYBUDDY_API_KEY=<test-instance key> BABYBUDDY_CHILD_ID=1 \
  uv run --no-project --with-requirements quicklog/requirements.txt --with pytest pytest -q quicklog/tests
```

| Tool | Purpose |
|---|---|
| `babywatch/tools/replay.py` | Replay a recording through babywatch's logic and see which sleeps it would write |
| `babywatch/tools/eval_presence.py` | Measure in-cot detection accuracy on labelled snapshots |
| `scripts/check_secrets.py` | Scan for secrets before sharing / committing |
| `scripts/render_config.py --check` | Check that `.env` renders a valid Frigate config |

Usage is documented at the top of each file.

## Operations

| Task | How |
|---|---|
| Follow decisions | `docker compose logs -f babywatch`; key lines: `确认宝宝在婴儿床上`, `转到尿布台`, `已写入 Baby Buddy`, `宝宝在：` |
| Wrong detection | Edit / delete the record in quicklog or Baby Buddy; fix in-cot state with the Home Assistant "baby in cot" switch or MQTT `babywatch/in_crib/set` |
| Restart babywatch | State is restored; avoid restarting while the camera faces the changing table (change split points aren't persisted) |
| Upgrade | `docker compose pull && docker compose up -d --build`; rebuild the Baby Buddy locale after upgrading Baby Buddy ([`docs/USAGE.md`](docs/USAGE.md) §1) |
| Backup | `.env`, `data/` (Baby Buddy DB in `data/babybuddy/`), `frigate/config.yml`, `zigbee2mqtt/`; copy `db.sqlite3` before editing it |
| Disk | Recording retention is in the `record` section of `frigate/config.yml.template` |

## Security and privacy

- **Never expose these ports to the internet.** Use Tailscale / WireGuard or another VPN for remote access.
- `.env` holds the camera password and API key and is git-ignored; run `scripts/check_secrets.py` before sharing.
- All inference runs locally on the CPU; models are downloaded at image build time with SHA-256 verification
  (`babywatch/Dockerfile`).
- `data/babywatch/table/` stores changing-table snapshots of your baby. Clean it up periodically and never share it.
- Baby Buddy's default `admin / admin` must be changed on first login; give each carer their own account.
- MQTT listens on `127.0.0.1` with anonymous access; enable authentication before exposing it to the LAN.

## Known limitations

- The camera can't tell wet from dirty: changes are logged as "wet" until a parent confirms.
- It can't tell soothing from feeding: time out of the cot is logged as a feed window — delete it if it wasn't. A
  bath logged in quicklog (before the baby goes back in the cot) keeps that stretch from being logged as a feed.
- YOLOX-X also detects adults: an adult leaning over the cot for a long time may be taken for the baby.
- The changing-table view only shows part of the cot: a put-down on the hidden side is found by the 20-minute peek.
- The daily report compares logs with published reference ranges. That comparison is a general reference only, **not medical advice**.

## Repository layout

```
.
├── README.md / README.zh-CN.md
├── LICENSE
├── .env.example                  config template (real deployments)
├── .env.mock                     fake config (try-out, self-checks)
├── docker-compose.yml
├── frigate/config.yml.template   → scripts/render_config.py renders frigate/config.yml
├── mosquitto/mosquitto.conf
├── zigbee2mqtt/configuration.yaml   gets real network keys on first start — don't commit it after that
├── babywatch/                    video inference service
│   ├── app.py                    main loop, MQTT, Baby Buddy writes
│   ├── detector.py               motion scoring, sleep state machine
│   ├── presence.py               in-cot detection (YOLOX-S / YuNet / YOLOX-X), cot change detection
│   ├── diaper.py                 changing-table state machine, nappy-change detection, whereabouts
│   ├── ptz.py                    ONVIF PTZ position and presets
│   └── tests/  tools/
├── quicklog/                     phone logging + daily report (FastAPI)
│   └── app.py  guide.py  static/  tests/
├── babybuddy-locale/             bilingual Chinese/English locale for Baby Buddy + build script
├── scripts/                      render_config.py, check_secrets.py
└── docs/
    ├── INSTALL.md                staged install log (Chinese)
    └── USAGE.md                  quick log, changing-table camera, daily report (Chinese)
```

## License

[MIT](LICENSE). Files in `babybuddy-locale/` derived from Baby Buddy's translations remain under Baby Buddy's
BSD-2-Clause license (see `babybuddy-locale/LICENSE-BabyBuddy`).

Third-party components run as their own images under their own licenses: Frigate (MIT), Baby Buddy
(BSD-2-Clause), Home Assistant (Apache-2.0), Eclipse Mosquitto (EPL-2.0), Zigbee2MQTT (GPL-3.0). Models:
YOLOX (Apache-2.0, Megvii), OpenCV Model Zoo YOLOX-S (Apache-2.0) and YuNet (MIT).
