# Night Shift

Works through your GitHub issues overnight with Claude Code, across your Claude accounts, and stops in time to leave you a fresh 5-hour window in the morning.

You write tasks as issues during the day. At night the runner takes them one by one. For each one it makes a git worktree and branch, runs Claude headless, and ends with a draft PR, or a note on why it's blocked. In the morning, `status` shows what happened, and `resume` opens any task's Claude session in your terminal or cmux, whichever account you're logged in with.

## How it decides

- **Hours.** It runs at night and all weekend. On workdays it stops at `stop_at`.
- **5-hour windows.** It uses what's left of an open window. It only opens a new window if that window resets before `work_start`.
- **Weekly limit.** It leaves `day_use_pct` of the weekly limit for each workday before the weekly reset. If the reset comes before the next workday, it uses everything left.
- **Usage.** It reads each account's live 5h and weekly % from Claude Code after every API call. That count includes anything you run in cmux, because it's per account, on the server. A run is stopped and parked as soon as a rule says so, and continues later on whichever account has room.
- **Sessions.** Every account shares `~/.claude`, and the account is chosen per run by token. So `claude --resume <id>` works from any account.

## Setup

1. **Tokens, one per account.** Do this in a normal terminal. Sign in to the account on claude.ai in your browser, then run:
   ```bash
   claude setup-token                                          # prints a 1-year token
   security add-generic-password -U -s nightshift -a work1 -w  # paste it when asked
   ```
   Switch the browser to the other account and repeat with `-a work2`. The account names are the ones in `accounts`.
2. **Config.**
   ```bash
   mkdir -p ~/.nightshift && cp config.example.json ~/.nightshift/config.json
   ```
   Then edit it:
   - `repos` maps each GitHub `owner/repo` to its local clone.
   - `setup` (optional, per repo) is a shell command run once in each new worktree, e.g. `"cp /path/to/hrm/.env . && yarn install"`.
3. **Check.** Run `python3 nightshift.py probe`. It should list both accounts with the right email and their usage.
4. **Tasks.** Create a `nightshift` label in each repo with `gh label create nightshift -R owner/repo`. Then label your issues and assign them to yourself.
   - Write a clear "Done when" in each issue.
   - Add a line `base: some-branch` if the work shouldn't branch from the default branch.
5. **Schedule.** Run `python3 nightshift.py install`, then `launchctl kickstart gui/$(id -u)/com.revocare.nightshift` once.
   - If macOS asks whether python3 may access the Desktop folder, allow it.
   - If `~/.nightshift/tick.log` says "Operation not permitted", give python3 Full Disk Access.
6. **Leave the Mac plugged in** with the lid open. The runner keeps it awake while it works.

## Day to day

```bash
alias nightshift="python3 ~/Desktop/repositories/revocare/nightshift/nightshift.py"
nightshift status          # accounts, tasks, PRs, notes
nightshift resume 123      # continue issue 123's session here; the runner leaves it alone after
nightshift release 123     # give it back to the runner (also for blocked/failed tasks, after you've answered on the issue)
nightshift pause           # working late? no new runs tonight (`unpause` to undo)
```

Close the issue, or remove the label, to drop a task. Logs are in `~/.nightshift/logs/`. Worktrees are in `~/.nightshift/work/`.

## Safety

Runs use `--permission-mode auto` with your own `gh` login, so Claude can push branches and open PRs in any repo you can. Turn on branch protection for `main` in each repo. Nothing merges by itself.

Tests: `python3 test_nightshift.py`.
