#!/usr/bin/env python3
"""Night Shift: works through your `nightshift` GitHub issues overnight with Claude Code,
spread over your Claude accounts, without eating into your working-hours usage.

  nightshift.py status            tasks, and each account's 5h/weekly usage
  nightshift.py resume <issue>    open a task's Claude session here (the runner leaves it alone after)
  nightshift.py release <issue>   hand a held, blocked or failed task back to the runner
  nightshift.py probe [account]   refresh usage and show which login each account's token is
  nightshift.py pause | unpause   stop or allow starting new runs
  nightshift.py install           run `tick` every 5 minutes with launchd
  nightshift.py tick              one scheduling pass (launchd runs this)
"""
import datetime as dt
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

HOME = Path(os.environ.get("NIGHTSHIFT_HOME", Path.home() / ".nightshift"))
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
FIVE_HOURS = dt.timedelta(hours=5)
STALE_SECONDS = 600

TASK = """You're working unattended overnight on GitHub issue {url} ({repo}).

# {title}

{body}

How to work:
- You're in a git worktree on branch `{branch}`, based on `{base}`. Stay in it.
- Do what the issue asks and meet its "Done when" with the smallest change that does it. Add or update tests and run them.
- Commit as you go. Never push to `{base}`, main or master, never merge, never force-push.
- When it's done: push `{branch}` and open a draft PR into `{base}` with `gh pr create --draft`. Start the body with "Closes {url}", then say what changed, how you tested it, and any open questions.
- Nobody can answer questions tonight. If you're blocked (unclear requirement, missing access, a decision only a person can make), stop and explain.

End your final message with exactly one line: `NIGHTSHIFT: done <PR url>` or `NIGHTSHIFT: blocked <one-line reason>`."""

RESUME = """This is a new run of the same task; the last one stopped ({note}). The issue may have new details: \
run `gh issue view {url} --comments`. Check `git status` and `git log`, then carry on where you left off. \
Same rules, and end with the NIGHTSHIFT line."""


