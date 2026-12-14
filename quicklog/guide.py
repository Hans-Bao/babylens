"""Published reference ranges for the daily report, and age notes that quote those sources.

Comparisons are a general reference only, not medical advice. The report does not tell parents to seek care.
Numbers checked against the linked pages (2026-12-14):
- About 14–17 hours' sleep in 24 hours through about 3 months, about 12–15 hours at 3–6 months, and about
  11–14 hours by around 12 months: Raising Children Network
- From one week after birth, about 6 or more wet nappies a day: Pregnancy, Birth and Baby / Raising Children Network
- After the first poos, colour can range from mustard yellow to green, and darker after solids start:
  Pregnancy, Birth and Baby
- Many breastfed babies feed about 8–12 times in 24 hours in the early weeks, often about every 2–3 hours, with
  one longer stretch of up to about 5 hours under 6 weeks: Raising Children Network
- Stop wrapping at signs of rolling or at 3 months, whichever comes first: Red Nose
- National Immunisation Program schedule dates (listed as a schedule, not as an instruction to book care)
When editing, keep a source for every figure; leave out anything uncertain. Do not add clinical instructions.
"""

from __future__ import annotations

from datetime import date, timedelta

SRC = {
    "rcn_sleep": "https://raisingchildren.net.au/newborns/sleep/understanding-sleep/newborn-sleep",
    "rcn_sleep_older": "https://raisingchildren.net.au/babies/sleep/understanding-sleep/baby-sleep-2-12-months",
    "rcn_wee": "https://raisingchildren.net.au/newborns/health-daily-care/poos-wees-nappies/poos-wees",
    "rcn_feeds": "https://raisingchildren.net.au/newborns/breastfeeding-bottle-feeding/breastfeeding-resources/how-often-how-long",
    "pbb_nappy": "https://www.pregnancybirthbaby.org.au/babies/daily-care/whats-in-the-nappy-video",
    "rednose_wrap": "https://rednose.org.au/safe-sleep-and-safer-pregnancy/newborn-to-1-year/when-should-we-stop-wrapping/",
    "rednose_roll": "https://rednose.org.au/safe-sleep-and-safer-pregnancy/newborn-to-1-year/what-do-we-do-now-that-our-baby-has-started-to-roll-over/",
    "nip": "https://www.health.gov.au/childhood-immunisation/immunisation-schedule",
    "healthdirect": "https://www.healthdirect.gov.au/",
    "rednose": "https://rednose.org.au/",
}


def sleep_reference(age_days: int) -> dict:
    """Published sleep total for this age, with the page that states it.

    Raising Children Network: about 14–17 h through about 3 months (still 14–17 h around 3 months),
    about 12–15 h at 3–6 months, and about 11–14 h by around 12 months.
    """
    if age_days < 92:
        return {"sleep_h": (14, 17), "src": SRC["rcn_sleep"],
                "en": "about 14–17 h in 24 hours", "zh": "大约 14–17 小时"}
    if age_days < 183:
        return {"sleep_h": (12, 15), "src": SRC["rcn_sleep_older"],
                "en": "about 12–15 h in 24 hours at 3–6 months", "zh": "3–6 个月大约 12–15 小时"}
    return {"sleep_h": (11, 14), "src": SRC["rcn_sleep_older"],
            "en": "about 11–14 h in 24 hours by around 12 months", "zh": "大约 12 个月时大约 11–14 小时"}


# Reference ranges by age (days). Figures without a public source are left out.
def ranges(age_days: int) -> dict:
    sleep = sleep_reference(age_days)
    young = age_days < 92
    return {
        "sleep_h": sleep["sleep_h"],
        "sleep_src": sleep["src"],
        "sleep_en": sleep["en"],
        "sleep_zh": sleep["zh"],
        "wet_min": 6 if age_days >= 7 else max(1, age_days),
        "wet_srcs": [SRC["pbb_nappy"], SRC["rcn_wee"]],
        # 8–12 feeds is the published figure for young breastfed babies. No sourced count is used after that.
        "feeds": (8, 12) if young else None,
        "feeds_src": SRC["rcn_feeds"] if young else None,
        "poo_src": SRC["pbb_nappy"],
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
     "出生一周后，湿尿布的公开参考是每天大约 6 片或更多。",
     "After the first week, a published reference is about 6 or more wet nappies a day.",
     "pbb_nappy"),
    (75, 200,
     "宝宝开始翻身后：仍然仰着放下睡，让他自己翻；不要用限制手臂的睡袋；可以从摇篮换到婴儿床。",
     "Once rolling: still put baby down on the back, let them roll on their own, no arm-restricting sleepwear.",
     "rednose_roll"),
]

# Upcoming events: (day, Chinese, English, source)
MILESTONES = [
    (42, "国家免疫规划日程：2 月龄剂次从 6 周起列出（轮状病毒第 1 剂列在 14 周前）。",
     "National Immunisation Program schedule: 2-month doses are listed from 6 weeks "
     "(rotavirus dose 1 is listed before 14 weeks).", "nip"),
    (84, "满 3 个月前后：Red Nose 的公开说明是停止包裹睡（看到翻身迹象则更早）。",
     "Around 3 months: Red Nose's published note is to stop wrapping for sleep (earlier if rolling).", "rednose_wrap"),
    (122, "国家免疫规划日程：4 月龄剂次。", "National Immunisation Program schedule: 4-month doses.", "nip"),
    (183, "国家免疫规划日程：6 月龄剂次；流感剂次从 6 个月到 5 岁按年列出。",
     "National Immunisation Program schedule: 6-month doses, and a yearly flu dose is listed from 6 months to 5 years.",
     "nip"),
]


# ---------------------------------------------------------------- regions
# Feeding guides and helplines per region live in regions.json (ISO 3166-1 codes; each item has the page it was
# verified on). The family picks its region once (settings.py); until then, or for a region not in the file,
# the report shows WHO guidance. Helplines and emergency numbers are listed as contacts only.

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
    """List the chosen region's health-line and emergency number as contacts. No instruction to call."""
    en = lang == "en"
    reg = regions().get(region or "")
    if not reg:
        if not region:
            return ("No region is selected, so no local contacts are listed." if en
                    else "还没有选择地区，这里不列出当地联系电话。")
        return ("No local contacts are listed for this choice." if en
                else "这个选项没有列出当地联系电话。")
    line = next((r for r in reg["resources"] if r["kind"] == "health_line" and r.get("phone")), None)
    call = None
    if line:   # short name (no gloss in brackets), and don't repeat a number the name already contains
        nm = (line["name"].get("en" if en else "zh") or line["name"]["en"]).split("（")[0].split(" (")[0].strip()
        call = nm if line["phone"].replace(" ", "") in nm.replace(" ", "") else f"{nm} {line['phone']}"
    if en:
        first = f"Contacts: {call}. " if call else ""
        return first + f"Emergency number: {reg['emergency']}."
    first = f"联系电话：{call}。" if call else ""
    return first + f"急救号码：{reg['emergency']}。"


def advice(birth: date, today: date, lang: str, region: str | None = None) -> dict:
    """Age notes that quote Australian public sources, the immunisation schedule for Australia only (dates, not
    a prompt to book), and the chosen region's feeding guides and contact numbers."""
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
