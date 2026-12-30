#!/usr/bin/env python3
"""Night Shift: works through your `nightshift` GitHub issues overnight with Claude Code,
spread over your Claude accounts, without eating into your working-hours usage.

  nightshift.py ui                open the page: add tasks, answer questions, see progress, change settings
  nightshift.py status            tasks, and each account's 5h/weekly usage
  nightshift.py start <issue>     run a task now, whatever the time, until it's done or your limit is nearly used up
  nightshift.py hold <issue>      stop a task and leave it alone until you `start` or `release` it
  nightshift.py resume <issue>    open a task's Claude session here (the runner leaves it alone after)
  nightshift.py release <issue>   hand a held, blocked or failed task back to the runner
  nightshift.py probe [account]   refresh and show each account's usage
  nightshift.py pause | unpause   stop or allow starting new runs
  nightshift.py install           turn on the schedule: `tick` every 5 minutes, and the page always up
  nightshift.py uninstall         turn it off and remove what `install` added
  nightshift.py update            get the newest version from GitHub and restart; runs in progress carry on
  nightshift.py tick              one scheduling pass (launchd runs this)
"""
import datetime as dt
import json
import os
import plistlib
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from xml.sax.saxutils import escape

HOME = Path(os.environ.get("NIGHTSHIFT_HOME", Path.home() / ".nightshift"))
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
FIVE_HOURS = dt.timedelta(hours=5)
STALE_SECONDS = 600
AGENT = "com.revocare.nightshift"  # launchd label
APP = next((p for p in Path(__file__).resolve().parents if p.suffix == ".app"), None)  # set when running from the app
INFO = plistlib.loads((APP / "Contents/Info.plist").read_bytes()) if APP else {}
VERSION = f"{INFO['CFBundleShortVersionString']} ({INFO['Commit'][:7]})" if APP else None
REPO = "maheshBawa/nightshift"  # where updates come from: whatever is on its main branch
PLAN = Path.home() / ".claude/commands/nightshift-plan.md"
sys.dont_write_bytecode = True  # a __pycache__ inside the app would break its signature

DEFAULTS = {  # ~/.nightshift/config.json overrides any of these
    "accounts": [], "repos": {}, "claude": "claude", "label": "nightshift",
    "workdays": ["Mon", "Tue", "Wed", "Thu", "Fri"],
    "work_start": "09:00", "stop_at": "08:30", "check_at": "18:30", "night_start": "19:00",
    "max_pct": 95, "day_use_pct": 15,
    "model": "opus", "effort": "high", "permission_mode": "auto", "max_minutes_per_run": 180, "max_fails": 3,
}

MARK = "<!-- nightshift -->"  # tells the runner's own issue comments from yours: both come from your login
TEAM = ("OWNER", "MEMBER", "COLLABORATOR")  # only their replies restart a task

BY_HAND, IN_TERMINAL = "paused by hand", "opened in a terminal"  # why a task is held

TASK = """You're working unattended overnight on GitHub issue {url} ({repo}).

# {title}

{body}

How to work:
- You're in your own clone, on branch `{branch}`, based on `{base}`. Stay in it, and follow the repo's CLAUDE.md.
- Read the issue's comments first: `gh issue view {url} --comments`.
- Do what the issue asks and meet its "Done when" with the smallest change that does it. Add or update tests and run them.
- Commit as you go, staging only files you changed (never `git add -A`). Never push to `{base}`, main or master, never merge, never force-push.
- Nobody can answer questions tonight. If you're blocked (unclear requirement, missing access, a decision only a person can make), stop. Don't comment on the issue yourself: your final message is posted there, so make it the questions you need answered.

When the work is done:
1. Review it. Start one fresh subagent and give it only the issue text and the command `git diff origin/{base}...HEAD`. Ask for real bugs, "Done when" points that were missed, and missing tests, not style. Wait for its answer, check each finding against the code, and fix the ones that hold.
2. Push `{branch}` and open a draft PR into `{base}` with `gh pr create --draft`, following the repo's PR template if it has one. Start the body with "Closes {url}". Say what changed, how you tested it, what the review found, and any open questions.
3. Wait for CI with `gh pr checks <PR> --watch --fail-fast` (run it again if it times out; having no checks is fine). Fix failures your change caused and push again, up to three rounds.

End your final message with exactly one line: `NIGHTSHIFT: done <PR url>` (add `CI failing: <why>` if it still is) or `NIGHTSHIFT: blocked <one-line reason>`."""

