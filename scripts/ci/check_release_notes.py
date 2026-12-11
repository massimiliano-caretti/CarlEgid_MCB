"""
Every push to GitHub's main is an update the installed copies take with Settings > Updates (docs/UPDATES.md). This
check holds a push to the rules that make it a good update:

  1. no rewritten history: what GitHub has is an ancestor of what is pushed (the copies only fast-forward);
  2. config/VERSION raised (scripts/dev/bump_version.py);
  3. CHANGELOG.md has a section "## <the pushed version>" with at least one line: what the owner reads before
     updating;
  4. a change of requirements/ is said in the notes of the pushed versions (the word "requirements" or an "Action:"
     line): the updater never installs a package, the owner must know;
  5. signed releases (SEC-4): once GitHub's config/allowed_signers lists a release key, the pushed head is signed by
     one of those keys (the installed copies check it against THEIR file, the one GitHub has now, and refuse an
     update that does not verify).
  6. one author (the owner, 2026-12-11, a fixed rule): every pushed commit has the owner as author and as committer,
     the same name and e-mail as the commits GitHub already has (its root commit for a first push), and no
     Co-Authored-By, Signed-off-by or on-behalf-of line: the owner is the only author and the only contributor.

  python scripts/ci/check_release_notes.py [--base origin/main] [--head HEAD]
  python scripts/ci/check_release_notes.py --pre-push <remote name> <remote url>   (.githooks/pre-push, refs on stdin)

Exit 0 when the push is a good update, 1 with the reasons otherwise. Bypass for one push: git push --no-verify (only
with the owner's OK).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.app import release_signature  # noqa: E402
from engine.core import version  # noqa: E402

BRANCH_REF = "refs/heads/main"
ZERO = "0" * 40


def git(*args: str) -> tuple[int, str]:
    done = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout


def _show(commit: str, path: str) -> str:
    code, text = git("show", f"{commit}:{path}")
    return text if code == 0 else ""


def sections(changelog: str) -> dict[str, list[str]]:
    """{version: its lines} of CHANGELOG.md."""
    found: dict[str, list[str]] = {}
    current = None
    for line in changelog.splitlines():
        heading = re.match(r"^## +(G:\d{3}\.\d{4})\b", line.strip())
        if heading:
            current = found.setdefault(heading.group(1), [])
        elif current is not None and line.strip():
            current.append(line.strip())
    return found


def problems(base: str, head: str) -> list[str]:
    """Why pushing head over base is not a good update ([] = it is)."""
    found = []
    if base and git("merge-base", "--is-ancestor", base, head)[0] != 0:
        found.append(f"history rewritten: {base[:12]} (GitHub) is not an ancestor of {head[:12]}; the installed "
                     "copies only fast-forward, never force-push main")
        return found
    new = _show(head, "config/VERSION").strip()
    old = _show(base, "config/VERSION").strip() if base else ""
    try:
        version.parse(new)
    except ValueError:
        return [f"config/VERSION at {head[:12]} is not a CarlEgid version: {new!r}"]
    if old and base != head:
        try:
            raised = version.newer(new, old)
        except ValueError:
            raised = True
        if not raised:
            found.append(f"config/VERSION is still {new}: raise it (python scripts/dev/bump_version.py)")
    notes = sections(_show(head, "CHANGELOG.md"))
    if not notes.get(new):
        found.append(f"CHANGELOG.md has no section '## {new} - <date>' with its lines: write what this update brings")
    if base:
        changed = git("diff", "--name-only", base, head, "--", "requirements/")[1].split()
        pushed = [line for name, lines in notes.items() if not old or _newer(name, old) for line in lines]
        if changed and not any("requirement" in line.lower() or line.lower().lstrip("-* ").startswith("action:")
                               for line in pushed):
            found.append(f"requirements changed ({', '.join(changed)}) but the notes do not say it: add a line "
                         "'- Action: install ...' (the updater never installs packages)")
    found += signature_problems(base, head)
    found += author_problems(base, head)
    return found


TRAILER = re.compile(r"^\s*(co-authored-by|signed-off-by|on-behalf-of)\s*:", re.IGNORECASE | re.MULTILINE)


def author_problems(base: str, head: str) -> list[str]:
    """Rule 6: the owner alone, as author and committer of every pushed commit, with no co-author line."""
    roots = git("rev-list", "--max-parents=0", head)[1].split()
    reference = base or (roots[-1] if roots else head)
    owner = git("log", "-1", "--format=%an <%ae>", reference)[1].strip()
    listed = git("log", "--format=%H%x1f%an <%ae>%x1f%cn <%ce>%x1f%B%x1e", f"{base}..{head}" if base else head)[1]
    found = []
    for record in filter(str.strip, listed.split("\x1e")):
        sha, author, committer, message = (record.strip("\n").split("\x1f", 3) + ["", "", ""])[:4]
        who = {author, committer} - {owner}
        if who:
            found.append(f"commit {sha[:12]} is not the owner's alone ({', '.join(sorted(who))}; the owner is "
                         f"{owner}): rewrite it with the owner as author and committer before pushing")
        if TRAILER.search(message):
            found.append(f"commit {sha[:12]} has a Co-Authored-By / Signed-off-by line: the owner is the only "
                         "author, remove it (git commit --amend)")
    return found


def signature_problems(base: str, head: str) -> list[str]:
    """Rule 5: the head signed with a release key of the allowed_signers the installed copies have (base's)."""
    signers = _show(base or head, release_signature.ALLOWED_SIGNERS)
    if not release_signature.key_lines(signers):
        return []
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "allowed_signers"
        path.write_text(signers, encoding="utf-8")
        verdict = release_signature.verify(ROOT, head, signers=path)
    if verdict["verified"]:
        return []
    detail = verdict.get("detail") or verdict.get("fingerprint") or ""
    return [f"the pushed head {head[:12]} is not signed with a release key of config/allowed_signers "
            f"({verdict['reason']}{f': {detail}' if detail else ''}): the installed copies would refuse it. Sign the "
            "release commit: git commit --amend --no-edit -S (docs/UPDATES.md, 'Signed releases')"]


def _newer(a: str, b: str) -> bool:
    try:
        return version.newer(a, b)
    except ValueError:
        return False


def pre_push(remote: str, lines: list[str]) -> list[str]:
    """The hook: a push of main to origin is an update (rules 1-6); any other branch or tag pushed to origin keeps
    rule 6 (the owner alone); other remotes pass."""
    if remote == "source":
        return ["the remote 'source' is never pushed to"]
    found = []
    for line in lines:
        parts = line.split()
        if len(parts) != 4:
            continue
        _, local_sha, remote_ref, remote_sha = parts
        if remote != "origin" or local_sha == ZERO:
            continue
        base = "" if remote_sha == ZERO else remote_sha
        if remote_ref == BRANCH_REF:
            found += problems(base, local_sha)
        else:
            if base and git("cat-file", "-e", f"{base}^{{commit}}")[0] != 0:
                base = ""                                   # a remote commit this clone does not have
            found += author_problems(base, f"{local_sha}^{{commit}}")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check that a push to GitHub's main is a good CarlEgid update.")
    parser.add_argument("--base", default="refs/remotes/origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--pre-push", nargs=2, metavar=("REMOTE", "URL"))
    arguments = parser.parse_args(argv)
    if arguments.pre_push:
        found = pre_push(arguments.pre_push[0], sys.stdin.read().splitlines())
    else:
        base = git("rev-parse", arguments.base)[1].strip()
        head = git("rev-parse", arguments.head)[1].strip()
        found = problems(base, head) if head else [f"{arguments.head} is not a commit"]
    for reason in found:
        print(f"update check: {reason}", file=sys.stderr)
    if found:
        print("update check: the push is refused (docs/UPDATES.md, 'Every push is an update')", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