def log(msg):
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def parse(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def sh(cmd, cwd=None, env=None):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"`{' '.join(cmd[:3])}` failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def load_config():
    path = HOME / "config.json"
    if not path.exists():
        sys.exit(f"No config: copy config.example.json to {path} and edit it.")
    return json.loads(path.read_text())


# --- when the runner may use an account ------------------------------------------------

def hm(s):
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def is_workday(cfg, day):
    return DAYS[day.weekday()] in cfg["workdays"]


def night(cfg, now):
    """The runner works any time except on workdays between stop_at and night_start."""
    return not (is_workday(cfg, now) and hm(cfg["stop_at"]) <= now.time() < hm(cfg["night_start"]))


def next_work_start(cfg, now):
    for i in range(8):
        day = now.date() + dt.timedelta(days=i)
        start = dt.datetime.combine(day, hm(cfg["work_start"]))
        if start > now and is_workday(cfg, day):
            return start
    return now + dt.timedelta(days=8)


def workdays_between(cfg, a, b):
    n, day = 0, a.date()
    while day <= b.date():
        start = dt.datetime.combine(day, hm(cfg["work_start"]))
        n += is_workday(cfg, day) and a <= start < b
        day += dt.timedelta(days=1)
    return n


def window_open(r, now):
    return bool(r) and r["five_reset"] > now.timestamp()


def blocker(cfg, r, now):
    """Why an account can't take work now, or None. r is its latest usage reading (or None)."""
    work = next_work_start(cfg, now)
    if window_open(r, now):
        if r["five_reset"] > work.timestamp():
            return "its 5h window runs into work hours"
        if r["five_pct"] >= cfg["max_pct"]:
            return "5h window used up"
    elif now + FIVE_HOURS > work:  # the next message would open a window that's still running at work start
        return "a new 5h window would run into work hours"
    if r and r["week_reset"] > now.timestamp():
        # Leave day_use_pct of the weekly limit for each workday before it resets.
        keep = cfg["day_use_pct"] * workdays_between(cfg, now, dt.datetime.fromtimestamp(r["week_reset"]))
        if r["week_pct"] >= min(cfg["max_pct"], 100 - keep):
            return "weekly budget reached"
    return None


# --- state -----------------------------------------------------------------------------

def db():
    HOME.mkdir(exist_ok=True)
    c = sqlite3.connect(HOME / "state.db", timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.executescript("""
        create table if not exists tasks(
            id text primary key, repo text, num int, title text, body text, url text, base text, created text,
            status text default 'queued', account text, session text, worktree text, branch text, pid int,
            fails int default 0, cost real default 0, note text, updated text);
        create table if not exists usage(
            account text primary key, five_pct real, five_reset int, week_pct real, week_reset int, at int);
    """)
    return c


def update(c, tid, **kw):
    kw["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    c.execute(f"update tasks set {', '.join(k + '=?' for k in kw)} where id=?", [*kw.values(), tid])


def reading(c, acct):
    row = c.execute("select * from usage where account=?", (acct,)).fetchone()
    return dict(row) if row else None


def save_reading(c, acct, ev):
    # ponytail: stream-json's rate_limit_event isn't documented; if a Claude Code update changes it, `probe` shows it.
    w = ev.get("rate_limit_info", {}).get("unifiedWindows")
    if not w:
        log(f"{acct}: rate_limit_event without usage windows: {json.dumps(ev)[:300]}")
        return reading(c, acct)
    five, week = w.get("five_hour") or {}, w.get("seven_day") or {}
    r = {"account": acct, "five_pct": round(five.get("utilization", 0) * 100), "five_reset": five.get("resetsAt", 0),
         "week_pct": round(week.get("utilization", 0) * 100), "week_reset": week.get("resetsAt", 0),
         "at": int(time.time())}
    c.execute("insert or replace into usage values(:account, :five_pct, :five_reset, :week_pct, :week_reset, :at)", r)
    return r


def slug(s, n=60):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n]


# --- Claude ----------------------------------------------------------------------------

def claude_env(acct):
    """Every account shares ~/.claude, so any session can be resumed whichever account is logged in;
    the account for a run is picked by its token alone."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC_"))}
    if acct != "login":  # "login" = whatever account `claude` is logged in with
        r = subprocess.run(["security", "find-generic-password", "-s", "nightshift", "-a", acct, "-w"],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"no Keychain token for account {acct!r} (see README)")
        env["CLAUDE_CODE_OAUTH_TOKEN"] = r.stdout.strip()
    return env


def probe(cfg, c, acct):
    """One tiny Haiku message, to read the account's usage. Opens a 5h window if none is open."""
    (HOME / "probe").mkdir(exist_ok=True)
    try:
        out = subprocess.run(
            [cfg["claude"], "-p", "Reply with just: ok", "--model", "haiku", "--no-session-persistence",
             "--output-format", "stream-json", "--verbose"],
            cwd=HOME / "probe", env=claude_env(acct), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=180).stdout
    except (RuntimeError, subprocess.TimeoutExpired) as e:
        log(f"{acct}: probe failed: {e}")
        return None
    for line in out.splitlines():
        ev = parse(line)
        if ev.get("type") == "rate_limit_event":
            return save_reading(c, acct, ev)
    log(f"{acct}: probe got no usage reading: {out.strip()[-300:]}")
    return None


# --- scheduling --------------------------------------------------------------------------

def sync(cfg, c):
    issues = json.loads(sh(["gh", "search", "issues", "--label", cfg["label"], "--assignee", "@me", "--state", "open",
                            "--json", "number,title,body,url,repository,createdAt", "--limit", "100"]))
    seen = set()
    for i in issues:
        repo = i["repository"]["nameWithOwner"]
        if repo not in cfg["repos"]:
            log(f"skipping {i['url']}: add {repo} to repos in config.json")
            continue
        tid = f"{repo}#{i['number']}"
        seen.add(tid)
        base = re.search(r"^base:\s*(\S+)", i["body"] or "", re.I | re.M)
        c.execute("""
            insert into tasks(id, repo, num, title, body, url, base, created) values(?, ?, ?, ?, ?, ?, ?, ?)
            on conflict(id) do update set title=excluded.title, body=excluded.body,
                status=case when status='closed' then (case when session is null then 'queued' else 'paused' end)
                            else status end""",
                  (tid, repo, i["number"], i["title"], i["body"] or "", i["url"], base and base.group(1), i["createdAt"]))
    for t in c.execute("select id from tasks where status in ('queued', 'paused', 'held')").fetchall():
        if t["id"] not in seen:  # closed, unlabelled or unassigned
            update(c, t["id"], status="closed")


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def tick(cfg):
    c, now = db(), dt.datetime.now()
    running = []
    for t in c.execute("select * from tasks where status='running'").fetchall():
        if alive(t["pid"]):
            running.append(t)
        else:
            update(c, t["id"], status="paused", pid=None, note="runner process died")
    if not night(cfg, now):
        for t in running:  # workers stop themselves at stop_at; this is the backstop
            os.killpg(t["pid"], signal.SIGTERM)
        return
    if (HOME / "paused").exists():
        return log("paused (`nightshift.py unpause` to resume)")
    try:
        sync(cfg, c)
    except RuntimeError as e:
        log(f"GitHub sync failed, using known tasks: {e}")
    todo = c.execute("select * from tasks where status in ('queued', 'paused') "
                     "order by status='paused' desc, created").fetchall()
    if running or todo:
        subprocess.Popen(["caffeinate", "-i", "-t", "400"])  # keep the Mac awake until the next tick
    busy = {t["account"] for t in running}
    readings = {a: reading(c, a) for a in cfg["accounts"]}
    # Use up open windows first, then the account whose weekly limit resets soonest.
    free = sorted((a for a in cfg["accounts"] if a not in busy),
                  key=lambda a: (not window_open(readings[a], now), (readings[a] or {}).get("week_reset") or 2 ** 40))
    for acct in free:
        if not todo:
            break
        r = readings[acct]
        if (not r or time.time() - r["at"] > STALE_SECONDS) and (
                window_open(r, now) or now + FIVE_HOURS <= next_work_start(cfg, now)):
            r = probe(cfg, c, acct)
            if not r:
                continue
        why = blocker(cfg, r, now)
        if why:
            log(f"{acct}: {why}")
            continue
        t = todo.pop(0)
        update(c, t["id"], status="running", account=acct)
        (HOME / "logs").mkdir(exist_ok=True)
        out = open(HOME / "logs" / f"{slug(t['id'])}.log", "a")
        p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "work", t["id"], acct],
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        update(c, t["id"], pid=p.pid)
        log(f"{acct}: started {t['id']} {t['title']}")


def make_worktree(cfg, t):
    path = cfg["repos"][t["repo"]]["path"]
    sh(["git", "fetch", "-q", "origin"], path)
    base = t["base"] or sh(["git", "rev-parse", "--abbrev-ref", "origin/HEAD"], path).strip().split("/", 1)[1]
    branch = f"nightshift/{t['num']}-{slug(t['title'], 40)}"
    wt = str(HOME / "work" / slug(t["id"]))
    exists = subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{branch}"], cwd=path,
                            capture_output=True).returncode == 0
    sh(["git", "worktree", "add", wt, branch] if exists else
       ["git", "worktree", "add", "-b", branch, wt, f"origin/{base}"], path)
    return {"worktree": wt, "branch": branch, "base": base}


