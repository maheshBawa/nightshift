# Night Shift

Works through your GitHub issues overnight with Claude Code, across your Claude accounts, and stops in time to leave you a fresh 5-hour window in the morning.

```
Day      add tasks on the page, or turn rough notes into issues with /nightshift-plan
18:30    unclear issues get a question as a comment; you answer there
Night    build -> self-review -> draft PR -> fix CI
08:30    one notification: how many done, blocked or failed
Morning  review the PRs; reply on blocked issues and they run again tonight
```

## How it decides

- **Hours.** It runs at night and all weekend. On workdays it stops at `stop_at`.
- **5-hour windows.** It uses what's left of an open window. It only opens a new window if that window resets before `work_start`.
- **Weekly limit.** It leaves `day_use_pct` of the weekly limit for each workday before the weekly reset. If the reset comes before the next workday, it uses everything left. After a few days, `status` shows what your working days really take, so you can set `day_use_pct` from that.
- **Usage.** It reads each account's live 5h and weekly % from Claude Code after every API call. That count includes anything you run in cmux, because it's per account, on the server. A run is stopped and parked as soon as a rule says so, and continues later on whichever account has room.
- **Sessions.** Every account shares `~/.claude`, and the account is chosen per run by token. So `claude --resume <id>` works from any account.
- **Clones.** Each task gets its own clone in `~/.nightshift/work/`, not a worktree: hrm and platform can't be built in a worktree. It's deleted when the issue closes, unless it has work that isn't on GitHub.

## Setup

1. **Tokens, one per account.** Do this in a normal terminal. Sign in to the account on claude.ai in your browser, then run:
   ```bash
   claude setup-token                                          # prints a 1-year token
   security add-generic-password -U -s nightshift -a work1 -w  # paste it when asked
   ```
   Switch the browser to the other account and repeat with `-a work2`. The names must match `accounts` in the config. One account is fine too: list only that one.
2. **Config and the plan command.** From this folder:
   ```bash
   mkdir -p ~/.nightshift && cp config.example.json ~/.nightshift/config.json
   ln -s "$PWD/commands/nightshift-plan.md" ~/.claude/commands/
   ```
   In the config:
   - `repos` maps each GitHub `owner/repo` to its local clone.
   - `setup` (optional, per repo) is a shell command run once in each new clone, e.g. `"setup": "cp /path/to/hrm/.env . && yarn install"`.
   - `model` and `effort` are the defaults for every task.
3. **Check.** Run `python3 nightshift.py probe`. It should show usage for every account. A token doesn't say whose it is, so to be sure, compare with what `/usage` shows when you're logged in to that account.
4. **Schedule.** Run `python3 nightshift.py ui` and click "Turn on the schedule" (or run `python3 nightshift.py install`). From then on the page is always at http://localhost:4774.
   - If macOS asks whether python3 may access the Desktop folder, allow it.
   - If `~/.nightshift/tick.log` says "Operation not permitted", give python3 Full Disk Access.
5. **Leave the Mac plugged in** with the lid open. The runner keeps it awake while it works.

## Tasks

There are three ways to add one. Each ends up as a GitHub issue in a configured repo, with the `nightshift` label and assigned to you.

- **The page:** `python3 nightshift.py ui`, or http://localhost:4774 once the schedule is on. Add a task, queue an issue that already exists, answer questions, see progress and usage, or pause. It only works on this Mac.
- **`/nightshift-plan <rough notes>` in Claude Code:** best for rough or bigger ideas. It finds the code, asks what's unclear, shows you drafts, and creates the issues once you agree.
- **GitHub itself,** also from your phone: add the label to an issue and assign it to yourself.

Say what should change and how to tell when it's done. These optional lines in the issue change how it runs:

```
base: feature/x     start from and open the PR into this branch, not the default one
model: sonnet       for simple work; uses much less of the weekly limit
effort: medium
```

To drop a task, close the issue or remove the label.

## Commands

```bash
alias nightshift="python3 ~/Desktop/repositories/revocare/nightshift/nightshift.py"
nightshift ui              # open the page
nightshift status          # accounts, tasks, PRs, notes
nightshift resume 123      # continue issue 123's session here; the runner leaves it alone after
nightshift release 123     # give it back to the runner, e.g. to act on comments you left on its PR
nightshift pause           # working late? no new runs tonight (`unpause` to undo)
```

Logs are in `~/.nightshift/logs/`.

## Safety

Runs use `--permission-mode auto` with your own `gh` login, so Claude can push branches and open PRs in any repo you can. Turn on branch protection for `main` in each repo. Nothing merges by itself. Only comments from people with access to the repo restart a task. The page only listens on this Mac, and other websites can't use it.

To turn the schedule off: `launchctl bootout gui/$(id -u)/com.revocare.nightshift` and the same with `com.revocare.nightshift-ui`, then delete both files from `~/Library/LaunchAgents/`.

Tests: `python3 test_nightshift.py`.
