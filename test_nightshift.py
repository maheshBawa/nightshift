"""Checks the rules that protect working-hours usage. Run: python3 test_nightshift.py"""
import datetime as dt

from nightshift import MARK, answered, blocker, day_use, next_change, next_work_start, night, setting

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

assert next_change(CFG, at("2026-12-08 12:00")) == at("2026-12-08 19:00")  # starts tonight
assert next_change(CFG, at("2026-12-11 20:00")) == at("2026-12-14 08:30")  # Friday night: runs until Monday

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

# Measured daytime use: Monday 50 -> 62 over one working day. The jump across a weekly reset doesn't count.
rows = [(at("2026-12-07 08:00").timestamp(), 50, 1), (at("2026-12-07 19:00").timestamp(), 62, 1),
        (at("2026-12-08 02:00").timestamp(), 70, 1), (at("2026-12-08 19:00").timestamp(), 4, 2)]
assert day_use(CFG, rows) == 12
assert day_use(CFG, rows[1:]) is None

# Optional settings in the issue (GitHub's web editor sends \r\n).
body = "## Goal\r\nmodel: sonnet\r\nBase: feature/door2-trial\r\nThe base: x is not a setting\r\neffort: --bad\r\n"
assert setting(body, "model") == "sonnet"
assert setting(body, "base") == "feature/door2-trial"
assert setting(body, "effort") is None

# Only a teammate's reply after the task stopped restarts it: not older ones, the runner's own, or outsiders'.
stopped = dt.datetime(2026, 12, 8, 2, 0, tzinfo=dt.timezone.utc).timestamp()


def reply(created, body="use the second one", who="OWNER"):
    return [{"createdAt": created, "body": body, "authorAssociation": who}]


assert answered(reply("2026-12-08T09:00:00Z"), stopped)
assert not answered(reply("2026-12-08T01:59:00Z"), stopped)
assert not answered(reply("2026-12-08T09:00:00Z", body="Blocked. " + MARK), stopped)
assert not answered(reply("2026-12-08T09:00:00Z", who="NONE"), stopped)

print("ok")
