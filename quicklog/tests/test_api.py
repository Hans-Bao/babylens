"""quicklog integration tests: need a **throwaway** Baby Buddy instance (never point this at real data).

    BABYBUDDY_URL=http://127.0.0.1:18000 BABYBUDDY_API_KEY=... BABYBUDDY_CHILD_ID=1 \
        uv run --no-project --with-requirements quicklog/requirements.txt --with pytest pytest -q quicklog/tests

Before each test the child's feedings, nappy changes, sleeps, pumping, notes and timers are wiped.
"""

import importlib
import os
import sys
import time
from pathlib import Path

import httpx
import pytest

if not os.environ.get("BABYBUDDY_API_KEY") or "babybuddy:8000" in os.environ.get("BABYBUDDY_URL", "babybuddy:8000"):
    pytest.skip("需要指向一次性 Baby Buddy 实例的环境变量", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
BB = httpx.Client(base_url=os.environ["BABYBUDDY_URL"], timeout=20,
                  headers={"Authorization": f"Token {os.environ['BABYBUDDY_API_KEY']}"})


def wipe():
    for kind in ("feedings", "changes", "sleep", "pumping", "timers", "notes"):
        for row in BB.get(f"/api/{kind}/", params={"limit": 500}).json()["results"]:
            BB.delete(f"/api/{kind}/{row['id']}/").raise_for_status()


@pytest.fixture
def client(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.delenv("QUICKLOG_PIN", raising=False)
    import app as quicklog
    importlib.reload(quicklog)
    wipe()
    with TestClient(quicklog.app) as c:
        yield c
    wipe()


def ok(resp):
    assert resp.status_code < 400, resp.text
    return resp.json()


def test_page_and_empty_state(client):
    assert client.get("/").status_code == 200
    assert "宝宝记录" in client.get("/").text
    s = ok(client.get("/api/state"))
    assert s["child"]["name"]
    assert s["recent"] == [] and s["timers"] == []
    assert s["today"] == {"feedings": 0, "wet": 0, "solid": 0, "sleep_seconds": 0, "pumps": 0, "pump_ml": 0, "cries": 0,
                          "cry_seconds": 0, "baths": 0}
    assert s["next_side"] is None


def test_diaper_wet_poop_color_and_undo(client):
    wet = ok(client.post("/api/diaper", json={"wet": True}))
    poop = ok(client.post("/api/diaper", json={"solid": True, "minutes_ago": 15}))
    ok(client.patch(f"/api/diaper/{poop['id']}/color", json={"color": "yellow"}))

    s = ok(client.get("/api/state"))
    assert s["today"]["wet"] == 1 and s["today"]["solid"] == 1
    assert s["last"]["change"]["id"] == wet["id"]          # newest is the "now" one
    row = next(r for r in s["recent"] if r["id"] == poop["id"])
    assert row["color"] == "yellow"

    ok(client.delete(f"/api/entry/changes/{wet['id']}"))
    assert ok(client.get("/api/state"))["today"]["wet"] == 0


def test_diaper_validation(client):
    assert client.post("/api/diaper", json={}).status_code == 400
    assert client.post("/api/diaper", json={"solid": True, "color": "purple"}).status_code == 400


def test_bottle_feed(client):
    f = ok(client.post("/api/feed/bottle", json={"milk": "formula", "amount": 90, "minutes_ago": 30}))
    assert f["method"] == "bottle" and f["type"] == "formula" and f["amount"] == 90
    s = ok(client.get("/api/state"))
    assert s["today"]["feedings"] == 1
    assert s["last"]["feeding"]["id"] == f["id"]
    assert client.post("/api/feed/bottle", json={"milk": "juice", "amount": 90}).status_code == 400
    assert client.post("/api/feed/bottle", json={"amount": -5}).status_code == 422   # 0 = no amount, valid


def test_breastfeed_single_side_and_next_side(client):
    t = ok(client.post("/api/feed/start", json={"side": "left"}))
    assert client.post("/api/feed/start", json={"side": "right"}).status_code == 409   # only one allowed
    s = ok(client.get("/api/state"))
    assert s["timers"][0]["kind"] == "feed" and s["timers"][0]["sides"] == ["left"]
    time.sleep(1.1)
    f = ok(client.post("/api/feed/finish", json={"timer_id": t["id"]}))
    assert f["method"] == "left breast" and f["type"] == "breast milk"
    s = ok(client.get("/api/state"))
    assert s["timers"] == []                 # Baby Buddy deletes timers converted to records
    assert s["next_side"] == "right"


def test_breastfeed_switch_sides(client):
    t = ok(client.post("/api/feed/start", json={"side": "right"}))
    ok(client.post("/api/feed/switch", json={"timer_id": t["id"], "side": "left"}))
    ok(client.post("/api/feed/switch", json={"timer_id": t["id"], "side": "left"}))   # repeated taps don't log twice
    s = ok(client.get("/api/state"))
    assert s["timers"][0]["sides"] == ["right", "left"]
    time.sleep(1.1)
    f = ok(client.post("/api/feed/finish", json={"timer_id": t["id"]}))
    assert f["method"] == "both breasts"
    assert f["notes"] == "quicklog 右→左"
    assert ok(client.get("/api/state"))["next_side"] == "right"   # last feed ended on the left


def test_cancel_timer_creates_nothing(client):
    t = ok(client.post("/api/feed/start", json={"side": "left"}))
    ok(client.delete(f"/api/timer/{t['id']}"))
    s = ok(client.get("/api/state"))
    assert s["timers"] == [] and s["recent"] == []


def test_sleep_timer_backdated(client):
    t = ok(client.post("/api/sleep/start", json={"minutes_ago": 30}))
    assert client.post("/api/sleep/start", json={}).status_code == 409
    sl = ok(client.post("/api/sleep/finish", json={"timer_id": t["id"]}))
    s = ok(client.get("/api/state"))
    assert s["timers"] == []
    assert s["last"]["sleep"]["id"] == sl["id"]
    # Started 30 minutes ago; just after midnight only today's part counts
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Australia/Sydney"))
    expected = min(30 * 60, (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds())
    assert abs(s["today"]["sleep_seconds"] - expected) <= 60


def test_overlapping_manual_sleep_is_merged(client):
    t = ok(client.post("/api/sleep/start", json={"minutes_ago": 20}))
    first = ok(client.post("/api/sleep/finish", json={"timer_id": t["id"]}))
    t2 = ok(client.post("/api/sleep/start", json={"minutes_ago": 10}))    # overlaps the previous one
    merged = ok(client.post("/api/sleep/finish", json={"timer_id": t2["id"]}))
    rows = BB.get("/api/sleep/", params={"limit": 50}).json()["results"]
    assert [r["id"] for r in rows] == [merged["id"]]
    assert merged["start"] == first["start"]


def test_sleep_finish_merges_auto_records(client):
    """babywatch auto-logged two stretches during the timer; tapping "awake" should merge them into one
    continuous sleep."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    auto = []
    for a, b in ((70, 40), (39, 10)):          # 70-40 and 39-10 min ago; first starts before the timer
        auto.append(BB.post("/api/sleep/", json={
            "child": int(os.environ.get("BABYBUDDY_CHILD_ID", 1)),
            "start": (now - timedelta(minutes=a)).isoformat(),
            "end": (now - timedelta(minutes=b)).isoformat(),
            "notes": "babywatch 自动记录"}).json()["id"])
    t = ok(client.post("/api/sleep/start", json={"minutes_ago": 45}))
    sl = ok(client.post("/api/sleep/finish", json={"timer_id": t["id"]}))
    assert "合并了 2 段" in sl["notes"]
    rows = BB.get("/api/sleep/", params={"limit": 50}).json()["results"]
    assert [r["id"] for r in rows] == [sl["id"]]              # the two old ones are deleted
    start = datetime.fromisoformat(sl["start"])
    assert abs((start - (now - timedelta(minutes=70))).total_seconds()) < 5   # start is the earliest
    assert ok(client.get("/api/state"))["timers"] == []


def test_error_message_has_no_html(client):
    import app as quicklog
    resp = httpx.Response(400, json={"non_field_errors": ['冲突：<a href="/sleep/6/">Sleep</a>']})
    assert quicklog.bb_error(resp) == "冲突：Sleep"


def test_pumping_with_and_without_amount(client):
    a = ok(client.post("/api/pump", json={"amount": 120, "minutes_ago": 10}))
    b = ok(client.post("/api/pump", json={}))                       # no amount
    assert b["amount"] == 0 and b["notes"] == "量未记录"
    s = ok(client.get("/api/state"))
    assert s["today"]["pumps"] == 2 and s["today"]["pump_ml"] == 120
    assert {r["id"] for r in s["recent"] if r["kind"] == "pumping"} == {a["id"], b["id"]}
    ok(client.patch(f"/api/pump/{b['id']}/amount", json={"amount": 90}))   # fill in amount later
    assert ok(client.get("/api/state"))["today"]["pump_ml"] == 210
    ok(client.delete(f"/api/entry/pumping/{a['id']}"))
    assert ok(client.get("/api/state"))["today"]["pumps"] == 1
    assert client.post("/api/pump", json={"amount": -5}).status_code == 422


def test_finish_unknown_timer(client):
    assert client.post("/api/feed/finish", json={"timer_id": 999999}).status_code == 404
    assert client.delete("/api/entry/medications/1").status_code == 400


def test_pin_required(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("QUICKLOG_PIN", "2468")
    import app as quicklog
    importlib.reload(quicklog)
    with TestClient(quicklog.app) as c:
        assert c.get("/").status_code == 200                       # the page itself opens
        assert c.get("/api/config").json() == {"pin_required": True}
        assert c.get("/api/state").status_code == 401
        assert c.get("/api/state", headers={"X-PIN": "0000"}).status_code == 401
        assert c.get("/api/state", headers={"X-PIN": "2468"}).status_code == 200


def test_errors_follow_page_language(client):
    zh = client.delete("/api/entry/medications/1")
    en = client.delete("/api/entry/medications/1", headers={"X-Lang": "en"})
    assert zh.json()["detail"] == "未知的记录类型"
    assert en.json()["detail"] == "Unknown entry type"


def test_manual_diaper_merges_into_camera_record(client):
    """Camera logged a "wet" first; tapping "poo" manually within 10 minutes updates it instead of
    adding one; undo restores it."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    t = datetime.now(ZoneInfo("Australia/Sydney")) - timedelta(minutes=10)
    cam = BB.post("/api/changes/", json={"child": int(os.environ.get("BABYBUDDY_CHILD_ID", "1")),
                                         "time": t.isoformat(), "wet": True, "solid": False,
                                         "notes": "babywatch 自动记录（尿布台摄像头）：默认记小便"}).json()
    r = client.post("/api/diaper", json={"solid": True}).json()
    assert r["merged"] and r["id"] == cam["id"] and r["solid"] and not r["wet"]
    changes = [x for x in client.get("/api/state").json()["recent"] if x["kind"] == "changes"]
    assert len(changes) == 1
    back = client.post(f"/api/diaper/{r['id']}/restore", json=r["previous"]).json()
    assert back["wet"] and not back["solid"]
    # Manual entries far from a camera record are added as usual
    assert "merged" not in client.post("/api/diaper", json={"wet": True, "minutes_ago": 120}).json()


def test_bottle_fills_camera_feed_record(client):
    """Camera logged a feed with no amount; tapping 90 ml after putting down fills that record instead
    of adding one; undo clears the amount."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Australia/Sydney"))
    cam = BB.post("/api/feedings/", json={
        "child": int(os.environ.get("BABYBUDDY_CHILD_ID", "1")), "type": "breast milk", "method": "bottle",
        "start": (now - timedelta(minutes=50)).isoformat(), "end": (now - timedelta(minutes=5)).isoformat(),
        "notes": "babywatch 自动记录（喂奶时间按摄像头：离床/换完尿布 → 放回婴儿床），奶量待补"}).json()
    r = client.post("/api/feed/bottle", json={"milk": "formula", "amount": 90}).json()
    assert r["merged"] and r["id"] == cam["id"] and r["amount"] == 90 and r["type"] == "formula"
    feeds = [x for x in client.get("/api/state").json()["recent"] if x["kind"] == "feedings"]
    assert len(feeds) == 1
    back = client.post(f"/api/feed/{r['id']}/restore", json=r["previous"]).json()
    assert back["amount"] is None and back["type"] == "breast milk"
    # Fill in the amount by tapping the record directly
    assert client.patch(f"/api/feed/{r['id']}/amount", json={"amount": 60}).json()["amount"] == 60


def test_bottle_without_amount_then_fill(client):
    """Tap "no amount" at the start, 120 ml when done: fills the same record with end time now;
    undo reverts to no amount."""
    r0 = client.post("/api/feed/bottle", json={"milk": "breast milk", "amount": 0, "minutes_ago": 25}).json()
    assert r0["amount"] is None and "奶量待补" in r0["notes"]
    r = client.post("/api/feed/bottle", json={"milk": "formula", "amount": 120}).json()
    assert r["merged"] and r["id"] == r0["id"] and r["amount"] == 120 and r["type"] == "formula"
    assert "奶量待补" not in (r["notes"] or "")
    assert r["duration"].startswith("00:2")            # started 25 min ago -> ends now
    feeds = [x for x in client.get("/api/state").json()["recent"] if x["kind"] == "feedings"]
    assert len(feeds) == 1
    back = client.post(f"/api/feed/{r['id']}/restore", json=r["previous"]).json()
    from datetime import datetime
    assert back["amount"] is None and "奶量待补" in back["notes"]
    assert datetime.fromisoformat(back["start"]) == datetime.fromisoformat(back["end"])
    # Can also fill in the amount by tapping the record directly
    filled = client.patch(f"/api/feed/{r['id']}/amount", json={"amount": 90}).json()
    assert filled["amount"] == 90 and "奶量待补" not in (filled["notes"] or "")
    # A bottle feed with an amount isn't merged into a later bottle feed
    r2 = client.post("/api/feed/bottle", json={"milk": "formula", "amount": 30}).json()
    assert not r2.get("merged") and r2["id"] != r["id"]


def test_daily_report(client, monkeypatch, tmp_path):
    """Daily report: two nappies + one sleep add up correctly; too few entries hint "may be incomplete"
    rather than raising an alarm."""
    import app as quicklog
    monkeypatch.setattr(quicklog, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setenv("REGION", "AU")
    client.post("/api/diaper", json={"wet": True, "minutes_ago": 30})
    client.post("/api/diaper", json={"wet": True, "solid": True, "minutes_ago": 20})
    r = client.get("/api/report").json()
    d = r["day"]
    assert d["changes"] == 2 and d["wet"] == 2 and d["solid"] == 1
    assert len(r["days"]) == 7 and r["days"][-1]["date"] == r["date"]
    assert r["advice"]["tips"] and "1800 022 222" in r["advice"]["help"]
    from datetime import date, timedelta
    yesterday = (date.fromisoformat(r["today"]) - timedelta(days=1)).isoformat()
    past = client.get(f"/api/report?day={yesterday}").json()
    assert past["complete"] and all(a["level"] != "warn" for a in past["assessment"])   # no records != problem
    assert client.get("/report").status_code == 200


def test_cry_notes_show_in_recent_today_and_report(client):
    """Crying-episode notes from babywatch: shown in the recent list (duration, reason); today and the
    daily report count episodes, duration and night-time episodes."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    child = int(os.environ.get("BABYBUDDY_CHILD_ID", "1"))
    now = datetime.now(ZoneInfo("Australia/Sydney"))
    t = now - timedelta(minutes=10)
    BB.post("/api/notes/", json={"child": child, "tags": ["哭闹"], "time": t.isoformat(),
                                 "note": "哭了 3 分 20 秒，可能：饿了（05:00–05:03）\n"
                                         "babywatch 哭声 · cry 200s reason=hungry · babycry 哭声概率 95%"}).raise_for_status()
    BB.post("/api/notes/", json={"child": child, "time": t.isoformat(), "note": "普通笔记"}).raise_for_status()
    s = client.get("/api/state").json()
    cries = [r for r in s["recent"] if r["kind"] == "notes"]
    assert len(cries) == 1 and cries[0]["duration"] == 200 and cries[0]["reason"] == "hungry"
    if t.date() == now.date():
        assert s["today"]["cries"] == 1 and s["today"]["cry_seconds"] == 200
    d = client.get(f"/api/report?day={t.date().isoformat()}").json()["day"]
    assert d["cries"] == 1 and d["cry_s"] == 200 and d["longest_cry_s"] == 200
    assert d["cry_night"] == (1 if t.hour >= 19 or t.hour < 7 else 0)
    # can be deleted from the recent list
    assert client.delete(f"/api/entry/notes/{cries[0]['id']}").status_code in (200, 204)


def test_cry_reason_correction_builds_dataset(client, tmp_path, monkeypatch):
    """Confirming a crying reason: written back to the note (actual=), clips copied into the training
    data, one line in labels.jsonl; can be undone; old notes infer the reason from the title."""
    import json as _json
    import app as quicklog
    clips, dataset = tmp_path / "cry", tmp_path / "dataset"
    clips.mkdir()
    (clips / "20261213-060542.wav").write_bytes(b"RIFF....")
    monkeypatch.setattr(quicklog, "CRY_CLIPS", clips)
    monkeypatch.setattr(quicklog, "CRY_DATASET", dataset)
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    child = int(os.environ.get("BABYBUDDY_CHILD_ID", "1"))
    t = datetime.now(ZoneInfo("Australia/Sydney")) - timedelta(minutes=5)
    n = BB.post("/api/notes/", json={"child": child, "tags": ["哭闹"], "time": t.isoformat(),
                                     "note": "哭了 2 分 22 秒，可能：饿了（06:05–06:07）\n"
                                             "babywatch 哭声 · cry 142s clips=20261213-060542,20261213-060612 "
                                             "ctx=feed:120,age:2.7 · babycry 哭声概率 99%"}).json()
    row = [r for r in client.get("/api/state").json()["recent"] if r["kind"] == "notes"][0]
    assert row["reason"] == "hungry" and row["actual"] is None      # old format: from "probably: hungry"
    r = client.post(f"/api/cry/{n['id']}/reason", json={"label": "tired"}).json()
    assert r["actual"] == "tired" and r["saved_clips"] == 1 and r["clips"] == 2
    assert "cry 142s actual=tired" in BB.get(f"/api/notes/{n['id']}/").json()["note"]
    assert (dataset / "clips" / "20261213-060542.wav").exists()
    line = _json.loads((dataset / "labels.jsonl").read_text().splitlines()[-1])
    assert line["label"] == "tired" and line["predicted"] == "hungry" and line["context"] == {"feed": 120.0, "age": 2.7}
    assert line["clips"] == ["20261213-060542"]
    # Change of mind: only one actual is kept
    client.post(f"/api/cry/{n['id']}/reason", json={"label": "hungry"})
    note = BB.get(f"/api/notes/{n['id']}/").json()["note"]
    assert note.count("actual=") == 1 and "actual=hungry" in note
    # Undo
    client.post(f"/api/cry/{n['id']}/reason", json={"label": None})
    assert "actual=" not in BB.get(f"/api/notes/{n['id']}/").json()["note"]
    assert client.post(f"/api/cry/{n['id']}/reason", json={"label": "nonsense"}).status_code == 400
    assert client.get(f"/api/report?day={t.date().isoformat()}").json()["day"]["cry_unlabeled"] == 1


def test_export_import_roundtrip(client):
    """Export a day -> wipe -> import: records come back unchanged; importing again skips all;
    dry_run writes nothing; bad format gives 422."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    child = int(os.environ.get("BABYBUDDY_CHILD_ID", "1"))
    now = datetime.now(ZoneInfo("Australia/Sydney"))
    if now.hour < 2:
        pytest.skip("凌晨 2 点前当天的记录时间会落到前一天")
    t = now - timedelta(minutes=90)
    client.post("/api/feed/bottle", json={"milk": "formula", "amount": 90, "minutes_ago": 80})
    client.post("/api/diaper", json={"wet": True, "solid": True, "color": "yellow", "minutes_ago": 70})
    client.post("/api/pump", json={"amount": 120, "minutes_ago": 60})
    client.post("/api/bath", json={"minutes_ago": 30})
    BB.post("/api/sleep/", json={"child": child, "start": t.isoformat(), "end": (t + timedelta(minutes=50)).isoformat(),
                                 "notes": "babywatch 自动记录"}).raise_for_status()
    BB.post("/api/notes/", json={"child": child, "time": (now - timedelta(minutes=20)).isoformat(), "tags": ["哭闹"],
                                 "note": "哭了 1 分 5 秒\nbabywatch 哭声 · cry 65s actual=diaper reason=hungry clips=a,b ctx=feed:30,age:3 · babycry 哭声概率 90%"}).raise_for_status()
    day = now.date().isoformat()
    r = client.get(f"/api/export?day={day}")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    bundle = r.json()
    assert bundle["format"] == "babylens.records" and bundle["version"] == 1
    types = sorted(x["type"] for x in bundle["records"])
    assert types == ["bath", "cry", "diaper", "feed", "pump", "sleep"]
    cry = next(x for x in bundle["records"] if x["type"] == "cry")
    assert cry["actual"] == "diaper" and cry["predicted"] == "hungry" and cry["clips"] == ["a", "b"] and cry["probability"] == 0.9
    sleep = next(x for x in bundle["records"] if x["type"] == "sleep")
    assert sleep["source"] == "camera" and sleep["start"].endswith("+11:00")

    wipe()
    dry = client.post("/api/import?dry_run=true", json=bundle).json()
    assert dry["created"] == 6 and client.get(f"/api/export?day={day}").json()["records"] == []
    res = client.post("/api/import", json=bundle).json()
    assert res == {"dry_run": False, "created": 6, "skipped": 0, "errors": []}
    again = client.get(f"/api/export?day={day}").json()["records"]
    strip = lambda rs: sorted(({k: v for k, v in x.items() if k != "ref"} for x in rs), key=lambda x: (x["type"], x.get("start") or x.get("time")))
    assert strip(again) == strip(bundle["records"])
    assert client.post("/api/import", json=bundle).json()["skipped"] == 6      # re-import adds no records
    bad = dict(bundle, records=[{"type": "feed", "start": "x"}])
    assert client.post("/api/import", json=bad).status_code == 422
    assert client.post("/api/import", json={**bundle, "format": "other"}).status_code == 422



def test_bath_logged_listed_counted_and_deleted(client):
    """A bath is a note tagged 洗澡: shows in recent and today, counts in the report, and can be deleted."""
    from datetime import datetime
    b = ok(client.post("/api/bath", json={"minutes_ago": 10}))
    note = BB.get(f"/api/notes/{b['id']}/").json()
    assert "quicklog 洗澡" in note["note"] and "洗澡" in note["tags"]
    s = ok(client.get("/api/state"))
    row = next(r for r in s["recent"] if r.get("bath"))
    assert row["kind"] == "notes" and row["id"] == b["id"]
    assert not any(r.get("cry") for r in s["recent"])
    day = datetime.fromisoformat(note["time"]).astimezone().date()
    if day == datetime.now().astimezone().date():
        assert s["today"]["baths"] == 1 and s["last"]["bath"]["id"] == b["id"]
    assert ok(client.get(f"/api/report?day={day.isoformat()}"))["day"]["baths"] == 1
    ok(client.delete(f"/api/entry/notes/{b['id']}"))
    assert not any(r.get("bath") for r in ok(client.get("/api/state"))["recent"])



def test_region_setting_drives_report_resources(client, tmp_path, monkeypatch):
    """No region yet → WHO fallback and a prompt; setting AU (kept on the server) → Australian guides, helplines
    and vaccine dates; unknown codes are rejected; OTHER keeps the fallback."""
    import app as quicklog
    monkeypatch.setattr(quicklog, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.delenv("REGION", raising=False)
    st = ok(client.get("/api/settings"))
    assert st["region"] is None and any(r["code"] == "AU" for r in st["regions"])
    adv = ok(client.get("/api/report"))["advice"]
    assert adv["region"] is None and adv["upcoming"] == [] and "who.int" in adv["resources"][0]["url"]
    assert client.post("/api/settings", json={"region": "XX"}).status_code == 400
    assert ok(client.post("/api/settings", json={"region": "au"}))["region"] == "AU"
    assert ok(client.get("/api/settings"))["region"] == "AU"
    adv = ok(client.get("/api/report", headers={"X-Lang": "en"}))["advice"]
    assert adv["region"] == "AU" and adv["tips_from_au"] is False and "1800 022 222" in adv["help"]
    assert any(r["phone"] == "1800 686 268" for r in adv["resources"])
    ok(client.post("/api/settings", json={"region": "OTHER"}))
    adv = ok(client.get("/api/report"))["advice"]
    assert adv["upcoming"] == [] and adv["tips_from_au"] is True and "who.int" in adv["resources"][0]["url"]


def test_region_default_from_env(client, tmp_path, monkeypatch):
    import app as quicklog
    monkeypatch.setattr(quicklog, "SETTINGS_FILE", tmp_path / "none" / "settings.json")
    monkeypatch.setenv("REGION", "AU")
    assert ok(client.get("/api/settings"))["region"] == "AU"


def test_resources_change_with_age():
    import guide
    young = [x["name"] for x in guide.resources("AU", 10, "en")]
    older = [x["name"] for x in guide.resources("AU", 200, "en")]
    assert any("Newborn feeding" in n for n in young) and not any("solids" in n for n in young)
    assert any("Introducing solids" in n for n in older) and not any("Newborn feeding" in n for n in older)


def test_region_names_and_local_additions(tmp_path, monkeypatch):
    """CN/HK/TW keep their fixed names and sit together; a family's regions.local.json adds or replaces regions."""
    import json
    import guide
    local = tmp_path / "regions.local.json"
    local.write_text(json.dumps({"regions": {
        "zz": {"name": {"en": "Zedland"}, "emergency": "123", "resources": [
            {"kind": "health_line", "name": {"en": "Zed Health"}, "text": {"en": "Nurse line."},
             "url": "https://example.org", "phone": "555", "ages": "all"}]},
        "HK": {"name": {"en": "Hong Kong", "zh": "香港"}, "emergency": "999", "resources": []}}}))
    monkeypatch.setattr(guide, "LOCAL_FILE", local)
    names = {r["code"]: r["name"] for r in guide.region_list("en")}
    assert names["ZZ"] == "Zedland" and names["HK"] == "Hong Kong (China)"
    codes = [r["code"] for r in guide.region_list("zh")]
    if "CN" in codes and "TW" in codes:
        i = codes.index("CN")
        assert codes[i:i + 3] == ["CN", "HK", "TW"]
    assert "Zed Health 555" in guide.help_text("ZZ", "en") and "123" in guide.help_text("ZZ", "en")
    assert guide.resources("ZZ", 10, "zh")[0]["name"] == "Zed Health"   # falls back to English
