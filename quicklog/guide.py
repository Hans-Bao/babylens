"""Reference ranges for the daily report and age-based parenting tips (Australian official / authoritative advice,
with sources).

These are general advice, not medical diagnosis; numbers checked (2026-12-09):
- Newborns sleep 14-17 hours a day: Raising Children Network
- From one week after birth, about 6+ wet nappies a day: Pregnancy, Birth and Baby / Raising Children Network
- Stop wrapping at signs of rolling or at 3 months, whichever comes first: Red Nose
- National Immunisation Program: hepatitis B at birth; the 2-month dose can be given from 6 weeks (rotavirus dose 1
  must be before 14 weeks), then 4 months, 6 months
When editing, keep a source for every item; leave out anything uncertain.
"""

from __future__ import annotations

from datetime import date, timedelta

SRC = {
    "rcn_sleep": "https://raisingchildren.net.au/newborns/sleep/understanding-sleep/newborn-sleep",
    "rcn_wee": "https://raisingchildren.net.au/newborns/health-daily-care/poos-wees-nappies/poos-wees",
    "pbb_nappy": "https://www.pregnancybirthbaby.org.au/babies/daily-care/whats-in-the-nappy-video",
    "rednose_wrap": "https://rednose.org.au/safe-sleep-and-safer-pregnancy/newborn-to-1-year/when-should-we-stop-wrapping/",
    "rednose_roll": "https://rednose.org.au/safe-sleep-and-safer-pregnancy/newborn-to-1-year/what-do-we-do-now-that-our-baby-has-started-to-roll-over/",
    "nip": "https://www.health.gov.au/childhood-immunisation/immunisation-schedule",
    "healthdirect": "https://www.healthdirect.gov.au/",
    "rednose": "https://rednose.org.au/",
}

# Reference ranges by age (days)
def ranges(age_days: int) -> dict:
    return {
        "sleep_h": (14, 17) if age_days < 92 else (12, 16),
        "wet_min": 6 if age_days >= 7 else max(1, age_days),
        "feeds": (8, 12) if age_days < 92 else (6, 10),
        "max_gap_h": 4 if age_days < 42 else 5,
    }


# Tips by age stage: (start day, end day, Chinese, English, source)
TIPS = [
    (0, 92,
     "安全睡眠：每次都仰睡；头和脸不要盖住；用自己的婴儿床，床里不放枕头、毛绒玩具、松散的被子。",
     "Safe sleep: always on the back, head and face uncovered, own cot with nothing loose in it.",
     "rednose"),
    (0, 92,
     "包裹睡：看到翻身的迹象，或满 3 个月（先到为准）就不要再包裹睡觉；3 个月前后惊跳反射消失，可以先放出手臂。",
     "Wrapping: stop wrapping for sleep at the first signs of rolling or at 3 months, whichever comes first.",
     "rednose_wrap"),
    (0, 42,
     "新生儿每天睡 14–17 小时，但是一小段一小段的，日夜还没分开，夜里醒来吃奶是正常的。",
     "Newborns sleep 14–17 hours a day in short stretches; waking at night to feed is normal.",
     "rcn_sleep"),
    (7, 120,
     "湿尿布是吃够奶的好信号：出生一周后每天大约 6 片以上。明显变少、尿很黄或有异味，要找医生或助产士。",
     "Wet nappies show your baby is getting enough milk: about 6+ a day after the first week. "
     "Fewer, very dark or smelly wee — see your GP or midwife.",
     "pbb_nappy"),
    (75, 200,
     "宝宝开始翻身后：仍然仰着放下睡，让他自己翻；不要用限制手臂的睡袋；可以从摇篮换到婴儿床。",
     "Once rolling: still put baby down on the back, let them roll on their own, no arm-restricting sleepwear.",
     "rednose_roll"),
]

# Upcoming events: (day, Chinese, English, source)
MILESTONES = [
    (42, "6 周起可以打 2 月龄那一轮疫苗（轮状病毒第 1 剂要在 14 周前打）。可以和全科医生预约，顺便做 6–8 周检查。",
     "From 6 weeks the 2-month vaccines can be given (rotavirus dose 1 must be before 14 weeks). "
     "Book with your GP, along with the 6–8 week check.", "nip"),
    (84, "满 3 个月前后：按 Red Nose 建议停止包裹睡（看到翻身迹象更早停）。",
     "Around 3 months: stop wrapping for sleep per Red Nose (earlier if rolling).", "rednose_wrap"),
    (122, "4 月龄疫苗。", "4-month vaccines.", "nip"),
    (183, "6 月龄疫苗；6 个月到 5 岁每年可以打流感疫苗。", "6-month vaccines; yearly flu vaccine from 6 months.", "nip"),
]


# ---------------------------------------------------------------- regions
# Feeding guides and helplines per region live in regions.json (ISO 3166-1 codes; each item has the page it was
# verified on). The family picks its region once (settings.py); until then, or for a region not in the file,
# the report shows WHO guidance and a reminder to call the local emergency number.

import json as _json
import os
from pathlib import Path as _Path

