"""Checks the rules that protect working-hours usage. Run: python3 test_nightshift.py"""
import datetime as dt

import json

from nightshift import MARK, answered, blocker, day_use, next_change, next_work_start, night, setting, used_up
from ui import clip, show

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

# A run you start yourself ignores the hours and the share kept for the week, but not the limit itself.
assert used_up(CFG, None, at("2026-12-08 12:00")) is None
assert used_up(CFG, r(94, at("2026-12-08 14:00"), 80, week_reset), at("2026-12-08 12:00")) is None
assert used_up(CFG, r(95, at("2026-12-08 14:00")), at("2026-12-08 12:00")) == "5h window used up"
assert used_up(CFG, r(95, at("2026-12-08 11:00")), at("2026-12-08 12:00")) is None  # that window is over
assert used_up(CFG, r(week_pct=95, week_reset=week_reset), at("2026-12-08 12:00")) == "weekly limit used up"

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

# A task's terminal: Claude's events and the runner's own lines, made readable.


def event(kind, *blocks, **more):
    return show(json.dumps({"type": kind, "message": {"content": list(blocks)}, **more}), "/work/x")


call = {"type": "tool_use", "id": "1", "name": "Read", "input": {"file_path": "/work/x/a.py"}}
assert [(e["kind"], e["text"], e["sub"]) for e in event("assistant", {"type": "text", "text": "Hi"}, call, parent_tool_use_id="9")] == [
    ("say", "Hi", True), ("do", "a.py", True)]
result = {"type": "tool_result", "tool_use_id": "1", "is_error": True, "content": [{"type": "text", "text": "\x1b[31mno\x1b[0m"}, {"type": "image"}]}
assert [(e["kind"], e["text"], e["bad"]) for e in event("user", result)] == [("out", "no\n[image]", True)]
assert event("system") == event("assistant", {"type": "thinking", "thinking": ""}) == show("") == show("17") == []
assert show("2026-12-08 02:00:00 work1: resuming o/r#1 (session x) in /work/x")[0]["text"] == "Continued on work1"
assert show("2026-12-08 02:00:00 work1: o/r#1 -> held: paused by hand")[0]["text"] == "Paused: paused by hand"
assert show("Traceback (most recent call last):")[0]["kind"] == "bad"
assert clip("\n".join(map(str, range(100)))).split("\n")[5:8] == ["5", "… 86 more lines …", "92"]

print("ok")