RESUME = """This is a new run of the same task; the last one stopped ({note}). There may be answers or new details: \
run `gh issue view {url} --comments`, and `gh pr view --comments` if you've opened a PR. Check `git status` and `git log`, \
then carry on where you left off. The same rules and finishing steps apply, and end with the NIGHTSHIFT line."""

CHECK = """A coding agent will work on this GitHub issue overnight. It has the repo, and nobody to ask. \
Which questions must be answered before it starts?

# {title}

{body}

Only ask when a wrong guess would waste the night's work: the issue could mean clearly different things, a needed fact \
is missing, or nobody could tell when it's finished. For anything smaller, like edge cases, naming or wording, the agent \
picks a sensible default and notes it in the PR, so don't ask. Don't ask what it can find in the code either. Most \
issues need no questions. Ask at most three, one sentence each."""
QUESTIONS = json.dumps({"type": "object", "required": ["questions"], "properties": {
    "questions": {"type": "array", "items": {"type": "string"}}}})


def log(msg, to=None):
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", file=to, flush=True)


def parse(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def sh(cmd, cwd=None, env=None):
    try:
        r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError(f"`{cmd[0]}` isn't installed, or isn't on your shell's PATH")
    if r.returncode:
        raise RuntimeError(f"`{' '.join(cmd[:3])}` failed: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def load_config():
    path = HOME / "config.json"
    return {**DEFAULTS, **(json.loads(path.read_text()) if path.exists() else {})}


def save_config(**changes):
    HOME.mkdir(exist_ok=True)
    path, new = HOME / "config.json", HOME / "config.json.new"
    new.write_text(json.dumps({**(json.loads(path.read_text()) if path.exists() else {}), **changes}, indent=2) + "\n")
    new.replace(path)


def fix_path():
    """Apps opened from Finder get a bare PATH without gh or claude, so take the one your shell sets up."""
    if shutil.which("gh") and shutil.which("claude"):
        return
    r = subprocess.run([os.environ.get("SHELL", "/bin/zsh"), "-lic", 'printf "\\nPATH=%s\\n" "$PATH"'],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True)
    found = re.findall(r"^PATH=(.+)$", r.stdout, re.M)
    if found:
        os.environ["PATH"] = found[-1]


def own_path():
    """PATH without cmux's `claude`, which wraps the real one to track terminal sessions."""
    return os.pathsep.join(p for p in os.environ["PATH"].split(os.pathsep) if "cmux.app" not in p)


# --- when the runner may use an account ------------------------------------------------

def hm(s):
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def is_workday(cfg, day):
    return DAYS[day.weekday()] in cfg["workdays"]


def night(cfg, now):
    """The runner works any time except on workdays between stop_at and night_start."""
    return not (is_workday(cfg, now) and hm(cfg["stop_at"]) <= now.time() < hm(cfg["night_start"]))


def next_change(cfg, now):
    """When the runner next starts or stops, or None if it never does (no workdays)."""
    for i in range(8):
        for key in ("stop_at", "night_start"):
            at = dt.datetime.combine(now.date() + dt.timedelta(days=i), hm(cfg[key]))
            if at > now and night(cfg, at) != night(cfg, now):
                return at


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


def day_use(cfg, rows):
    """Average weekly % a working day takes, from (at, week_pct, week_reset) rows of one account, or None."""
    used = days = 0
    for a, b in zip(rows, rows[1:]):
        n = workdays_between(cfg, dt.datetime.fromtimestamp(a[0]), dt.datetime.fromtimestamp(b[0]))
        if n and a[2] == b[2]:  # same week, with a working day in between
            used, days = used + b[1] - a[1], days + n
    return used / days if days else None


def window_open(r, now):
    return bool(r) and r["five_reset"] > now.timestamp()


def week_cap(cfg, r, now):
    """How far the runner may push the weekly %: it leaves day_use_pct for each workday before the reset."""
    keep = cfg["day_use_pct"] * workdays_between(cfg, now, dt.datetime.fromtimestamp(r["week_reset"]))
    return min(cfg["max_pct"], 100 - keep)


def used_up(cfg, r, now):
    """Why an account has nothing left, or None. The only rule for a run you start yourself."""
    if window_open(r, now) and r["five_pct"] >= cfg["max_pct"]:
        return "5h window used up"
    if r and r["week_reset"] > now.timestamp() and r["week_pct"] >= cfg["max_pct"]:
        return "weekly limit used up"
    return None


def blocker(cfg, r, now):
    """Why the runner can't use an account now, or None. r is its latest usage reading (or None)."""
    work = next_work_start(cfg, now)
    if used_up(cfg, r, now):
        return used_up(cfg, r, now)
    if window_open(r, now):
        if r["five_reset"] > work.timestamp():
            return "its 5h window runs into work hours"
    elif now + FIVE_HOURS > work:  # the next message would open a window that's still running at work start
        return "a new 5h window would run into work hours"
    if r and r["week_reset"] > now.timestamp() and r["week_pct"] >= week_cap(cfg, r, now):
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
            model text, effort text, checked int default 0, status text default 'queued', account text,
            session text, clone text, branch text, pid int, fails int default 0, cost real default 0,
            note text, updated text, by_hand int default 0);
        create table if not exists usage(
            account text primary key, five_pct real, five_reset int, week_pct real, week_reset int, at int);
        create table if not exists usage_log(  -- every change in usage, to measure what a working day takes
            account text, five_pct real, five_reset int, week_pct real, week_reset int, at int,
            primary key(account, week_reset, week_pct, five_reset, five_pct));
    """)
    if not any(col["name"] == "by_hand" for col in c.execute("pragma table_info(tasks)")):  # a state.db from before it
        c.execute("alter table tasks add column by_hand int default 0")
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
    for into in ("replace into usage", "ignore into usage_log"):
        c.execute(f"insert or {into} values(:account, :five_pct, :five_reset, :week_pct, :week_reset, :at)", r)
    return r


def slug(s, n=60):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:n]


# --- Claude ----------------------------------------------------------------------------

def save_token(acct, token):
    # Through stdin, so the token never shows up in the process list. Callers check that both are plain characters.
    subprocess.run(["security", "-i"], input=f"add-generic-password -U -s nightshift -a {acct} -w {token}\n",
                   capture_output=True, text=True)
    if claude_env(acct)["CLAUDE_CODE_OAUTH_TOKEN"] != token:
        raise RuntimeError("couldn't save the token in the Keychain")


def claude_env(acct, token=None):
    """Every account shares ~/.claude, so any session can be resumed whichever account is logged in;
    the account for a run is picked by its token alone."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC_"))}
    env["PATH"] = own_path()
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = token
    elif acct != "login":  # "login" = whatever account `claude` is logged in with
        r = subprocess.run(["security", "find-generic-password", "-s", "nightshift", "-a", acct, "-w"],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"no token for account {acct!r}: add it again in the page's settings")
        env["CLAUDE_CODE_OAUTH_TOKEN"] = r.stdout.strip()
    return env


