"""Reference copy: published ranges, cited sources, and no instruction to seek care.

These tests do not need Baby Buddy.
"""

import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import guide  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]

# Instructions to seek care. Contact listings (a phone number, who staffs a line) are allowed.
_BANNED_SRC = (
    r"see a doctor|see your|go to hospital|call 112|call 15\b|call 144|call 000|"
    r"in an emergency|life-threatening|life is in danger|for a child under|when to call|"
    r"otherwise call|if unsure|contact your|ask your|midwife|hard to wake|"
    r"看医生|去医院|危及生命|就医|请拨|紧急情况请|紧急情况打|拿不准|咨询医生|联系医生|"
    r"叫不醒|全科医生预约|自我护理|指引就诊|指引合适"
)
# Report and guide copy must not name a clinician to consult. A helpline may still say who answers it.
BANNED = re.compile(_BANNED_SRC + r"|助产", re.I)
REGION_BANNED = re.compile(_BANNED_SRC, re.I)


def _blob(*parts) -> str:
    return "\n".join(p for p in parts if p)


def test_sleep_bands_match_cited_pages():
    assert guide.ranges(10)["sleep_h"] == (14, 17)
    assert guide.ranges(10)["sleep_src"] == guide.SRC["rcn_sleep"]
    assert guide.ranges(120)["sleep_h"] == (12, 15)
    assert guide.ranges(200)["sleep_h"] == (11, 14)
    assert guide.ranges(200)["sleep_src"] == guide.SRC["rcn_sleep_older"]
    assert guide.ranges(30)["feeds"] == (8, 12)
    assert guide.ranges(200)["feeds"] is None
    assert guide.ranges(30)["wet_min"] == 6


def test_help_text_lists_contacts_without_telling_parents_to_call():
    en = guide.help_text("AU", "en")
    zh = guide.help_text("AU", "zh")
    assert "1800 022 222" in en and "000" in en
    assert "1800 022 222" in zh and "000" in zh
    assert "If unsure" not in en and "In an emergency" not in en
    assert "拿不准" not in zh and "紧急情况" not in zh
    none_en = guide.help_text(None, "en")
    assert "doctor" not in none_en.lower()
    assert "医生" not in guide.help_text(None, "zh")
    other = guide.help_text("OTHER", "en")
    assert "No local contacts" in other and "doctor" not in other.lower()
    assert "没有列出当地联系电话" in guide.help_text("OTHER", "zh")
    for code in guide.regions():
        for lang in ("en", "zh"):
            text = guide.help_text(code, lang)
            assert not BANNED.search(text), (code, lang, text)


def test_age_notes_do_not_recommend_medical_action():
    birth = date(2026, 1, 1)
    for days in (0, 10, 40, 80, 100, 200, 400):
        for lang in ("en", "zh"):
            adv = guide.advice(birth, birth + timedelta(days=days), lang, "AU")
            parts = [t["text"] for t in adv["tips"]] + [u["text"] for u in adv["upcoming"]] + [adv["help"]]
            for r in adv["resources"]:
                parts.append(r["text"] or "")
            blob = _blob(*parts)
            assert not BANNED.search(blob), (days, lang, BANNED.search(blob).group(), blob)
            for tip in adv["tips"] + adv["upcoming"]:
                assert tip["src"].startswith("https://")


def test_region_copy_does_not_tell_parents_what_to_do_medically():
    import json
    data = json.loads((ROOT / "quicklog" / "regions.json").read_text(encoding="utf-8"))
    for code, reg in data["regions"].items():
        for r in reg["resources"]:
            for lang in ("en", "zh"):
                for field in ("text",):
                    blob = (r.get(field) or {}).get(lang) or ""
                    assert not REGION_BANNED.search(blob), (code, r["name"]["en"], lang, blob)
                hours = (r.get("hours") or {}).get(lang) or ""
                assert not REGION_BANNED.search(hours), (code, "hours", lang, hours)


def test_assessment_compares_with_sources_and_does_not_warn():
    import app as quicklog
    quicklog.LANG.set("en")
    day = {
        "sleep_s": 10 * 3600, "longest_sleep_s": 4 * 3600, "wet": 2, "changes": 8,
        "colors": ["red", "yellow"], "feeds": 10, "max_gap_s": 6 * 3600,
        "feed_missing_ml": 0, "cry_unlabeled": 0, "change_unconfirmed": 0,
    }
    rng = guide.ranges(30)
    rows = quicklog._assess(day, rng, True, 30)
    assert all(a["level"] != "warn" for a in rows)
    blob = " ".join(a["text"] for a in rows)
    assert not BANNED.search(blob), blob
    assert "6 or more" in blob and "mustard yellow" in blob
    assert "14–17 h" in blob
    cited = [a for a in rows if "6 or more" in a["text"] or "mustard" in a["text"] or "14–17" in a["text"]]
    assert cited and all(a.get("srcs") for a in cited)
    for a in cited:
        assert all(u.startswith("https://") for u in a["srcs"])

    quicklog.LANG.set("zh")
    zblob = " ".join(a["text"] for a in quicklog._assess(day, rng, True, 30))
    assert "看医生" not in zblob and "助产" not in zblob and "大约 6 片或更多" in zblob


def test_user_facing_files_do_not_recommend_medical_action():
    files = [
        ROOT / "quicklog" / "static" / "app.js",
        ROOT / "quicklog" / "static" / "report.js",
        ROOT / "quicklog" / "static" / "index.html",
        ROOT / "quicklog" / "static" / "report.html",
        ROOT / "README.md",
        ROOT / "README.zh-CN.md",
        ROOT / "docs" / "USAGE.md",
    ]
    for path in files:
        text = path.read_text(encoding="utf-8")
        # Docs may say the report does not tell parents to seek care. That is not a recommendation.
        stripped = text.replace("不提示就医", "").replace("不指示家长如何就医", "").replace("不要写成就医提示", "")
        stripped = stripped.replace("not medical advice", "").replace("不是医疗建议", "")
        assert not BANNED.search(stripped), (path.name, BANNED.search(stripped).group())
