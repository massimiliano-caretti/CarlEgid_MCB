"""
The fast gate's version check (the owner, 2026-11-06: every change raises CarlEgid's version by one): when tracked
files differ from HEAD, VERSION must be HEAD's version + 1 exactly (scripts/dev/bump_version.py), and the baked copies
must match it. A clean tree (the commit already made) passes.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.core import version  # noqa: E402

IGNORED = {"config/VERSION"}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=30).stdout


def main() -> int:
    now = version.current()
    if not now:
        print("VERSION is missing or malformed (G:001.0001)")
        return 1
    changed = [line[3:] for line in git("status", "--porcelain", "--untracked-files=no").splitlines()
               if line[3:].strip() not in IGNORED]
    before = git("show", "HEAD:config/VERSION").strip()
    merging = git("show", "MERGE_HEAD:config/VERSION").strip()      # a merge in progress: the later of the two
    if before and merging:
        try:
            before = max(before, merging, key=version.parse)
        except ValueError:
            pass
    if changed and before:
        expected = version.following(before)
        if now != expected:
            print(f"the change raises no version: VERSION is {now}, it must be {expected} "
                  f"(python scripts/dev/bump_version.py)")
            return 1
    sys.path.insert(0, str(ROOT / "scripts" / "dev"))
    from bump_version import BAKED                      # noqa: E402
    stale = [str(path.relative_to(ROOT)) for path, template in BAKED.items()
             if path.exists() and path.read_text() != template.format(v=now)]
    if stale:
        print(f"baked versions differ from VERSION ({now}): {stale} (python scripts/dev/bump_version.py --sync)")
        return 1
    print(f"version {now}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