def ask(cfg, c, acct, prompt, *flags, token=None):
    """One small Claude call with no tools. Returns its result event ({} if it failed) and saves the usage it reports."""
    (HOME / "probe").mkdir(exist_ok=True)
    try:
        out = subprocess.run(
            [cfg["claude"], "-p", prompt, "--tools", "", "--setting-sources", "project", "--no-session-persistence",
             "--output-format", "stream-json", "--verbose", *flags],
            cwd=HOME / "probe", env=claude_env(acct, token), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=180).stdout
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        log(f"{acct}: Claude call failed: {e}")
        return {}
    result = {}
    for line in out.splitlines():
        ev = parse(line)
        if ev.get("type") == "rate_limit_event":
            save_reading(c, acct, ev)
        elif ev.get("type") == "result":
            result = ev
    if not result or result.get("is_error"):
        log(f"{acct}: Claude call failed: {result.get('result') or out.strip()[-300:]}")
        return {}
    return result


def models(cfg):
    """The models in Claude Code's /model menu that can do a night's work. Asking for the list uses none of the limit."""
    (HOME / "probe").mkdir(exist_ok=True)
    out = subprocess.run(
        [cfg["claude"], "-p", "--setting-sources", "project", "--no-session-persistence",
         "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"],
        input=json.dumps({"type": "control_request", "request_id": "1", "request": {"subtype": "initialize"}}) + "\n",
        cwd=HOME / "probe", env=claude_env((cfg["accounts"] or ["login"])[0]), capture_output=True, text=True, timeout=60).stdout
    # ponytail: the Agent SDK's own handshake, not a documented CLI feature. If it changes, the page falls back to short names.
    found = next((e["response"].get("response", {}).get("models", []) for e in map(parse, out.splitlines())
                  if e.get("type") == "control_response"), [])
    return [{"id": m.get("resolvedModel") or m["value"], "alias": m["value"], "name": m["displayName"],
             "older": bool(m.get("overflow")), "efforts": m.get("supportedEffortLevels") or []}
            for m in found if m["value"] != "default" and (m.get("supportsAutoMode") or cfg["permission_mode"] != "auto")]


