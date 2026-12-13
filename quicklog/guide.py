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


HELP = {
    "zh": "拿不准时可以打 healthdirect 24 小时健康热线 1800 022 222，紧急情况打 000。",
    "en": "If unsure, call healthdirect (24/7) on 1800 022 222. In an emergency call 000.",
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


def advice(birth: date, today: date, lang: str) -> dict:
    age = (today - birth).days
    zh = lang != "en"
    tips = [{"text": t[2] if zh else t[3], "src": SRC[t[4]]} for t in TIPS if t[0] <= age < t[1]]
    upcoming = []
    for day, tz, te, src in MILESTONES:
        if age - 7 <= day <= age + 35:            # events from one week ago to five weeks ahead
            when = birth + timedelta(days=day)
            upcoming.append({"date": when.isoformat(), "in_days": day - age,
                             "text": tz if zh else te, "src": SRC[src]})
    return {"age_days": age, "tips": tips, "upcoming": upcoming, "help": HELP["zh" if zh else "en"]}
