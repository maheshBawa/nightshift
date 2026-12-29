---
description: Turn rough notes into GitHub issues that Night Shift can build overnight. Shows drafts first; creates them when you say so.
argument-hint: <rough notes, or nothing to use this conversation>
---

Turn these notes into issues for Night Shift, which builds each one overnight, unattended, in its own clone, and opens a draft PR: $ARGUMENTS

If there are no notes above, use what we've been discussing.

## Steps

1. **Repos.** Read `repos` and `label` in `~/.nightshift/config.json`: each GitHub `owner/repo` and its local clone. Only these repos can be used.
2. **Look before you write.** Find the code each note is about, so the issue names real files and you catch anything that's already done. My clone may be on another branch, so run `git fetch -q origin` and read the latest default branch with `git grep <text> origin/HEAD` and `git show origin/HEAD:<path>`. Don't change any code or switch branches. Check open issues and PRs too: reuse an issue that already covers a note instead of writing a second one.
3. **Split.** One issue is one PR a person can review in about 15 minutes. If a task needs another one merged first, say so and leave it out of tonight's set: every task starts from its base branch, not from another task's work.
4. **Ask me** about anything that would change what gets built. Nobody can answer at night. Ask everything at once, and only what the code can't tell you.
5. **Show the drafts** in the format below, with the repo for each, and wait for my OK.
6. **Create them** once I agree: `gh issue create -R <repo> --title … --body-file … --label <label> --assignee @me`. If the label is missing in that repo, create it first with `gh label create <label> -R <repo>`. Reply with the links.

## Format

```
## Goal
What should be different, and for whom. One to three sentences.

## Done when
- Checks someone could run or see, including the tests that should exist.

## Pointers
- path/to/file: why it matters

## Out of scope
- What to leave alone.
```

Settings go on their own lines at the end, only when needed:
- `base: <branch>` if the work shouldn't start from the default branch.
- `model: sonnet` for simple, mechanical work. It uses much less of the weekly limit.
- `effort: <low|medium|high|xhigh>` to override the default.

Leave out work that needs a person: design decisions, production access, secrets, or checking on a real device.