def probe(cfg, c, acct):
    """A fresh usage reading, or None. Opens a 5h window if none is open."""
    since = int(time.time())
    ask(cfg, c, acct, "Reply with just: ok", "--model", "haiku")
    r = reading(c, acct)
    return r if r and r["at"] >= since else None


# --- scheduling --------------------------------------------------------------------------

def setting(body, key):
    """An optional `key: value` line in the issue: base, model or effort."""
    m = re.search(rf"^{key}:[ \t]*(\w[\w./\[\]-]*)\s*$", body, re.I | re.M)
    return m and m.group(1)


def sync(cfg, c, repos=None):
    seen, repos = set(), repos or cfg["repos"]
    for repo in repos:  # not `gh search`: its index lags, and it doesn't follow renamed repos
        for i in json.loads(sh(["gh", "issue", "list", "-R", repo, "--label", cfg["label"], "--assignee", "@me",
                                "--state", "open", "--json", "number,title,body,url,createdAt", "--limit", "100"])):
            tid = f"{repo}#{i['number']}"
            seen.add(tid)
            c.execute("""
                insert into tasks(id, repo, num, title, body, url, created, base, model, effort)
                values(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                on conflict(id) do update set title=excluded.title, body=excluded.body,
                    model=excluded.model, effort=excluded.effort,
                    base=case when clone is null then excluded.base else base end,
                    status=case when status='closed' then (case when session is null then 'queued' else 'paused' end)
                                else status end""",
                      (tid, repo, i["number"], i["title"], i["body"], i["url"], i["createdAt"],
                       *(setting(i["body"], k) for k in ("base", "model", "effort"))))
    for t in c.execute("select * from tasks where status not in ('running', 'closed')").fetchall():
        if t["id"] not in seen and (t["repo"] in repos or t["repo"] not in cfg["repos"]):  # closed, unlabelled or unassigned
            update(c, t["id"], status="closed")
            drop_clone(c, t)


def comment(t, text):
    try:
        sh(["gh", "issue", "comment", t["url"], "--body", f"{text}\n\nReply here and I'll pick it up again.\n{MARK}"])
    except RuntimeError as e:
        log(f"{t['id']}: couldn't comment: {e}")


def answered(comments, since):
    """Did someone on the team comment after `since` (a timestamp)?"""
    return any(MARK not in m["body"] and m["authorAssociation"] in TEAM
               and dt.datetime.strptime(m["createdAt"] + "+0000", "%Y-%m-%dT%H:%M:%SZ%z").timestamp() > since
               for m in comments)


def requeue(c):
    """A reply on a blocked or failed task's issue puts it back in the queue."""
    for t in c.execute("select * from tasks where status in ('blocked', 'failed')").fetchall():
        comments = json.loads(sh(["gh", "issue", "view", t["url"], "--json", "comments"]))["comments"]
        if answered(comments, dt.datetime.fromisoformat(t["updated"]).timestamp()):
            update(c, t["id"], status="paused" if t["session"] else "queued", fails=0, note="answered on the issue")


def check(cfg, c, now):
    """Ask on the issue about anything unclear, from check_at on, while there's still someone to answer."""
    todo = c.execute("select * from tasks where status='queued' and checked=0").fetchall()
    acct = next((a for a in cfg["accounts"] if not blocker(cfg, reading(c, a), now)), None)
    for t in todo if acct else []:
        out = ask(cfg, c, acct, CHECK.format(**t), "--model", "sonnet", "--json-schema", QUESTIONS).get("structured_output")
        if out is None:
            continue  # try again next tick
        update(c, t["id"], checked=1)
        if out["questions"]:
            update(c, t["id"], status="blocked", note="needs answers: " + " ".join(out["questions"]))
            comment(t, "Before I start on this tonight:\n\n" + "\n".join(f"- {q}" for q in out["questions"]))
        log(f"checked {t['id']}: {len(out['questions'])} questions")


def digest(c, now):
    """Once per workday, at the first tick after stop_at: a notification with how the night went."""
    f = HOME / "last_digest"
    last = f.read_text() if f.exists() else ""
    if last[:10] == str(now.date()):
        return
    f.write_text(now.isoformat(timespec="seconds"))
    counts = c.execute("select status, count(*) from tasks where updated > ? and status in "
                       "('done', 'blocked', 'failed', 'paused') group by status", (last,)).fetchall()
    if counts:
        usage = ", ".join(f"{u['account']} {u['week_pct']:.0f}%" for u in c.execute("select * from usage order by account"))
        text = ", ".join(f"{n} {status}" for status, n in counts) + f". Weekly use: {usage}"
        if not APP or subprocess.run([APP / "Contents/MacOS/NightShift", "notify", text]).returncode:
            subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'display notification (item 1 of argv) with title "Night Shift"', "-e", "end run", text])


