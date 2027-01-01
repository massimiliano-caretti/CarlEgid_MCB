---
name: git-rescue
description: "Gets out of a git mess without losing work: safe copy first, finds lost commits, moves commits to the right branch, solves conflicts by what both sides wanted, explains each step. Use when the user lost work in git, is stuck in a merge or rebase, committed to the wrong branch or wants to undo something."
when_to_use: "The user lost work in git, is stuck in a merge or rebase, committed to the wrong branch or wants to undo something."
license: "Apache-2.0"
compatibility: "Written for CarlEgid's tools; the steps hold for any agent with files, a shell and a browser."
user-invocable: false
metadata:
  carlegid-trial: "true"
  carlegid-examples: |
    I lost my commits, help
    I'm stuck in a merge conflict
    ho perso le modifiche dopo un reset
    ho fatto il commit sul ramo sbagliato
    Stavo facendo un rebase, si è bloccato con mille conflitti e adesso non so più in che stato è il mio lavoro
    I deleted a branch that had two weeks of changes, can you bring it back without breaking the rest?
    detached HEAD, where did my work go?
    ho cancellato un ramo per sbaglio, si può recuperare?
    I force pushed and my colleague's commits are gone, how do we get them back?
    Ho fatto un merge a metà, mi sono spaventato e ho chiuso tutto: ora git dice cose strane e non trovo più quello che avevo scritto ieri
---

# Out of a git mess

1. Stop: almost nothing is lost while nobody "cleans up". No `reset --hard`, `clean`, `checkout -- file`, `gc`, forced
   push. First a copy of the whole folder, `.git` included, next to it: it is the way back from every step below.
2. Look: `git_status`, `git log --graph --all --oneline -30`, `git reflog -30`, `git stash list`. Tell the user in plain
   words what happened and what is still there, before changing anything.
3. The way out:
   - a commit gone after a reset, a rebase or a deleted branch: its hash is in the reflog, then
     `git branch rescued <hash>`; not there: `git fsck --lost-found`;
   - never committed: staged once, `git fsck --lost-found` has the contents; never staged, git does not have it: the
     editor's history, `undo_changes`, a backup. Say it plainly;
   - wrong branch: a new branch on that commit first, then `cherry-pick` where it belongs;
   - to undo: already shared, `git revert`; only here, `git reset --soft`;
   - stuck in a merge or rebase: `--abort` takes you back; what was solved by hand is saved first;
   - a secret or a huge file committed: change the secret at once; rewriting the history only if all who use it agree.
4. A conflict: what did EACH side want? `git log --merge -p` and the three versions (`git show :1:file`, `:2:`, `:3:`).
   Keep both intentions; never one whole side without reading the other. A lock file is generated again, not joined.
   Then `git diff --check`, no marks left, `run_tests`.
5. One step at a time; before one that moves a branch say what it will do. A push that rewrites: only after a yes, with
   `--force-with-lease`, never on the main branch.

Done when: the work is back and compared with the copy (`git diff`), the tests run, nothing else changed, and the answer
says what happened, how to avoid it, and where the copy is. Only the user deletes the copy.

A tool named here that is not in your list: `find_tools` with its name.