_BUILTIN: dict = _json.loads((_Path(__file__).parent / "regions.json").read_text(encoding="utf-8"))["regions"]
# The family's own additions or corrections (same shape as regions.json), kept with the settings so updates
# don't overwrite them; an entry here replaces the built-in one with the same code
LOCAL_FILE = _Path(os.environ.get("REGIONS_LOCAL", "/data/regions.local.json"))
# Display names fixed here, not in the data file: these three are listed together, and no flags are shown anywhere
FIXED_NAMES = {
    "CN": {"zh": "中国大陆", "en": "China (Mainland)"},
    "HK": {"zh": "中国香港", "en": "Hong Kong (China)"},
    "TW": {"zh": "中国台湾", "en": "Taiwan (China)"},
}
_SORT = {"CN": "China 1", "HK": "China 2", "TW": "China 3"}
AGES = {"newborn": (0, 183), "solids": (120, 365), "all": (0, 1826)}
FALLBACK = [
    {"kind": "guide", "name": {"en": "WHO · Infant and young child feeding", "zh": "世界卫生组织 · 婴幼儿喂养"},
     "text": {"en": "WHO's fact sheet: breastfeeding, when to start other foods, and how.",
              "zh": "世界卫生组织的要点：母乳喂养、什么时候加别的食物、怎么加。"},
     "url": "https://www.who.int/news-room/fact-sheets/detail/infant-and-young-child-feeding",
     "phone": None, "hours": None, "ages": "all"},
]


def regions() -> dict:
    out = dict(_BUILTIN)
    try:
        local = _json.loads(LOCAL_FILE.read_text(encoding="utf-8")).get("regions") or {}
        out.update({k.upper(): v for k, v in local.items() if isinstance(v, dict) and v.get("name")})
    except (OSError, ValueError, AttributeError):
        pass
    for code, name in FIXED_NAMES.items():
        if code in out:
            out[code] = {**out[code], "name": name}
    return out


def region_list(lang: str) -> list[dict]:
    key = "en" if lang == "en" else "zh"
    regs = regions()
    order = sorted(regs, key=lambda c: _SORT.get(c, regs[c]["name"].get("en", c)))
    return [{"code": c, "name": regs[c]["name"].get(key) or regs[c]["name"].get("en", c)} for c in order]


def resources(region: str | None, age_days: int, lang: str) -> list[dict]:
    key = "en" if lang == "en" else "zh"
    regs = regions()
    items = regs[region].get("resources", []) if region in regs else FALLBACK
    out = []
    for r in items:
        lo, hi = AGES.get(r.get("ages") or "all", AGES["all"])
        if lo <= age_days < hi:
            out.append({"kind": r["kind"], "name": r["name"].get(key) or r["name"]["en"],
                        "text": (r.get("text") or {}).get(key) or (r.get("text") or {}).get("en", ""), "url": r["url"],
                        "phone": r.get("phone"), "hours": (r.get("hours") or {}).get(key)})
    return out


def help_text(region: str | None, lang: str) -> str:
    """One line: who to call when unsure, and the emergency number, for the chosen region."""
    en = lang == "en"
    reg = regions().get(region or "")
    if not reg:
        return ("If unsure, contact your doctor or local health line. In an emergency call your local emergency "
                "number." if en else "拿不准时联系医生或当地的健康热线；紧急情况拨打当地急救电话。")
    line = next((r for r in reg["resources"] if r["kind"] == "health_line" and r.get("phone")), None)
    if line:   # short name (no gloss in brackets), and don't repeat a number the name already contains
        nm = (line["name"].get("en" if en else "zh") or line["name"]["en"]).split("（")[0].split(" (")[0].strip()
        call = nm if line["phone"].replace(" ", "") in nm.replace(" ", "") else f"{nm} {line['phone']}"
    if en:
        first = f"If unsure, call {call}. " if line else "If unsure, contact your doctor. "
        return first + f"In an emergency call {reg['emergency']}."
    first = f"拿不准时可以打 {call}，" if line else "拿不准时联系医生，"
    return first + f"紧急情况打 {reg['emergency']}。"


def advice(birth: date, today: date, lang: str, region: str | None = None) -> dict:
    """Age-based tips (Australian sources, labelled as such elsewhere), vaccines (Australia only), and the chosen
    region's feeding guides and helplines."""
    age = (today - birth).days
    zh = lang != "en"
    tips = [{"text": t[2] if zh else t[3], "src": SRC[t[4]]} for t in TIPS if t[0] <= age < t[1]]
    upcoming = []
    if region == "AU":                            # the vaccine schedule is Australia's National Immunisation Program
        for day, tz, te, src in MILESTONES:
            if age - 7 <= day <= age + 35:        # events from one week ago to five weeks ahead
                when = birth + timedelta(days=day)
                upcoming.append({"date": when.isoformat(), "in_days": day - age,
                                 "text": tz if zh else te, "src": SRC[src]})
    return {"age_days": age, "tips": tips, "upcoming": upcoming, "help": help_text(region, lang),
            "region": region, "tips_from_au": region != "AU", "resources": resources(region, age, lang)}