def log_path(t):
    return HOME / "logs" / f"{slug(t['id'])}.log"


def alive(t):
    """Is this task's worker still running? Goes by its command too, because macOS gives old pids to other programs."""
    ps = ["ps", "-ww", "-o", "command=", "-p", str(t["pid"])]
    return bool(t["pid"]) and f" work {t['id']} " in subprocess.run(ps, capture_output=True, text=True).stdout


def free_accounts(cfg, c, now):
    """(account, reading) for each account without a run. Open windows are used up first, then the weekly limit that resets soonest."""
    busy = {t["account"] for t in c.execute("select account from tasks where status='running'")}
    free = [(a, reading(c, a)) for a in cfg["accounts"] if a not in busy]
    return sorted(free, key=lambda f: (not window_open(f[1], now), (f[1] or {}).get("week_reset") or 2 ** 40))


def start(c, t, acct, by_hand=False):
    """Start a run in the background. False if the task or the account was taken in the meantime."""
    (HOME / "logs").mkdir(exist_ok=True)
    c.execute("begin immediate")  # nobody else can start or stop a task until its pid is saved
    try:
        now = c.execute("select status from tasks where id=?", (t["id"],)).fetchone()["status"]
        if (now not in ("queued", "paused") and not (by_hand and now == "held")
                or c.execute("select 1 from tasks where status='running' and account=?", (acct,)).fetchone()):
            return False
        with open(log_path(t), "a") as out:
            p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "work", t["id"], acct],
                                 start_new_session=True, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
        update(c, t["id"], status="running", account=acct, pid=p.pid, by_hand=by_hand)
    finally:
        c.execute("commit")
    log(f"{acct}: started {t['id']} {t['title']}")
    return True


def start_now(cfg, c, t):
    """Run a task straight away because you asked, also in working hours. Returns the account it runs on."""
    now, why = dt.datetime.now(), None
    for acct, r in free_accounts(cfg, c, now):
        why = used_up(cfg, r, now)
        if why:
            why = f"{acct}: {why} until {when(r['five_reset'] if why.startswith('5h') else r['week_reset'])}."
        elif start(c, t, acct, by_hand=True):
            return acct
    busy = c.execute("select account, id from tasks where status='running'").fetchone()
    raise RuntimeError(why or (f"{busy['account']} is busy with {busy['id']}. Pause that first." if busy
                               else "Add a Claude account in Settings first."))


def halt(c, t, status, note):
    """Stop a task's run, if it has one, and set it aside. Claude saves the session as it goes, so nothing is lost.
    False if the run finished by itself first."""
    ran = t["status"] == "running"
    if ran and alive(t):
        os.killpg(t["pid"], signal.SIGTERM)
        try:
            for i in range(100):  # the worker is gone at once; Claude and its commands need a moment
                os.killpg(t["pid"], 0)
                time.sleep(.1)
            os.killpg(t["pid"], signal.SIGKILL)
        except OSError:
            pass  # they're all gone
    if ran and c.execute("select status from tasks where id=?", (t["id"],)).fetchone()["status"] in ("done", "blocked", "failed"):
        return False
    update(c, t["id"], status=status, pid=None, note=note)
    if ran:
        with open(log_path(t), "a") as out:
            log(f"{t['account']}: {t['id']} -> {status}: {note}", out)
    return True


