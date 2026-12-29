"""The Night Shift page: add tasks, answer questions and see how the night is going. Only reachable from this Mac."""
import datetime as dt
import json
import re
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import nightshift as n

PORT = 4774
HOSTS = (f"127.0.0.1:{PORT}", f"localhost:{PORT}")
OPTIONS = ("base", "model", "effort")


class Problem(Exception):
    """Something the person using the page can fix."""


def state(cfg):
    c, now = n.db(), dt.datetime.now()
    change = n.next_change(cfg, now)
    accounts = []
    for a in cfg["accounts"]:
        r = n.reading(c, a)
        accounts.append({"name": a, "reading": r, "cap": r and n.week_cap(cfg, r, now), "why": n.blocker(cfg, r, now)})
    tasks = c.execute("select id, num, repo, title, url, status, note, account, model, effort, base, updated "
                      "from tasks where status != 'closed' order by created").fetchall()
    return {"now": now.timestamp(), "night": n.night(cfg, now), "change": change and change.timestamp(),
            "paused": (n.HOME / "paused").exists(), "installed": n.installed(), "check_at": cfg["check_at"],
            "repos": list(cfg["repos"]), "model": cfg["model"], "effort": cfg["effort"], "max_pct": cfg["max_pct"],
            "accounts": accounts, "tasks": [dict(t) for t in tasks]}


def text(body, key, what=None):
    value = str(body.get(key) or "").strip()
    if what and not value:
        raise Problem(f"Add {what} first.")
    return value


def task(body):
    row = n.db().execute("select * from tasks where id=?", (text(body, "id"),)).fetchone()
    if not row:
        raise Problem("That task isn't in the list any more. Reload the page.")
    if row["status"] == "running":
        raise Problem("It's running right now. Wait for it to finish, or stop it with `nightshift.py resume`.")
    return row


def with_label(cfg, repo, cmd):
    """Run a gh command that uses the label, creating the label in that repo the first time."""
    try:
        return n.sh(cmd)
    except RuntimeError as e:
        if "not found" not in str(e) or cfg["label"] not in str(e):
            raise
        n.sh(["gh", "label", "create", cfg["label"], "-R", repo, "--description", "Built overnight by Night Shift"])
        return n.sh(cmd)


def refresh(cfg, repo):
    """Show a change straight away. It's already on GitHub, so if this fails the next refresh picks it up."""
    try:
        n.sync(cfg, n.db(), [repo])
    except RuntimeError as e:
        n.log(f"refresh after a change failed: {e}")


def add(cfg, body):
    repo = text(body, "repo")
    if repo not in cfg["repos"]:
        raise Problem("Pick a repo first.")
    title, goal, done = text(body, "title", "a title"), text(body, "goal", "what should change"), text(body, "done")
    issue = f"## Goal\n{goal}\n"
    if done:
        issue += "\n## Done when\n" + "\n".join(
            line if re.match(r"\s*[-*] ", line) else f"- {line.strip()}" for line in done.splitlines() if line.strip()) + "\n"
    options = [(k, text(body, k)) for k in OPTIONS if text(body, k)]
    for k, v in options:
        if n.setting(f"{k}: {v}", k) != v:
            raise Problem(f"“{v}” isn't a valid {'branch' if k == 'base' else k} name.")
    issue += "".join(f"\n{k}: {v}" for k, v in options)
    url = with_label(cfg, repo, ["gh", "issue", "create", "-R", repo, "--title", title, "--body", issue,
                                 "--label", cfg["label"], "--assignee", "@me"]).strip().splitlines()[-1]
    refresh(cfg, repo)
    return {"message": f"Added as issue #{url.rsplit('/', 1)[-1]}.", "url": url}


def queue(cfg, body):
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)/issues/(\d+)", text(body, "issue", "the issue's link"))
    if not m:
        raise Problem("Paste the issue's full link, like https://github.com/owner/repo/issues/12.")
    repo = next((r for r in cfg["repos"] if r.lower() == m.group(1).lower()), None)
    if not repo:
        raise Problem(f"{m.group(1)} isn't set up. Add it to repos in ~/.nightshift/config.json.")
    with_label(cfg, repo, ["gh", "issue", "edit", m.group(2), "-R", repo, "--add-label", cfg["label"], "--add-assignee", "@me"])
    refresh(cfg, repo)
    return {"message": f"Queued issue #{m.group(2)}."}


def reply(cfg, body):
    t, answer = task(body), text(body, "text", "your answer")
    n.sh(["gh", "issue", "comment", t["url"], "--body", answer])
    n.release(cfg, t["id"])
    return {"message": "Answer posted on the issue. It's back in the queue."}


def again(cfg, body):
    n.release(cfg, task(body)["id"])
    return {"message": "Back in the queue."}


def remove(cfg, body):
    t = task(body)
    n.sh(["gh", "issue", "edit", str(t["num"]), "-R", t["repo"], "--remove-label", cfg["label"]])
    refresh(cfg, t["repo"])
    return {"message": "Removed. The issue is still open on GitHub."}


def sync(cfg, body):
    c = n.db()
    n.sync(cfg, c)
    n.requeue(c)
    return {}


def pause(cfg, body):
    n.pause(bool(body.get("on")))
    return {}


def install(cfg, body):
    n.install()
    return {"message": "Schedule on. If macOS asks to let python3 use your Desktop folder, click Allow."}


ACTIONS = {f.__name__: f for f in (add, queue, reply, again, remove, sync, pause, install)}


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for k, v in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": len(data), "Cache-Control": "no-store",
                     "X-Content-Type-Options": "nosniff",
                     "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                                "connect-src 'self'; img-src data:; frame-ancestors 'none'; "
                                                "form-action 'none'; base-uri 'none'"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # The Host check stops a website that points its own domain name at 127.0.0.1.
        if self.headers.get("Host") not in HOSTS:
            return self.respond(403, {"error": "Not allowed."})
        if self.path == "/":
            return self.respond(200, (Path(__file__).parent / "ui.html").read_bytes(), "text/html")
        if self.path == "/api/state":
            return self.attempt(lambda: state(n.load_config()))
        self.respond(404, {"error": "Not found."})

    def do_POST(self):
        # Browsers don't let another website send this header here, so only this page can change anything.
        if self.headers.get("Host") not in HOSTS or self.headers.get("X-Night-Shift") != "1":
            return self.respond(403, {"error": "Not allowed."})
        action = ACTIONS.get(self.path[len("/api/"):] if self.path.startswith("/api/") else "")
        size = int(self.headers.get("Content-Length") or 0)
        if not action or size > 100_000:
            return self.respond(404, {"error": "Not found."})

        def run():
            cfg, body = n.load_config(), json.loads(self.rfile.read(size) or b"{}")
            return {**action(cfg, body), "state": state(cfg)}
        self.attempt(run)

    def attempt(self, make):
        try:
            status, body = 200, make()
        except (Problem, RuntimeError) as e:
            status, body = 400, {"error": str(e)}
        except Exception as e:  # a bug: say so on the page, with the details in the log
            traceback.print_exc()
            status, body = 500, {"error": f"Something broke in Night Shift: {e!r}"}
        self.respond(status, body)

    def log_message(self, *args):
        pass


def serve(open_page):
    url = f"http://localhost:{PORT}"
    while True:
        try:
            server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
            break
        except OSError:  # already up
            if open_page:
                return webbrowser.open(url)
            time.sleep(5)  # launchd's copy waits, and takes over when the one started by hand stops
    print(f"Night Shift is at {url} (Ctrl+C to stop)", flush=True)
    if open_page:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
