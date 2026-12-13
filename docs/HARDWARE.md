# Hardware buying guide

**English** | [中文](HARDWARE.zh-CN.md)

What to buy to run BabyLens, and what is optional. The reference deployment is a **Tapo C230 + a floor stand + a
Mac mini**; the recommendations below follow that setup.

> ⚠️ BabyLens is not a medical device or a safety monitor and does not replace adult supervision. Place the camera,
> stand and cables with your baby's safety first (see [Safe placement](#safe-placement)).

## 1. Pick a setup

| Setup | What you get | What you need |
|---|---|---|
| **A. Phone logging only** | One-tap logging of feeds, nappies, pumping and sleep; daily report | No new hardware: any always-on computer that runs Docker |
| **B. Recommended: camera auto-logging** | A, plus automatic sleep, nappy-change, feed-window and crying logs; live view and recording | **Tapo C230 + baby monitor floor stand**, plus an always-on computer |
| **C. Extension: dedicated server + long recording** | B, plus a month or more of continuous recording and 24/7 operation | B, plus a spare Mac mini (or a NAS / large drive) |

**Setup B** is enough for most families. Setup C is not required; do it if you have spare hardware.

## 2. Required hardware (setup B)

### 1. Camera: Tapo C230 (recommended)

| Requirement | Why |
|---|---|
| **PTZ + ONVIF + presets** | When the baby is lifted out of the cot, the camera turns to the changing table to detect nappy changes, then turns back. Without PTZ only sleep is logged |
| RTSP stream | Frigate pulls video and audio from it |
| Night vision (IR) | In-cot detection has to work at night |
| 2.4 GHz Wi-Fi | Tapo cameras only join 2.4 GHz |

- **Tapo C230** is the only tested model: 2880×1620 H.264 main stream with audio, ONVIF on port 2020, works out
  of the box.
- **Other Tapo PTZ models** (e.g. the C200 / C210 / C220 series) also support RTSP and ONVIF and should work, but are
  **untested**. Resolution, streams and audio format may differ; adjust `frigate/config.yml.template` as described
  in the README's *Adapting it to your setup*.
- **Fixed (non-PTZ) models**: set `TABLE_VISIT=0`. Only sleep and in-cot detection work; nappy changes and feed
  windows aren't logged automatically.
- **No microSD card needed** — recordings are kept on the server.

### 2. Baby monitor floor stand

A floor stand is recommended over a ceiling or wall mount: no drilling, fine for renters, and easy to reposition.

What to look for:

| Point | Notes |
|---|---|
| **Fits the C230** | Check the stand's tray or screw mount can hold the C230's base. Ask the seller if unsure, or add a universal adapter |
| **Height** | The camera should sit above the cot rail looking down so the whole mattress is in frame. Aim for one that extends past ~1.5 m |
| **Stable** | The stand sways when the camera pans. Choose a wide or heavy base, placed where the baby and pets can't reach it |
| **Cable management** | Ideally with a cable channel or clips so the power lead runs along the stand |

**Where to put it:** both presets must see clearly:
- the "cot" preset: the whole mattress, as large and complete as possible;
- the "changing table" preset: the whole changing mat, ideally with part of the cot at the edge of the frame (this
  is how put-downs are noticed).

So place the stand **between the cot and the changing table, nearer the cot**. Pan the camera in the Tapo app to
check both views before settling on a spot.

### 3. An always-on computer (server)

Video analysis runs on your own computer; video never leaves your home. **No GPU needed.**

| Requirement | Notes |
|---|---|
| CPU / RAM | 4+ cores, 8 GB+ RAM |
| OS | Anything that runs Docker: macOS (Docker Desktop), Linux, Windows (WSL2) |
| Always on | Must not sleep, and should power back on after an outage |
| Disk | Continuous recording is about 5 GB/day (C230 main stream). Keeping 7 days needs ~50 GB free |

An existing Mac or PC is fine to start with; the reference deployment uses a Mac mini (Apple Silicon).

### 4. Network

- **2.4 GHz Wi-Fi** with a stable signal where the camera is;
- a router that supports **DHCP reservation** (fixed IP for the camera);
- camera and server on the same LAN.

## 3. Extension (optional, setup C)

### Spare Mac mini: dedicated server + recording storage

A spare Mac mini can run BabyLens full time and store recordings (effectively your own NAS):

- runs 24/7 without tying up your everyday computer;
- add an external drive (SSD or HDD) for recordings. At about 5.4 GB/day, 30 days of continuous recording is
  ~160 GB; keeping motion clips for 60 days as in the reference config needs up to ~320 GB;
- if you already have a NAS, mount its share on the server and point `FRIGATE_MEDIA_DIR` in `.env` at it (don't put
  Frigate's database on a network share).

Mac setup (no sleep, auto-login, auto-mounting the NAS) is in [INSTALL.md](INSTALL.md) stage 0 (Chinese).

### Other optional accessories

| Accessory | Reference model | Purpose |
|---|---|---|
| Zigbee coordinator | SMLIGHT SLZB-06P7U | Hub for the Zigbee devices below |
| Wireless buttons | Sonoff SNZB-01P | Bedside one-press logging of feeds or changes (automation set up by you in Home Assistant) |
| Temperature / humidity sensor | Sonoff SNZB-02D | Alerts when the nursery is too hot or cold |
| Smart plug | Tapo P110M | Night light, white-noise machine, fan |

These connect through Home Assistant; wiring and pairing are in [INSTALL.md](INSTALL.md) stages 5–6.

### Remote access

Install Tailscale (free) on the server and your phone to log and watch from anywhere. **Do not** port-forward on
your router.

## 4. Safe placement

- Keep the camera, stand and **every cable** out of the baby's reach, at least 1 m from the cot. Re-check once the
  baby can stand and grab.
- The stand must be stable and not somewhere the baby can crawl to and pull over.
- Never mount the camera on the cot or hang it on the cot rail.
- The camera sees the baby during nappy changes: snapshots are kept in `data/babywatch/table/`. Clean them up
  regularly and never share them.

## 5. Shopping checklist

**Setup B (recommended)**

- [ ] Tapo C230 PTZ camera
- [ ] Baby monitor floor stand (fits the C230, extends past ~1.5 m, stable base)
- [ ] An always-on computer that runs Docker (4 cores / 8 GB+; an existing one is fine)
- [ ] Router with 2.4 GHz Wi-Fi and DHCP reservation (most home routers have both)

**Setup C adds**

- [ ] A spare Mac mini (or other small PC) as a dedicated server
- [ ] External drive or NAS for recordings (200 GB+ for 30 days of continuous recording)
- [ ] (Optional) Zigbee coordinator, buttons, temperature sensor, smart plug

Once you have everything, deploy with the [README quick start](../README.md#quick-start), then set up presets and
regions as in [Calibration](../README.md#calibration-presets-and-regions).