def stay_awake(how):
    """Until the next tick. In its own session, because launchd kills what a tick leaves in its group."""
    subprocess.Popen(["caffeinate", how, "-t", "400"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def unreadable(cfg):
    """Repos this process can't open, with the reason: usually macOS guarding the folder they're in."""
    bad = {}
    for repo, r in cfg["repos"].items():
        try:
            os.listdir(r["path"])
        except OSError as e:
            bad[repo] = e.strerror
    return bad


def tick(cfg):
    c, now = db(), dt.datetime.now()
    # On every tick, by day too: if macOS wants to ask about a folder, it does while you're around to answer.
    (HOME / "unreadable.json").write_text(json.dumps(unreadable(cfg)))
    running = []
    for t in c.execute("select * from tasks where status='running'").fetchall():
        if alive(t):
            running.append(t)
        else:
            update(c, t["id"], status="paused", pid=None, note="runner process died")
    if not night(cfg, now):
        for t in running:  # workers stop themselves at stop_at; this is the backstop
            if not t["by_hand"]:
                halt(c, t, "paused", "stop time")
        digest(c, now)
        if c.execute("select 1 from tasks where status in ('queued', 'paused')").fetchone():
            stay_awake("-s")  # a Mac that falls asleep before night_start never starts the night; -s: only on mains power
        if now.time() < hm(cfg["check_at"]):
            return
    if (HOME / "paused").exists():
        return log("paused (`nightshift.py unpause` to resume)")
    try:
        sync(cfg, c)
        requeue(c)
    except RuntimeError as e:
        log(f"GitHub sync failed, using known tasks: {e}")
    check(cfg, c, now)
    if not night(cfg, now):
        return
    todo = c.execute("select * from tasks where status in ('queued', 'paused') "
                     "order by status='paused' desc, created").fetchall()
    if running or todo:
        stay_awake("-i")
    for acct, r in free_accounts(cfg, c, now):
        if not todo:
            break
        if (not r or time.time() - r["at"] > STALE_SECONDS) and (
                window_open(r, now) or now + FIVE_HOURS <= next_work_start(cfg, now)):
            r = probe(cfg, c, acct)
            if not r:
                continue
        why = blocker(cfg, r, now)
        if why:
            log(f"{acct}: {why}")
            continue
        start(c, todo.pop(0), acct)


def make_clone(cfg, t):
    """A full local clone per task: hrm and platform can't be built in a git worktree (its .git is a file)."""
    path = cfg["repos"][t["repo"]]["path"]
    dest = str(HOME / "work" / slug(t["id"]))
    shutil.rmtree(dest, ignore_errors=True)  # left over from a clone that failed half-way
    sh(["git", "clone", "-q", "--no-checkout", path, dest])  # hardlinks the objects, so it's quick and small
    sh(["git", "remote", "set-url", "origin", sh(["git", "remote", "get-url", "origin"], path).strip()], dest)
    for key in ("user.name", "user.email"):
        value = subprocess.run(["git", "config", "--local", key], cwd=path, capture_output=True, text=True).stdout.strip()
        if value:
            sh(["git", "config", key, value], dest)
    sh(["git", "fetch", "-q", "--prune", "origin"], dest)
    sh(["git", "remote", "set-head", "origin", "-a"], dest)
    base = t["base"] or sh(["git", "rev-parse", "--abbrev-ref", "origin/HEAD"], dest).strip().split("/", 1)[1]
    branch = t["branch"] or f"nightshift/{t['num']}-{slug(t['title'], 40)}"
    pushed = subprocess.run(["git", "rev-parse", "-q", "--verify", f"origin/{branch}"], cwd=dest,
                            capture_output=True).returncode == 0
    sh(["git", "checkout", "-q", "--no-track", "-B", branch, f"origin/{branch if pushed else base}"], dest)
    return {"clone": dest, "branch": branch, "base": base}


def drop_clone(c, t):
    """Free a closed task's disk space, unless its clone has work that isn't on GitHub."""
    if not t["clone"] or not os.path.isdir(t["clone"]):
        return
    if (sh(["git", "status", "--porcelain"], t["clone"]).strip()
            or sh(["git", "log", "--oneline", "--branches", "--not", "--remotes"], t["clone"]).strip()):
        return log(f"{t['id']}: closed, but {t['clone']} has unpushed work, so it stays")
    shutil.rmtree(t["clone"])
    update(c, t["id"], clone=None)


def failed(cfg, t):
    t["fails"] += 1
    return "failed" if t["fails"] >= cfg["max_fails"] else "paused"


def work(cfg, tid, acct):
    """One run of one task on one account. Launched by `start`, in its own process group."""
    c = db()
    update(c, tid, pid=os.getpid())  # waits until `start` has saved the rest
    subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])  # no idle sleep while this runs; a closed lid still wins
    t = dict(c.execute("select * from tasks where id=?", (tid,)).fetchone())
    try:
        env = claude_env(acct)
        if not t["clone"]:
            log(f"{acct}: cloning {t['repo']}")
            t.update(make_clone(cfg, t))
            setup = cfg["repos"][t["repo"]].get("setup")
            if setup:
                sh(["sh", "-c", setup], t["clone"])
            update(c, tid, clone=t["clone"], branch=t["branch"], base=t["base"])
    except RuntimeError as e:  # often just the network, so try again; the next try starts from a new clone
        status = failed(cfg, t)
        log(f"{acct}: {tid} -> {status}: {e}")
        return update(c, tid, status=status, pid=None, fails=t["fails"], note=str(e))
    sid = t["session"] or str(uuid.uuid4())
    # Not just whether there's an id: a run paused in its first seconds has one, but nothing saved to resume.
    first = not any((Path.home() / ".claude/projects").glob(f"*/{sid}.jsonl"))
    update(c, tid, session=sid)
    cmd = [cfg["claude"], "-p", (TASK if first else RESUME).format(**t), "--model", t["model"] or cfg["model"],
           "--effort", t["effort"] or cfg["effort"], "--permission-mode", cfg["permission_mode"],
           "--output-format", "stream-json", "--verbose"]
    cmd += ["--session-id", sid] if first else ["--resume", sid]
    log(f"{acct}: {'starting' if first else 'resuming'} {tid} (session {sid}) in {t['clone']}")
    proc = subprocess.Popen(cmd, cwd=t["clone"], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)
    latest, stopped, started = {"r": reading(c, acct)}, [], time.monotonic()  # doesn't count time the Mac was asleep

    def watchdog():
        while proc.poll() is None:
            now = dt.datetime.now()
            why = ("time cap" if time.monotonic() - started > cfg["max_minutes_per_run"] * 60 else
                   used_up(cfg, latest["r"], now) if t["by_hand"] else
                   "stop time" if not night(cfg, now) else blocker(cfg, latest["r"], now))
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
    if verdict:
        status, note = verdict.group(1), verdict.group(2).strip()
    elif stopped:
        status, note = "paused", stopped[0]
    elif "hit your" in text and "limit" in text:  # usage limit hit before the watchdog caught it
        status, note = "paused", text.strip()[:200]
    else:
        status = failed(cfg, t)
        note = "ended without a verdict: " + (text.strip()[-200:] or f"exit {proc.returncode}")
    update(c, tid, status=status, note=note, pid=None, fails=t["fails"],
           cost=t["cost"] + (result.get("total_cost_usd") or 0))
    log(f"{acct}: {tid} -> {status}: {note}")
    if status == "blocked":
        comment(t, "I'm blocked on this.\n\n" + (re.sub(r"\n?.*NIGHTSHIFT: .*", "", text).strip() or note))
    elif status == "failed":
        comment(t, f"I gave up on this after {t['fails']} tries. The last one {note}")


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
        measured = day_use(cfg, c.execute("select at, week_pct, week_reset from usage_log where account=? order by at",
                                          (a,)).fetchall())
        if measured is not None:
            print(f"  {'':10} a working day takes {measured:.0f}% of the week (day_use_pct is {cfg['day_use_pct']})")
    print()
    for t in c.execute("select * from tasks where status != 'closed' order by updated desc"):
        print(f"  {t['status']:8} {t['id']:36} {t['account'] or '':10} ${t['cost']:6.2f}  {t['title'][:50]}")
        if t["note"]:
            print(f"  {'':8} {t['note'][:150]}")