def work(cfg, tid, acct):
    """One run of one task on one account. Started by `tick`, in its own process group."""
    c = db()
    t = dict(c.execute("select * from tasks where id=?", (tid,)).fetchone())
    try:
        env = claude_env(acct)
        if not t["worktree"]:
            t.update(make_worktree(cfg, t))
            update(c, tid, worktree=t["worktree"], branch=t["branch"], base=t["base"])
            setup = cfg["repos"][t["repo"]].get("setup")
            if setup:
                sh(["sh", "-c", setup], t["worktree"])
    except RuntimeError as e:
        return update(c, tid, status="blocked", pid=None, note=str(e))
    first = not t["session"]
    sid = t["session"] or str(uuid.uuid4())
    update(c, tid, session=sid)
    cmd = [cfg["claude"], "-p", (TASK if first else RESUME).format(**t), "--model", cfg["model"],
           "--permission-mode", cfg["permission_mode"], "--output-format", "stream-json", "--verbose"]
    cmd += ["--session-id", sid] if first else ["--resume", sid]
    log(f"{acct}: {'starting' if first else 'resuming'} {tid} (session {sid}) in {t['worktree']}")
    proc = subprocess.Popen(cmd, cwd=t["worktree"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    latest, stopped, started = {"r": reading(c, acct)}, [], time.time()

    def watchdog():
        while proc.poll() is None:
            now = dt.datetime.now()
            why = ("stop time" if not night(cfg, now) else
                   "time cap" if time.time() - started > cfg["max_minutes_per_run"] * 60 else
                   blocker(cfg, latest["r"], now))
            if why:
                stopped.append(why)
                proc.terminate()  # the session is saved as it goes; the next run resumes it
                return
            time.sleep(20)

    threading.Thread(target=watchdog, daemon=True).start()
    result = {}
    for line in proc.stdout:
        print(line, end="", flush=True)
        ev = parse(line)
        if ev.get("type") == "rate_limit_event":
            latest["r"] = save_reading(c, acct, ev)
        elif ev.get("type") == "result":
            result = ev
    proc.wait()

    text = result.get("result") or ""
    verdict = re.search(r"NIGHTSHIFT: (done|blocked)\b[ \t]*(.*)", text)
    if stopped:
        status, note = "paused", stopped[0]
    elif verdict:
        status, note = verdict.group(1), verdict.group(2).strip()
    elif "hit your" in text and "limit" in text:  # usage limit hit before the watchdog caught it
        status, note = "paused", text.strip()[:200]
    else:
        t["fails"] += 1
        status = "failed" if t["fails"] >= cfg["max_fails"] else "paused"
        note = "ended without a verdict: " + (text.strip()[-200:] or f"exit {proc.returncode}")
    update(c, tid, status=status, note=note, pid=None, fails=t["fails"],
           cost=t["cost"] + (result.get("total_cost_usd") or 0))
    log(f"{acct}: {tid} -> {status}: {note}")


# --- commands --------------------------------------------------------------------------

def find(c, ref):
    rows = c.execute("select * from tasks where id=? or num=?", (ref, ref)).fetchall()
    if len(rows) != 1:
        sys.exit(f"{len(rows)} tasks match {ref!r}; use the full id, like owner/repo#12")
    return rows[0]


def when(ts):
    return f"{dt.datetime.fromtimestamp(ts):%a %H:%M}" if ts else "-"


def status(cfg):
    c, now = db(), dt.datetime.now()
    state = "paused" if (HOME / "paused").exists() else "on" if night(cfg, now) else "off for the day"
    print(f"Runner {state}. Next work start {next_work_start(cfg, now):%a %H:%M}.\n")
    for a in cfg["accounts"]:
        r = reading(c, a)
        if not r:
            print(f"  {a:10} no reading yet (`nightshift.py probe {a}`)")
            continue
        print(f"  {a:10} 5h {r['five_pct']:3.0f}% resets {when(r['five_reset'])}   "
              f"week {r['week_pct']:3.0f}% resets {when(r['week_reset'])}   "
              f"read {int((time.time() - r['at']) / 60)}m ago   {blocker(cfg, r, now) or 'usable'}")
    print()
    for t in c.execute("select * from tasks where status != 'closed' order by updated desc"):
        print(f"  {t['status']:8} {t['id']:36} {t['account'] or '':10} ${t['cost']:6.2f}  {t['title'][:50]}")
        if t["note"]:
            print(f"  {'':8} {t['note'][:150]}")


def resume(cfg, ref):
    c = db()
    t = find(c, ref)
    if not t["session"]:
        sys.exit(f"{t['id']} hasn't started yet.")
    if t["status"] == "running" and alive(t["pid"]):
        os.killpg(t["pid"], signal.SIGTERM)
        time.sleep(2)
    update(c, t["id"], status="held", pid=None, note="held: resumed by hand")
    print(f"{t['id']} is held: the runner leaves it alone until `nightshift.py release {t['num']}`.")
    os.chdir(t["worktree"])
    os.execvp("claude", ["claude", "--resume", t["session"]])


def release(cfg, ref):
    c = db()
    t = find(c, ref)
    update(c, t["id"], status="paused" if t["session"] else "queued", fails=0, note="released")
    print(f"{t['id']} goes back to the runner tonight.")


def probe_cmd(cfg, accounts):
    c = db()
    for a in accounts or cfg["accounts"]:
        try:
            who = json.loads(sh([cfg["claude"], "auth", "status"], env=claude_env(a)))
            who = who.get("email") or who.get("authMethod")
        except (RuntimeError, ValueError) as e:
            who = f"? ({e})"
        r = probe(cfg, c, a)
        usage = (f"5h {r['five_pct']:.0f}% resets {when(r['five_reset'])}, week {r['week_pct']:.0f}% "
                 f"resets {when(r['week_reset'])}") if r else "no reading"
        print(f"  {a:10} {who}   {usage}")


def install(cfg):
    plist = Path.home() / "Library/LaunchAgents/com.revocare.nightshift.plist"
    path = os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep) if "cmux.app" not in p)
    plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.revocare.nightshift</string>
  <key>ProgramArguments</key><array>
    <string>{sys.executable}</string><string>{os.path.abspath(__file__)}</string><string>tick</string>
  </array>
  <key>StartInterval</key><integer>300</integer>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>{path}</string></dict>
  <key>StandardOutPath</key><string>{HOME / "tick.log"}</string>
  <key>StandardErrorPath</key><string>{HOME / "tick.log"}</string>
</dict></plist>
""")
    target = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{target}/com.revocare.nightshift"], capture_output=True)
    sh(["launchctl", "bootstrap", target, str(plist)])
    print(f"Installed {plist}; tick runs every 5 minutes, log in {HOME / 'tick.log'}.")


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("status", [])
    if cmd in ("pause", "unpause"):
        HOME.mkdir(exist_ok=True)
        flag = HOME / "paused"
        flag.touch() if cmd == "pause" else flag.unlink(missing_ok=True)
        return print(f"{cmd}d")
    cfg = load_config()
    commands = {
        "tick": lambda: tick(cfg),
        "work": lambda: work(cfg, *args),
        "status": lambda: status(cfg),
        "resume": lambda: resume(cfg, *args),
        "release": lambda: release(cfg, *args),
        "probe": lambda: probe_cmd(cfg, args),
        "install": lambda: install(cfg),
    }
    if cmd not in commands:
        sys.exit(__doc__)
    commands[cmd]()


if __name__ == "__main__":
    main(sys.argv[1:])
