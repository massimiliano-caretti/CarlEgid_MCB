"""
python -m engine.maintenance.media_migration [--dry-run | --write] [--data-dir D] [--comfyui C] [--out BASE]

--dry-run (the default) writes BASE.json (the manifest) and BASE.md (the list grouped by destination) and moves
nothing; --write first plans exactly as the dry run, then moves (moves.py): only with the owner's OK on the list, and
with CarlEgid stopped (a file in use is never moved under a running engine).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from engine.maintenance.media_migration import attribution, evidence, plan, report, sources


def comfy_root_of(settings) -> Path | None:
    root = Path(str(getattr(settings.comfyui, "root_dir", "") or "~/ComfyUI")).expanduser()
    return root if root.is_dir() else None


def build_plan(data_dir: Path, comfy_root: Path | None, comfy_url: str = "",
               scratch: Path | None = None) -> tuple[list[plan.Entry], list[str]]:
    """Every source attributed and given its destination (nothing written anywhere but the scratch copies)."""
    from engine.core import persons
    from engine.storage import media_home

    data_dir = Path(data_dir)
    persons.configure(data_dir, bind=False)   # the names; the reference person: the admin's (evidence.py)
    found = sources.everything(data_dir, comfy_root)
    chat_folders = [(source.key, data_dir / source.kind / source.key) for source in found
                    if source.kind in ("workspace", "files")]
    for part in media_home.PARTS:                      # the chats' folders already in a home: their contents count too
        for base in media_home.chat_bases(data_dir, part):
            if base.is_dir():
                chat_folders += [(folder.name, folder) for folder in base.iterdir() if folder.is_dir()]
    gathered, problems = evidence.gather(data_dir, list(dict.fromkeys(chat_folders)), comfy_url, scratch)
    from engine.storage import media_accounts

    taken: dict[str, str] = {}
    entries = []
    before = media_accounts._store
    media_accounts.use_store(_Accounts(gathered.accounts))      # an account's folder named from its copied row
    try:
        for source in found:
            digest = evidence.sha256(source.path)
            found_owner = attribution.attribute(source, gathered, digest, comfy_root)
            entries.append(plan.entry(source, found_owner, digest, data_dir, taken))
    finally:
        media_accounts.use_store(before)
    return entries, problems


class _Accounts:
    """The accounts read from the copied databases, as media_accounts asks the user store."""

    def __init__(self, accounts: dict[str, dict]):
        self._accounts = accounts

    def get(self, user_id: str) -> dict | None:
        found = self._accounts.get(user_id)
        return {"id": user_id, **found} if found is not None else None

    def list_users(self) -> list[dict]:
        return [{"id": user_id, **found} for user_id, found in self._accounts.items()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m engine.maintenance.media_migration")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="the plan only (default)")
    mode.add_argument("--write", action="store_true", help="move, after the owner's OK on the dry-run list")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--comfyui", type=Path, default=None, help="ComfyUI's folder (default: comfyui.root_dir)")
    parser.add_argument("--out", type=Path, default=None, help="BASE of BASE.json and BASE.md")
    parser.add_argument("--scratch", type=Path, default=None, help="where the database copies are made")
    parser.add_argument("--exclude-kind", action="append", default=[],
                        help="leave the files of this kind where they are (e.g. cache, proposals, test_runs: a part the "
                             "owner has not approved yet); repeatable")
    parser.add_argument("--exclude-unattributed", action="store_true",
                        help="leave the unattributed files out of the moves (the owner decides about them apart)")
    args = parser.parse_args(argv)
    from engine.core.settings import get_settings

    settings = get_settings()
    data_dir = (args.data_dir or settings.paths.data_dir).resolve()
    comfy_root = args.comfyui.expanduser().resolve() if args.comfyui else comfy_root_of(settings)
    comfy_url = str(getattr(settings.comfyui, "base_url", "") or "")
    entries, problems = build_plan(data_dir, comfy_root, comfy_url, args.scratch)
    excluded = set(args.exclude_kind)
    entries = [entry for entry in entries if entry.kind not in excluded
               and not (args.exclude_unattributed and str(entry.owner).startswith("unattributed"))]
    base = args.out or data_dir / "CARLEGID_SYSTEM" / "media" / "media_migration_dryrun"
    as_json, as_md = report.write(base, entries, problems, data_dir, comfy_root)
    print(f"{len(entries)} files planned; the list: {as_md}; the manifest: {as_json}")
    if not args.write:
        return 0
    from engine.maintenance.media_migration import moves

    results = moves.write(entries, data_dir)
    for outcome, paths in sorted(results.items()):
        print(f"{outcome}: {len(paths)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