def resume(cfg, ref):
    c = db()
    t = find(c, ref)
    if not t["session"] or not t["clone"]:
        sys.exit(f"{t['id']} has no session to open yet.")
    halt(c, t, "held", IN_TERMINAL)
    print(f"{t['id']} is yours now: the runner leaves it alone until `nightshift release {t['num']}`.")
    os.chdir(t["clone"])
    os.execvp("claude", ["claude", "--resume", t["session"]])


def start_cmd(cfg, ref):
    c = db()
    t = find(c, ref)
    if t["status"] == "running":
        sys.exit(f"{t['id']} is already running.")
    if t["status"] not in ("queued", "paused", "held"):
        release(cfg, t["id"])
    try:
        print(f"{t['id']} is running on {start_now(cfg, c, t)}.")
    except RuntimeError as e:
        sys.exit(str(e))


def hold(cfg, ref):
    c = db()
    t = find(c, ref)
    print(f"{t['id']} is paused." if halt(c, t, "held", BY_HAND) else f"{t['id']} just finished.")


def release(cfg, ref):
    c = db()
    t = find(c, ref)
    update(c, t["id"], status="paused" if t["session"] else "queued", fails=0, note="released")
    print(f"{t['id']} goes back to the runner tonight.")


def probe_cmd(cfg, accounts):
    c = db()
    for a in accounts or cfg["accounts"]:
        r = probe(cfg, c, a)
        usage = (f"5h {r['five_pct']:.0f}% resets {when(r['five_reset'])}, week {r['week_pct']:.0f}% "
                 f"resets {when(r['week_reset'])}") if r else "no reading"
        print(f"  {a:10} {usage}")


def pause(on):
    HOME.mkdir(exist_ok=True)
    (HOME / "paused").touch() if on else (HOME / "paused").unlink(missing_ok=True)


