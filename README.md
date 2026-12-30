# Night Shift

Works through your GitHub issues overnight with Claude Code, across your Claude accounts, and stops in time to leave you a fresh 5-hour window in the morning.

```
Day      add tasks in the app, or turn rough notes into issues with /nightshift-plan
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

## Install

You need a Mac with git, Xcode's Command Line Tools (`xcode-select --install`), [Claude Code](https://code.claude.com/docs), and the GitHub CLI signed in (`gh auth login`). Then run:

```bash
gh api repos/maheshBawa/nightshift/contents/install.sh -H "Accept: application/vnd.github.raw" | bash
```

It builds **Night Shift** into `~/Applications`, adds the `nightshift` command to `~/.local/bin`, and opens the app. From a clone, `./install.sh` installs that version instead.

In the app:

1. **Add your Claude accounts** in Settings. For each one, sign in on claude.ai in your browser, run `claude setup-token`, and paste the token. It's kept in your Keychain.
2. **Pick your repos.** Give it the folder your clones are in.
3. **Turn on the schedule.**
4. **Turn on the permissions** in Settings: the folders your repos are in, notifications, and running in the background. macOS asks you to confirm each one. Then leave the Mac plugged in with the lid open; Night Shift keeps it awake while tasks are waiting or running.

### Update or uninstall

The app checks GitHub when you open it and every 6 hours, and says at the top when `main` has something your version doesn't. **Update** (or `nightshift update`) installs it and reopens the app. Tasks that are running carry on, and your settings, accounts and permissions stay.

The new version is tested and built before anything is replaced, so if that fails you keep the one you have; `~/.nightshift/update.log` says why. It never updates by itself. To go back, check out an older commit in a clone and run `./install.sh`.

To uninstall, run `nightshift uninstall` and move the app to the Trash.

### More settings

Everything else has a default. To change one, add it to `~/.nightshift/config.json`:

| Setting | Default | |
|---|---|---|
| `workdays` | `["Mon", …, "Fri"]` | On other days it runs all day |
| `stop_at`, `work_start` | `"08:30"`, `"09:00"` | When runs stop, and when you need a fresh 5-hour window |
| `check_at`, `night_start` | `"18:30"`, `"19:00"` | When it asks about unclear issues, and when runs start |
| `day_use_pct` | `15` | Weekly % to leave for each working day |
| `max_pct` | `95` | Never go above this in either window |
| `model`, `effort` | `"opus"`, `"high"` | Defaults for every task |
| `max_minutes_per_run`, `max_fails` | `180`, `3` | When a run is paused (time asleep doesn't count), and when a task is given up |

A repo can also have a `setup` command that runs once in each new clone, next to its `path`: `"setup": "cp /path/to/hrm/.env . && yarn install"`.

## Tasks

There are three ways to add one. Each ends up as a GitHub issue in a configured repo, with the `nightshift` label and assigned to you.

- **The app,** or http://localhost:4774 in a browser while the app is open or the schedule is on. Add a task, queue an issue that already exists, answer questions, and see progress and usage. It only works on this Mac.
- **`/nightshift-plan <rough notes>` in Claude Code:** best for rough or bigger ideas. It finds the code, asks what's unclear, shows you drafts, and creates the issues once you agree.
- **GitHub itself,** also from your phone: add the label to an issue and assign it to yourself.

Say what should change and how to tell when it's done. These optional lines in the issue change how it runs:

```
base: feature/x     start from and open the PR into this branch, not the default one
model: sonnet       for simple work; uses much less of the weekly limit. Takes any name `claude --model` does
effort: medium
```

To drop a task, close the issue or remove the label.

### Watch, pause and resume

Each task in the app has these buttons:

- **Terminal** shows what Claude is doing, live: what it says, the commands it runs and what they print. You can read earlier runs there too.
- **Pause** stops a task where it is, or keeps a waiting one out of the night. It stays paused until you resume it.
- **Resume now** (or **Start now**) runs it straight away, also in working hours. It then uses your current 5-hour window, and only stops when it's done, at `max_pct`, or after `max_minutes_per_run`. **Back to the queue** leaves it for the night instead.
- **Take over in Terminal**, inside the terminal view, stops the run and opens its session so you can type to Claude yourself. In cmux, run `nightshift resume <issue>` instead.

## Commands

```bash
nightshift ui              # open the page in your browser
nightshift status          # accounts, tasks, PRs, notes
nightshift start 123       # run it now, also in working hours
nightshift hold 123        # pause it until you start or release it
nightshift resume 123      # continue issue 123's session here; the runner leaves it alone after
nightshift release 123     # give it back to the runner, e.g. to act on comments you left on its PR
nightshift update          # get the newest version
nightshift pause           # working late? no new runs tonight (`unpause` to undo)
```

Logs are in `~/.nightshift/logs/`.

## Safety

Runs use `--permission-mode auto` with your own `gh` login, so Claude can push branches and open PRs in any repo you can. Turn on branch protection for `main` in each repo. Nothing merges by itself. Only comments from people with access to the repo restart a task. The page only listens on this Mac, and other websites can't use it.

## Working on it

- `nightshift.py` is the runner, `ui.py` and `ui.html` the page, and `mac/` the app around them. Python's standard library only.
- `python3 test_nightshift.py` runs the tests, and `python3 nightshift.py ui` runs the page from the clone.
- `./install.sh` puts your version in the app.
- Whatever is merged into `main` is what everyone's app offers next. The first line of each commit there is the "what's new" text, so write it for the people using it.
