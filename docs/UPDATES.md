# Updates from GitHub

CarlEgid updates itself from its own GitHub repository (`CarlEgid_MCB`, public) with one button:
**Settings > Updates**, which only the owner sees. This page explains what the button does and what it never does,
which copies can be updated, and the rules every change pushed to GitHub must follow, because each push is an update
that the installed copies will take.

Code:

- `engine/app/updates.py`: the check. It reads, and never changes a file.
- `engine/app/update_apply.py`: the update. It runs as a separate process, so CarlEgid can stop while it works.
- `engine/api/routes/system/updates.py`: the routes, for the owner only.
- `interface/js/components/updates_settings.js`: the section of the Settings page.
- `scripts/ci/check_release_notes.py` and `.githooks/pre-push`: the check that runs before every push.
- `engine/app/release_signature.py` and `config/allowed_signers`: the release signature (see
  [Signed releases](#signed-releases)).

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
   - once `config/allowed_signers` lists a release key, whether the new version is signed with it
     ([Signed releases](#signed-releases));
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
  "ahead" (the development copy: there is nothing to update) or "diverged" (refused). The one exception is a history
  that GitHub rewrote, when this copy has no commit of its own (see [A rewritten history](#a-rewritten-history)).
- **Overwrite a change.** It refuses while any of these is true:
  - a tracked file is modified;
  - a merge, rebase, cherry-pick or revert is in progress;
  - the update would add a file that already exists here, untracked.
- **Touch your data.** `data/`, `config/settings.local.yaml` and the untracked files are never written by the update.
  The backup is taken anyway, because the new version may migrate data when it starts. Right before a migration, the
  new version also copies each database it migrates (see [Going back by hand](#going-back-by-hand)).
- **Install packages.** The conda environments are shared and are never changed from here. When the update needs
  packages, it waits until you have installed them.
- **Contact the source repositories.** It never uses the `source` remote, and it never pushes.
- **Start a copy that was stopped meanwhile.** In that case the update is not applied.

## Which copies can be updated

- **Installed with git.** The copy must be a git clone of the repository. A copy unpacked from a zip has no git
  history, and the page says to install it again with `git clone`.
- **On the right branch.** The current branch must follow `origin/main`. A fresh clone does. On the development
  copy, `carlegid-main` follows `origin/main` too.
- **Able to reach GitHub.** The computer must be able to fetch from `origin`. The repository is public, so an
  https clone needs no sign-in; a clone over SSH still needs its key. If the fetch fails, the check says so
  and quotes git's own reason.

## A rewritten history

The owner may rewrite GitHub's `main` once, for example with `git filter-repo`, to take a large file out of every
commit or to change the e-mail of the commits. Every commit then gets a new id, and a copy would see "diverged".
The updater recognises such a rewrite (`engine/app/updates_rewrite.py`) and follows it when nothing of the copy can be
lost.

- **How it recognises it.** It takes the commits only this copy has and the commits only GitHub has, and pairs them.
  A GitHub commit is the rewritten copy of a local one when it has the same author date, author name and committer
  date, to the second (not the e-mail: a rewrite may move the commits to another e-mail of the owner), and changes no file that the local commit does not change. A rewrite keeps those dates, while
  an amend, a rebase or a cherry-pick changes the committer date. The subject does not have to match, because the
  rewrite may change it. It only decides between two commits made in the same second. The history counts as
  rewritten when every local commit has its own rewritten copy on GitHub, and the copy of the current commit is
  unique.
- **What the page shows.** "Update now", with a note that GitHub's history was rewritten. The new changes and their
  notes are counted from the rewritten copy of the current commit, and the page lists the files that the update
  removes from this folder, because GitHub no longer has them.
- **What the update does.** It takes the same steps as always: the backup, the wait for the chats, the stop. Then it
  saves the old history under `refs/carlegid/before-rewrite/<old commit>` and runs `git reset --keep <new commit>`,
  which refuses rather than lose a changed tracked file. The start check and the way back are the same as for any
  update: the way back is `git reset --keep <old commit>`.
- **When it refuses.** It refuses when the copy has a commit of its own, or a changed tracked file. Those copies stay
  "diverged" or blocked, as before. It also refuses when the rewrite dropped a commit that the copy has. By default
  `git filter-repo` drops the commits that become empty, so rewrite with `--prune-empty never --prune-degenerate
  never`, and keep the author names and the dates as they are.
- **The old history stays in the copy,** inside its `.git`, under the saved ref and in git's reflog. To free that
  space, delete it on each copy once the new version runs:

      git for-each-ref refs/carlegid                       # the saved histories
      git update-ref -d refs/carlegid/before-rewrite/<old commit>
      git reflog expire --expire=now --all && git gc --prune=now

**The order.** First release the version that knows rewritten histories (its CHANGELOG section says so), and let
every copy update to it. Then rewrite and force-push. The push check refuses that push, so it is the one push made
with `git push --force --no-verify`, with the owner's OK.

**Copies older than that version** see "diverged" and refuse. On each one, stop CarlEgid and follow the rewrite by
hand. The command keeps the old history in the branch `backup-before-rewrite`, and `--keep` refuses rather than lose
a changed tracked file:

    python -m engine.launch stop
    git fetch origin && git branch backup-before-rewrite && git reset --keep origin/main
    python -m engine.launch start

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
5. **Never rewrite the pushed history:** no `push --force` to `main`, except a rewrite the owner approved (see
   [A rewritten history](#a-rewritten-history)). The installed copies only fast-forward otherwise.
6. **Push only code that starts.** Run the tests before pushing. If the new version does not start, the updater undoes
   the update, but the owner still has to wait for a fix.
7. **Bring new settings with their defaults.** A new setting is added to `config/settings.yaml` with its default.
   Local values stay in `settings.local.yaml`, which is never versioned and never touched by an update.
   From 0797 on, a key of `settings.local.yaml` that the running version does not know (set for a newer version,
   or a typo) is ignored with a warning and listed by the doctor's Settings row, instead of stopping the engine;
   an unknown key of `settings.yaml` itself still stops it, named.

### The push check

`.githooks/pre-push` runs `scripts/ci/check_release_notes.py` and refuses a push of `main` to `origin` when one of
these is true:

- the history was rewritten;
- the version was not raised;
- `CHANGELOG.md` has no section for the pushed version;
- the requirements changed and the notes do not say so;
- GitHub's `config/allowed_signers` lists a release key and the pushed head is not signed with one of them;
- a pushed commit is not the owner's alone: its author or committer is not the owner (the name and e-mail of the
  commits GitHub already has), or its message has a `Co-Authored-By`, `Signed-off-by` or `on-behalf-of` line. The
  owner is the only author and the only contributor (a fixed rule, 2026-12-11). This rule holds for every branch
  and tag pushed to `origin`, not only `main`.

The same hook first runs the privacy check below, on every push. The hook must be enabled once per clone: `git config core.hooksPath .githooks`. To skip it for a single push, use
`git push --no-verify`, and only with the owner's OK. To run the same check by hand:

    python scripts/ci/check_release_notes.py            # HEAD against origin/main

### The privacy check

Before anything else, and for every branch, tag and remote, `.githooks/pre-push` runs
`scripts/ci/check_push_privacy.py`: no personal data, chat or artifact is ever published. It reads what the push
really sends, commit by commit, with the commit messages: a file added by one commit and removed by the next is
published all the same. The push is refused when a commit carries:

- a path of private data (`data/`, a database, a log, `*.local.*` settings, a key), or any path git is told to ignore,
  in `.gitignore` or in this clone's own `.git/info/exclude`; a nested repository;
- a secret that is not a reviewed sample of `scripts/ci/secret_baseline.json`, or the owner's e-mail address;
- one of the owner's private words, `config/private_words.local.txt` (one regular expression per line, never
  versioned; without this file every push is refused);
- a real line of a chat, a talk or a memory, or the name of an account, a contact or a local profile;
- a file identical to one of the private data: a generated image, a document, a recording.

The report says where, never what. Take the private thing out of the commits themselves (amend or rebase them): a new
commit that deletes it would still publish it. For a false alarm, reviewed with the owner:

    python scripts/ci/check_push_privacy.py                     # what a push of HEAD would send
    python scripts/ci/check_push_privacy.py --accept <fingerprint>    # kept in this clone only

A clone whose private data also live elsewhere names the folders with `git config --add privacy.data <folder>`.
The check recognises exact lines, names and copies: a private fact told in new words still needs a reader.

## Signed releases

A release can carry the owner's signature: an SSH signature of the newest commit of `main`, made with a key that only
the owner has. The public half of that key is in `config/allowed_signers`, so every copy refuses an update that is
not signed with it. Somebody who could push to GitHub, or change what this computer downloads, still could not make
the copies take their code.

Only a copy whose `config/allowed_signers` holds no key (a fork that removed it, say) checks nothing. The check is
never off in silence: there the installer, **Settings > Updates** and
`carlegid update` each show this line, a note that blocks nothing:

    Release signature: not checked (config/allowed_signers has no release key yet; docs/UPDATES.md, Signed releases)

### What is signed

The newest commit of `main`, the one the copies move to. It is a normal git commit signature in OpenSSH's format
(`git commit -S` with `gpg.format=ssh`; git runs `ssh-keygen -Y sign` with the namespace `git`). Each commit names its
parent by its hash, so a signed head also covers the history before it. Tags are not used: the copies fetch `main`
without tags. Only the release commit needs the signature, so the other commits, including Claude's, stay as they are.
Nobody but the owner ever creates, holds or reads the private key.

### Once: the owner creates the key

On the development computer, in a terminal:

    ssh-keygen -t ed25519 -f ~/.ssh/carlegid_release -C "CarlEgid release signing"

`ssh-keygen` asks for a passphrase: choose it yourself and do not write it in any file of CarlEgid. It writes the
private key `~/.ssh/carlegid_release` and the public key `~/.ssh/carlegid_release.pub`. The private key never leaves
your computers and never goes into the repository. Keep a copy of it, for example on an encrypted USB stick, with the
passphrase kept somewhere else.

Write down its fingerprint, somewhere off this computer:

    ssh-keygen -lf ~/.ssh/carlegid_release.pub

The installer and `carlegid update --check` print the same `SHA256:...` text, so you can compare.

### Once: git in the development copy

In the CarlEgid folder (these settings stay in this copy's `.git/config`, they are not committed):

    git config gpg.format ssh
    git config user.signingkey "$HOME/.ssh/carlegid_release"
    git config gpg.ssh.allowedSignersFile config/allowed_signers

Do not set `commit.gpgsign true`: only the release commit is signed.

### Once: the public key in the repository

    printf 'carlegid-release namespaces="git" %s\n' "$(cat ~/.ssh/carlegid_release.pub)" >> config/allowed_signers
    git add config/allowed_signers
    git commit -S -m "Release signing key"
    git verify-commit HEAD

The last command must print `Good "git" signature for carlegid-release with ED25519 key SHA256:...`. Then publish
this as any other update: raise the version, add its `CHANGELOG.md` section, and push.

Each copy checks against its **own** `config/allowed_signers`, never against the one an update brings. So the update
that adds the key is still taken without a check, because the copies do not have the key yet. From the next update
on, they require the signature. A copy installed later with `git clone` has the key from the start.

### Every release

The commit you push as the head of `main` must be signed. After `python scripts/dev/bump_version.py` and the
`CHANGELOG.md` section:

    git commit -S -m "..."                 # the release commit, signed (the passphrase is asked)
    git verify-commit HEAD
    git push

If the release commit is already made but not pushed yet, sign it with `git commit --amend --no-edit -S`. If you do not
want to change it, add a signed empty commit on top with `git commit --allow-empty -S -m "Release G:001.0620"`. Never
amend a commit that is already on GitHub.

To type the passphrase once per session instead of at each signature, run `ssh-add ~/.ssh/carlegid_release` first.

The push check refuses a push whose head is not signed with a key that GitHub's `config/allowed_signers` already
lists, because the installed copies would refuse it.

### What the copies do

- **Settings > Updates** shows `Signed with the release key SHA256:...` under the notes. An update that is unsigned,
  signed with another key, or whose signature does not verify is blocked, and the page says why. The update helper
  checks the exact commit again before it moves the copy.
- **`carlegid update`** asks the running engine to do the update, with the same steps as the button; when CarlEgid is
  off it updates the folder itself. It never changes the code while a chat is at work (exit code 3), and goes back to
  the commit before when the new version does not stay up. It does the same check. With `--check`, it prints `Release signature: verified (...)` or
  `NOT verified (...)`, or `not checked (...)` while the file lists no key.
- **The installer** (`LINUX/install.sh`, `Install CarlEgid.command`, `Install CarlEgid.cmd`) checks the newest commit of the
  copy before it does anything and shows the key's fingerprint. A copy that does not verify is refused. A copy
  unpacked from a zip cannot be checked: the installer says so and goes on. A new copy has no earlier file to trust,
  so the installer checks it against the `config/allowed_signers` it was downloaded with: the check is a proof only
  when the fingerprint it shows is the one you wrote down. Once your key is published, an installer that shows
  `Release signature: not checked (config/allowed_signers has no release key yet; ...)` means that file was emptied:
  do not install that copy.
- What they need: git 2.34 or newer and `ssh-keygen` from OpenSSH 8.2 or newer. Git for Windows includes both. Only a
  key listed in the file counts (`gpg.minTrustLevel=fully`), whatever the computer's own git settings say.

To check a copy by hand, in its folder:

    git -c gpg.ssh.allowedSignersFile=config/allowed_signers -c gpg.minTrustLevel=fully verify-commit origin/main

### The way out

If a release was pushed without its signature, the fix is to push a signed commit on top:
`git commit --allow-empty -S -m "Sign release"`, then `git push`. The copies then take both commits normally.

If you trust a version that is not signed and you still want it on a copy, update that copy by hand, in its folder:

    carlegid update --allow-unsigned

The installer takes the same option: `LINUX/install.sh --allow-unsigned`, for example on your own development copy,
whose newest commits are not signed.

### Changing or losing the key

- **A new key, the old one still at hand:** add the new key's line to `config/allowed_signers` in a release signed
  with the old key. The copies then trust both keys. Remove the old line later, in a release signed with the new one,
  and only after every copy has taken the release that added the new key: a copy checks the newest commit against
  its own file, so a copy that jumps straight to a head signed with the new key, without having taken that release
  first, refuses it (on such a copy, read its commit list and run `carlegid update --allow-unsigned` once).
- **The key lost or stolen:** create a new key and put its line in place of the old one. That release cannot be
  verified by the copies, so on each copy read its commit list and run `carlegid update --allow-unsigned` once. After
  that, the copies trust only the new key. The push check refuses that push too, because GitHub's file still lists
  only the old key: this is the one push to make with `git push --no-verify`, after checking that the only problem
  it reports is the signature.
- **Switching the check off:** remove every key line from `config/allowed_signers`, in a signed release.

## Going back by hand

The update undoes its code by itself when the new version does not start. For any other reason, **Settings > Updates**
shows **Go back to version ...** after an update: the same steps the other way (a safety backup, the wait until nobody
chats, the check that the version starts), the data left as they are. The button is not there when the new version
migrated a database, or when the copy changed since: then bring back the code by hand and, after a migration, the data
too.

**The code.** Find the earlier commit in `data/run/update_apply.json` under `previous` (or in the output of
`carlegid update`, "The commit before", when it updated the folder itself), then run:

    python -m engine.launch stop
    git reset --keep <previous>

**The data.** Before a new version migrates a database that already holds data, it copies it into
`data/backups/pre_migration/` as `<database>-v<old>-to-v<new>-<UTC time>.sqlite`, for example
`chat_history-v41-to-v42-20261207T101530Z.sqlite`. The numbers are the database's schema versions, not CarlEgid's;
any other database file is named after its path inside `data/`. The engine log names each copy and the file
it was taken from, and the three newest copies of each database are kept. If a copy cannot be written (a full disk,
for example), the new version does not migrate and does not start.

Going back to a version older than a migration means restoring the copy that migration took: the one made when the
new version first started. With CarlEgid stopped, copy it over the database file and remove the database's `-wal` and
`-shm` files, for example:

    cp data/backups/pre_migration/chat_history-v41-to-v42-20261207T101530Z.sqlite data/chat_history.sqlite3
    rm -f data/chat_history.sqlite3-wal data/chat_history.sqlite3-shm

Do the same for each other database that has a copy from that start. Then start the older version:

    python -m engine.launch start

A copy holds the data as the older version left them: what was written after the update is not in it. When there is no
copy from that update, nothing was migrated and the older version opens the data as they are.

**The whole data folder.** The safety backup of `data/` taken when you pressed **Update now** is listed in
**Settings > Backups**, which can restore it. The update may have waited up to 12 hours for the chats to end after that
backup, so it can miss the last chats: prefer the copies above for the databases.