def installed():
    return subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/{AGENT}"], capture_output=True).returncode == 0


def install():
    launch_agent(AGENT, "tick", "<key>StartInterval</key><integer>300</integer>")
    launch_agent(AGENT + "-ui", "serve", "<key>KeepAlive</key><true/>")
    if not PLAN.is_symlink():  # a link means you're working on Night Shift itself
        PLAN.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(Path(__file__).parent / "commands/nightshift-plan.md", PLAN)
    print(f"The schedule is on: tick runs every 5 minutes and the page stays up. Log: {HOME / 'tick.log'}")


def uninstall():
    for label in (AGENT, AGENT + "-ui"):
        subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], capture_output=True)
        (Path.home() / f"Library/LaunchAgents/{label}.plist").unlink(missing_ok=True)
    for f in (PLAN, Path.home() / ".local/bin/nightshift"):
        if f.is_file() and not f.is_symlink():
            f.unlink()
    print(f"The schedule is off. {'To finish, move ' + str(APP) + ' to the Trash. ' if APP else ''}"
          f"Your settings, logs and clones are still in {HOME}, and tokens in the Keychain under \"nightshift\".")


def news():
    """What's on GitHub that this version doesn't have: the title of each change, newest first."""
    if not APP:
        raise RuntimeError("This runs from a clone, so update it with `git pull`.")
    try:
        found = sh(["gh", "api", f"repos/{REPO}/compare/{INFO['Commit']}...main", "--jq", "[.commits[].commit.message]"])
    except RuntimeError as e:
        if "404" in str(e):
            raise RuntimeError(f"GitHub doesn't know version {VERSION}, or you can't open {REPO} there.")
        raise
    return [re.sub(r" \(#\d+\)$", "", m.split("\n")[0]) for m in reversed(json.loads(found))]


def upgrade():
    """Start the newest version's installer. In its own session, because it restarts the page's server and the schedule."""
    if not APP:
        news()  # says why not
    script = sh(["gh", "api", f"repos/{REPO}/contents/install.sh", "-H", "Accept: application/vnd.github.raw"])
    with open(HOME / "update.log", "w") as out:
        return subprocess.Popen(["bash", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT)


def update_cmd():
    try:
        new = news()
        if not new:
            return print(f"You have the newest version, {VERSION}.")
        print("New:\n" + "\n".join(f"  {title}" for title in new) + "\nUpdating…", flush=True)
        failed = upgrade().wait()
    except RuntimeError as e:
        sys.exit(str(e))
    print((HOME / "update.log").read_text().strip()[-2000:])
    if failed:
        sys.exit("The update failed.")


def launch_agent(label, command, when):
    plist = Path.home() / f"Library/LaunchAgents/{label}.plist"
    # Through the app's own binary, so macOS asks for folder access in Night Shift's name and remembers it for the app.
    run = [APP / "Contents/MacOS/NightShift"] if APP else [sys.executable, os.path.abspath(__file__)]
    plist.parent.mkdir(exist_ok=True)
    plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key><array>
    {"".join(f"<string>{escape(str(a))}</string>" for a in (*run, command))}
  </array>
  {when}
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>{escape(own_path())}</string><key>NIGHTSHIFT_HOME</key><string>{escape(str(HOME))}</string>
  </dict>
  <key>StandardOutPath</key><string>{HOME / "tick.log"}</string>
  <key>StandardErrorPath</key><string>{HOME / "tick.log"}</string>
</dict></plist>
""")
    target = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{target}/{label}"], capture_output=True)
    sh(["launchctl", "bootstrap", target, str(plist)])


def main(argv):
    cmd, args = (argv[0], argv[1:]) if argv else ("status", [])
    if cmd in ("pause", "unpause"):
        pause(cmd == "pause")
        return print(f"{cmd}d")
    fix_path()
    cfg = load_config()
    if cmd in ("ui", "serve"):
        import ui
        return ui.serve(open_page=cmd == "ui")
    commands = {
        "tick": lambda: tick(cfg),
        "work": lambda: work(cfg, *args),
        "status": lambda: status(cfg),
        "start": lambda: start_cmd(cfg, *args),
        "hold": lambda: hold(cfg, *args),
        "resume": lambda: resume(cfg, *args),
        "release": lambda: release(cfg, *args),
        "probe": lambda: probe_cmd(cfg, args),
        "install": install,
        "uninstall": uninstall,
        "update": update_cmd,
    }
    if cmd not in commands:
        sys.exit(__doc__)
    commands[cmd]()


if __name__ == "__main__":
    main(sys.argv[1:])
