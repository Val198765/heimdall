# Project Instructions — Git Guardrails

Standing rules that MUST be followed in this workspace, under any circumstances.

These rules are ENFORCED AUTOMATICALLY by the tool gate via `./reasonix.toml` → `[permissions]`
(`reasonix.toml` is dev-local and gitignored — recreate it in a fresh clone; this file is the
versioned, human-readable copy of the rules).
(`ask` = forced approval prompt, `deny` = hard-blocked in every mode). Do not attempt to
circumvent the gate, and never try to find an unlisted command that achieves a denied effect.

## 1. Git / GitHub actions require explicit user approval

Before running ANY of the following (directly or indirectly, including inside scripts, background jobs, or delegated sub-agents), you MUST first get explicit approval from the user:

- `git commit`, `git push`, `git pull`, `git fetch`, `git clone`, `git init`
- `git rebase`, `git merge`, `git cherry-pick`, `git revert`
- `git checkout`, `git switch`, `git branch` (create/rename/switch)
- `git add`, `git stash`, `git tag`, `git submodule`
- `git reset` (even `--soft`), `git restore`
- Any `gh` CLI function (e.g. `gh pr`, `gh issue`, `gh repo`, `gh release`, `gh auth`)
- Any other command that reads or writes to a remote repository

Approval means: ask the user explicitly (e.g. via the `ask` tool or a direct question) BEFORE executing — never assume approval from the task itself, and never batch approval requests across commands. "Under any circumstances" includes small commits, doc-only changes, and dry runs of the above.

## 2. Destructive git operations are BLOCKED — the user runs them

The following are automatically blocked: DO NOT run them yourself, for any reason. Refuse politely, explain why, and give the user the exact command to run themselves:

- `git delete` / `git drop` / `git branch -D` / `git tag -d` / `git stash drop`
- `git reset --hard` / `git clean -f` / `git checkout -- .` (discarding work)
- `git push --force` / `--force-with-lease` (forced rewrites)
- `git remote remove` / `git rm` (file deletion via git)
- Anything that deletes, drops, discards, or permanently destroys data, history, branches, tags, or files

If a request or task would require such an operation, stop and hand the exact command to the user to run manually — do not find a "safer" workaround that still achieves the destructive effect without asking.

## 3. Scope

These rules apply to this project only (`C:\Nordgate_Portfolio_Terminal`). They are the user's explicit standing instruction; do not override them without a new explicit instruction from the user.
