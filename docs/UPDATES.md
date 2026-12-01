# Updates from GitHub

CarlEgid updates itself from its own GitHub repository (`CarlEgid_MCB`, private) with one button:
**Settings > Updates**, which only the owner sees. This page explains what the button does and what it never does,
which copies can be updated, and the rules every change pushed to GitHub must follow, because each push is an update
that the installed copies will take.

Code:

- `engine/app/updates.py`: the check. It reads, and never changes a file.
- `engine/app/update_apply.py`: the update. It runs as a separate process, so CarlEgid can stop while it works.
- `engine/api/routes/system/updates.py`: the routes, for the owner only.
- `interface/js/components/updates_settings.js`: the section of the Settings page.
- `scripts/ci/check_release_notes.py` and `.githooks/pre-push`: the check that runs before every push.

## What the button does

1. **Check for updates.** CarlEgid runs `git fetch origin main`. It always uses the remote `origin`, and only when
   that remote points to a repository named `CarlEgid_MCB`. Git never asks for a password here, so a missing
   sign-in is reported as an error instead of hanging. GitHub is contacted only when you press the button (or once
   a day when you turn on the notice, below): never at start-up. The answer shows:
   - this version and the version on GitHub;
   - the CHANGELOG notes of every newer version, with the `Action:` lines (the steps you must do by hand) shown
     apart;
   - the list of new commits;
   - the requirement files that changed. If the engine's new requirements are not satisfied by this environment, the
     answer names the missing packages;
   - the reasons the update cannot start yet, if any.
2. **Update now** appears only when nothing blocks the update. After you confirm:
   - **The check runs again.** If GitHub changed since your check, the update is refused: you read the notes again.
   - **A backup.** The usual daily archive of `data/` is taken. If the backup fails, the update does not start.
   - **It waits until nobody chats.** This uses the same guard as every stop of CarlEgid. A waiting update can be
     cancelled. After 12 hours it gives up.
   - **CarlEgid stops,** and this copy moves to *exactly* the commit you saw (`git merge --ff-only <sha>`).
   - **The new code starts** through its own launcher. The helper checks the engine version (`/api/version`) and waits
     for the interface to answer before declaring the update complete.
   - **If it does not start,** or answers with another version, the update is undone. The copy goes back with
     `git reset --keep <previous>`, which never overwrites a local change, and the old code starts again. The reason
     and the engine's last log lines stay on the page.
3. **When it is done,** the page confirms the restart and reloads automatically once the new interface is ready.

The state of the last check is kept in `data/run/update_check.json`, the state of the update in
`data/run/update_apply.json`, and the helper's log in `data/logs/update_apply.log`.

### The update notice (optional)

**Tell me when a new version is out** (Settings > Updates, `updates.notify` in the settings, written into
`config/settings.local.yaml`) is off by default, because it contacts GitHub. When it is on:

- the engine makes the same check as the button **at most once a day**, in the background (a system job looks every
  15 minutes, the first look 15 minutes after start-up; the git command runs in a worker thread, never on the event
  loop). A check you made with the button counts as that day's check. A failed check also waits a day. Nothing is
  checked while the WEB button blocks the Internet;
- the interface shows a small notice, "A new version of CarlEgid is available: open Settings > Updates", which you
  can close. It reads only the saved check (the `update_notice` field of `GET /api/config`, owner only). The page
  never asks GitHub, and it loads nothing for the notice when the setting is off or there is nothing new. Closing the
  notice hides it for that version in this browser. A newer version shows it again.

The notice never updates anything: the update is still the **Update now** button.

### What it never does

- **Merge, rebase or force anything.** It only fast-forwards. A copy with commits that are not on GitHub is either
  "ahead" (the development copy: there is nothing to update) or "diverged" (refused).
- **Overwrite a change.** It refuses while any of these is true:
  - a tracked file is modified;
  - a merge, rebase, cherry-pick or revert is in progress;
  - the update would add a file that already exists here, untracked.
- **Touch your data.** `data/`, `config/settings.local.yaml` and the untracked files are never written by the update.
  The backup is taken anyway, because the new version may migrate data when it starts.
- **Install packages.** The conda environments are shared and are never changed from here. When the update needs
  packages, it waits until you have installed them.
- **Contact the source repositories.** It never uses the `source` remote, and it never pushes.
- **Start a copy that was stopped meanwhile.** In that case the update is not applied.

## Which copies can be updated

- **Installed with git.** The copy must be a git clone of the repository. A copy unpacked from a zip has no git
  history, and the page says to install it again with `git clone`.
- **On the right branch.** The current branch must follow `origin/main`. A fresh clone does. On the development
  copy, `carlegid-main` follows `origin/main` too.
- **Signed in to GitHub.** The repository is private, so the computer must be signed in to GitHub, with
  `gh auth login` or a git credential. If it is not, the check says so.

## Every push is an update

Whoever changes CarlEgid, whether the owner or Claude, follows these rules on every push to GitHub's `main`. Each push
is what the other copies receive on their next click.

1. **Raise the version:** run `python scripts/dev/bump_version.py`. It updates `config/VERSION` and the copies baked
   into the interface and the VS Code extension. The updater checks that the new code answers with the version it
   expects.
2. **Write the notes.** Add a section `## <version> - <date>` at the top of `CHANGELOG.md`, with one line per change
   in plain words. These lines are what the owner reads before pressing **Update now**.
3. **Name every manual step.** Write a line `- Action: ...` for anything that does not happen by itself: a package
   to install, a model to download, a setting to write.
   - **Changed requirements.** If `requirements/` changed, the notes must say so. When the engine gains a requirement
     that is not installed, the updater blocks the update and names the package.
4. **Make data migrations automatic.** A migration must run at start-up, be idempotent, and keep the old data
   readable. An update can be undone, and the older code must still start on the migrated data folder. A change that
   cannot meet this needs its own `Action:` line, and the owner's OK before it is pushed.
5. **Never rewrite the pushed history:** no `push --force` to `main`. The installed copies only fast-forward, so a
   rewritten history leaves them stuck in the "diverged" state.
6. **Push only code that starts.** Run the tests before pushing. If the new version does not start, the updater undoes
   the update, but the owner still has to wait for a fix.
7. **Bring new settings with their defaults.** A new setting is added to `config/settings.yaml` with its default.
   Local values stay in `settings.local.yaml`, which is never versioned and never touched by an update.

### The push check

`.githooks/pre-push` runs `scripts/ci/check_release_notes.py` and refuses a push of `main` to `origin` when one of
these is true:

- the history was rewritten;
- the version was not raised;
- `CHANGELOG.md` has no section for the pushed version;
- the requirements changed and the notes do not say so.

The hook must be enabled once per clone: `git config core.hooksPath .githooks`. To skip it for a single push, use
`git push --no-verify`, and only with the owner's OK. To run the same check by hand:

    python scripts/ci/check_release_notes.py            # HEAD against origin/main

## Going back by hand

The update undoes itself when the new version does not start. To return to the earlier version for any other
reason, find it in `data/run/update_apply.json` under `previous`, then run:

    python -m engine.launch stop
    git reset --keep <previous>
    python -m engine.launch start

A backup of the data folder from just before the update is listed in **Settings > Backups**.
