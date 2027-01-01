"""
The fast gate's privacy check (TODO_LIST L6.2): what must never be committed or exported, checked on the files git
tracks (`git ls-files`), never on the commit metadata (the owner's name and e-mail as an author are no leak).

It fails when:
  - a tracked path is under CarlEgid_corpo/ (the retired in-tree home of the hardware body) or names the private body
    repository (ELECTRONIC_NOSE...): only the paths are looked at, such a file is never read;
  - .gitignore no longer excludes CarlEgid_corpo/ (asked to git itself: `git check-ignore --no-index`);
  - a tracked path is inside (or is) a foreign folder (engine/core/foreign_dirs.py: a nested folder with a separate
    program's manifest or a repository of its own): never part of this repository;
  - a tracked path is personal data of an installation: anything of the data folder (chats, artifacts, uploads, logs),
    a database, a log, the local settings or the local list of private words;
  - a tracked file is a real env / secrets file (.env, secrets.yaml, .netrc...; *.example templates are fine);
  - a tracked text file holds a secret found by the engine's own detector
    (engine/coding/verification/security/secret_scan.py: private keys, provider tokens, passwords in URLs, high-entropy
    values assigned to secret names) that is not in the accepted baseline of made-up test values (SECRET_BASELINE:
    path, rule and a short sha1 of the value, never the value);
  - a tracked text file holds the owner's e-mail address (`git config user.email`, or --email).

Nothing secret is printed: a secret appears only in its masked form, the e-mail as "the owner's e-mail".

    python scripts/ci/check_privacy.py                    # this repository (exit 1 on a problem)
    python scripts/ci/check_privacy.py --root DIR         # another checkout (the clean export)
    python scripts/ci/check_privacy.py --update-baseline  # accept the secrets found now (review them first!)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.coding.verification.security.secret_scan import (  # noqa: E402
    EXAMPLE_SUFFIXES, is_env_file, scan_secrets)

SECRET_BASELINE = ROOT / "scripts" / "ci" / "secret_baseline.json"
BODY_FOLDER = "CarlEgid_corpo"
PRIVATE_PATH = re.compile(rf"(^|/){BODY_FOLDER}(/|$)|electronic[_ -]?nose", re.IGNORECASE)
MAX_TEXT_BYTES = 2_000_000                   # larger tracked files are data dumps: not scanned
CHUNKS_PER_WORKER = 4


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #

# The data folder at the root (chats, artifacts, uploads, logs), a database or a log anywhere, the local configuration
PERSONAL_DATA = re.compile(r"^data/|\.(?:sqlite3?|db)(?:-wal|-shm|-journal)?$|\.log$"
                           r"|(?:^|/)(?:settings\.local\.ya?ml|private_words\.local\.txt|CLAUDE\.local\.md)$", re.IGNORECASE)


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=60)


def tracked_paths(root: Path) -> list[str]:
    done = git(root, "ls-files", "-z")
    if done.returncode != 0:
        raise RuntimeError(f"git ls-files failed in {root}: {done.stderr.strip()[:200]}")
    return [path for path in done.stdout.split("\0") if path]


def private_path_problems(paths: list[str]) -> list[str]:
    """Tracked paths of the hardware body (never read, only named)."""
    return [f"private body path is tracked: {path}" for path in paths if PRIVATE_PATH.search(path)]


def foreign_path_problems(root: Path, paths: list[str]) -> list[str]:
    """Tracked paths inside a foreign folder below the root, or a foreign folder tracked as a whole (a gitlink)."""
    from engine.core.foreign_dirs import foreign, outside_foreign

    kept = set(outside_foreign(root, paths))
    return [f"a foreign folder's path is tracked: {path}" for path in paths
            if path not in kept or ((root / path).is_dir() and foreign(root / path))]


def personal_data_problems(paths: list[str]) -> list[str]:
    """Tracked paths that belong to an installation, never to the program: its data folder, databases, logs, settings."""
    return [f"personal data of an installation is tracked: {path}" for path in paths if PERSONAL_DATA.search(path)]


def gitignore_problem(root: Path) -> str | None:
    """None when git ignores CarlEgid_corpo/ (by any rule of .gitignore), else the problem."""
    done = git(root, "check-ignore", "--no-index", "-q", f"{BODY_FOLDER}/probe")
    if done.returncode == 0:
        return None
    if done.returncode == 1:
        return f".gitignore no longer excludes {BODY_FOLDER}/"
    return f"git check-ignore failed: {done.stderr.strip()[:200]}"


def env_file_problems(paths: list[str]) -> list[str]:
    """Tracked env / secrets files (templates such as .env.example are allowed)."""
    return [f"env or secrets file is tracked: {path}" for path in paths
            if is_env_file(path) and not path.lower().endswith(EXAMPLE_SUFFIXES)]


# --------------------------------------------------------------------------- #
# Contents (scanned in parallel: the tree is tens of MB)
# --------------------------------------------------------------------------- #

def _scan_chunk(job: tuple[str, list[str], str]) -> list[tuple[str, str, str, int, str, str]]:
    """(kind, path, rule, line, masked, fingerprint) of the secrets and e-mail occurrences of some files."""
    root, paths, email = job
    found = []
    for path in paths:
        try:
            data = (Path(root) / path).read_bytes()
        except OSError:                                     # deleted on disk, a broken link, a submodule
            continue
        if len(data) > MAX_TEXT_BYTES or b"\0" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        for hit in scan_secrets(text, path, allow_fixtures=False):
            found.append(("secret", path, hit.rule, hit.line, hit.masked, hit.fingerprint))
        if email:
            lowered = text.lower()
            position = lowered.find(email)
            if position >= 0:
                found.append(("email", path, "owner_email", text.count("\n", 0, position) + 1, "", ""))
    return found


def scan_contents(root: Path, paths: list[str], email: str = "", workers: int | None = None) -> list[tuple]:
    candidates = [path for path in paths if not PRIVATE_PATH.search(path)]     # body files are never opened
    workers = max(1, min(workers or os.cpu_count() or 1, 32))
    if workers == 1:
        return _scan_chunk((str(root), candidates, email.lower()))
    # largest files first, dealt round-robin: the big translation catalogues do not end up in one chunk
    candidates.sort(key=lambda path: _size(root / path), reverse=True)
    count = workers * CHUNKS_PER_WORKER
    jobs = [(str(root), candidates[i::count], email.lower()) for i in range(count)]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        found = [item for part in pool.map(_scan_chunk, jobs) for item in part]
    return sorted(found)


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def load_baseline(path: Path) -> set[tuple[str, str, str]]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("accepted", [])
    except (OSError, ValueError):
        return set()
    return {(entry["path"], entry["rule"], entry["fingerprint"]) for entry in entries}


def save_baseline(path: Path, found: list[tuple]) -> int:
    accepted = sorted({(item[1], item[2], item[5]) for item in found if item[0] == "secret"})
    payload = {"note": "made-up secrets of tests and samples, accepted by scripts/ci/check_privacy.py: path, rule and a "
                       "short sha1 of the value (never the value); review a new entry before accepting it",
               "accepted": [{"path": p, "rule": r, "fingerprint": f} for p, r, f in accepted]}
    rows = ",\n".join("  " + json.dumps(entry) for entry in payload["accepted"])      # one entry per line
    path.write_text(f'{{"note": {json.dumps(payload["note"])},\n "accepted": [\n{rows}\n]}}\n', encoding="utf-8")
    return len(accepted)


def content_problems(found: list[tuple], baseline: set[tuple[str, str, str]]) -> list[str]:
    problems = []
    for kind, path, rule, line, masked, fingerprint in found:
        if kind == "email":
            problems.append(f"{path}:{line}: the owner's e-mail address")
        elif (path, rule, fingerprint) not in baseline:
            problems.append(f"{path}:{line}: {rule} ({masked})")
    return problems


def owner_email(root: Path) -> str:
    done = git(root, "config", "user.email")
    return done.stdout.strip() if done.returncode == 0 else ""


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def check(root: Path, baseline: Path = SECRET_BASELINE, email: str | None = None, workers: int | None = None,
          update_baseline: bool = False, paths: list[str] | None = None) -> list[str]:
    """
    The problems of the repository at `root`: its tracked files, or `paths` (the export's files about to be committed).
    update_baseline: the secrets found now are accepted first.
    """
    paths = tracked_paths(root) if paths is None else paths
    problems = private_path_problems(paths) + foreign_path_problems(root, paths) + personal_data_problems(paths)
    ignored = gitignore_problem(root)
    if ignored:
        problems.append(ignored)
    problems += env_file_problems(paths)
    found = scan_contents(root, paths, owner_email(root) if email is None else email, workers)
    if update_baseline:
        print(f"baseline: {save_baseline(baseline, found)} accepted secrets written to {baseline}")
    return problems + content_problems(found, load_baseline(baseline))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="the git checkout to check (default: this one)")
    parser.add_argument("--baseline", type=Path, default=SECRET_BASELINE)
    parser.add_argument("--email", default=None, help="the owner's e-mail (default: git config user.email)")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--update-baseline", action="store_true", help="accept every secret found now")
    args = parser.parse_args(argv)
    start = time.monotonic()
    problems = check(args.root.resolve(), args.baseline, args.email, args.workers, args.update_baseline)
    for problem in problems:
        print("PRIVACY:", problem)
    seconds = time.monotonic() - start
    if problems:
        print(f"{len(problems)} privacy problem(s) ({seconds:.1f} s)")
        return 1
    print(f"privacy check clean ({seconds:.1f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
