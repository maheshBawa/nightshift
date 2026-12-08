"""Checks the rules that protect working-hours usage. Run: python3 test_nightshift.py"""
import datetime as dt

from nightshift import blocker, next_work_start, night

CFG = {"workdays": ["Mon", "Tue", "Wed", "Thu", "Fri"], "night_start": "19:00", "stop_at": "08:30",
       "work_start": "09:00", "max_pct": 95, "day_use_pct": 15}


def at(s):  # 2026-12-07 is a Monday
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M")


def r(five_pct=0, five_reset=None, week_pct=0, week_reset=None):
    return {"five_pct": five_pct, "five_reset": five_reset.timestamp() if five_reset else 0,
            "week_pct": week_pct, "week_reset": week_reset.timestamp() if week_reset else 0, "at": 0}


# Runner hours: nights on workdays, all day at weekends.
assert not night(CFG, at("2026-12-07 12:00"))
assert night(CFG, at("2026-12-07 19:00"))
assert night(CFG, at("2026-12-08 08:29"))
assert not night(CFG, at("2026-12-08 08:30"))
assert night(CFG, at("2026-12-12 12:00"))
assert next_work_start(CFG, at("2026-12-11 20:00")) == at("2026-12-14 09:00")

# A 5h window the runner opens must reset before work starts.
assert blocker(CFG, None, at("2026-12-08 03:59")) is None
assert blocker(CFG, None, at("2026-12-08 04:01")) == "a new 5h window would run into work hours"
assert blocker(CFG, None, at("2026-12-12 04:01")) is None  # Saturday
# An already open window can be used until it's nearly full.
assert blocker(CFG, r(50, at("2026-12-08 06:00")), at("2026-12-08 04:01")) is None
assert blocker(CFG, r(95, at("2026-12-08 06:00")), at("2026-12-08 04:01")) == "5h window used up"
# ...but not one somebody opened early that runs into the workday.
assert blocker(CFG, r(10, at("2026-12-08 09:30")), at("2026-12-08 04:31")) == "its 5h window runs into work hours"

# Weekly: Monday night, resets Thursday 02:30 -> Tue and Wed still need 2 x 15%, so stop at 70%.
week_reset = at("2026-12-10 02:30")
assert blocker(CFG, r(week_pct=69, week_reset=week_reset), at("2026-12-07 20:00")) is None
assert blocker(CFG, r(week_pct=70, week_reset=week_reset), at("2026-12-07 20:00")) == "weekly budget reached"
# Resets before the next workday: use it up.
assert blocker(CFG, r(week_pct=90, week_reset=at("2026-12-08 03:00")), at("2026-12-07 20:00")) is None

print("ok")
