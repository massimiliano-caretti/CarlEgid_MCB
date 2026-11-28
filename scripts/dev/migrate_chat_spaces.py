"""
Moves chats and long-term memories out of the default chat space (storage.chat_spaces; engine/maintenance/chat_space_move).

    python scripts/dev/migrate_chat_spaces.py --chat <id>            # dry run: the plan, rows per table, the checks,
                                                                     # all on a copy of the files (nothing written)
    python scripts/dev/migrate_chat_spaces.py --chat <id> --execute  # the move: the engine stopped, a backup first

CarlEgid's chats are the ones named by --chat plus the VS Code client's coding chats found in the engine's log
(--no-editor-log: only the named ones); another account's chats and memories go to that account's person. A second
run moves nothing. --offline-copy runs --execute on a copy of the data folder while an engine answers (never on the
configured data folder).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import ssl
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def engine_answers(port: int) -> bool:
    """The engine answers /api/version on this computer (HTTPS with its own certificate, or HTTP)."""
    local = ssl.create_default_context()
    local.check_hostname, local.verify_mode = False, ssl.CERT_NONE     # 127.0.0.1 only
    for url, context in ((f"https://127.0.0.1:{port}/api/version", local), (f"http://127.0.0.1:{port}/api/version", None)):
        try:
            with urllib.request.urlopen(url, timeout=3, context=context):    # noqa: S310 - localhost
                return True
        except urllib.error.HTTPError:
            return True
        except (OSError, ssl.SSLError):
            continue
    return False


def _plan(data: Path, default_space: str, args):
    from engine.core import persons
    from engine.maintenance.chat_space_move import files, plan

    person_id = default_space.split(":", 1)[1]
    person_file = persons.layout(persons.person_dir(data, person_id), person_id).conversations_file
    with closing(files.read_only(data / files.FRAMEWORK)) as connection:
        connection.execute("ATTACH DATABASE ? AS person", (f"file:{urllib.parse.quote(str(person_file))}?mode=ro",))
        editor_log = None if args.no_editor_log or not args.editor_log else Path(args.editor_log)
        return plan.build(connection, data, default_space, set(args.chat), editor_log, args.system_user)


def _summary(found) -> dict:
    by_target: dict[str, dict] = {}
    for chat, target in found.chats.items():
        by_target.setdefault(target, {"chats": [], "memories": 0})["chats"].append(f"{chat} ({found.reasons[chat]})")
    for target in found.memories.values():
        by_target.setdefault(target, {"chats": [], "memories": 0})["memories"] += 1
    return {"default_space": found.default_space, "moves": by_target, "left_for_the_owner": found.left}


def run(data: Path, default_space: str, args) -> dict:
    """Plan, prepare, move and check on the files of `data`."""
    from engine.maintenance.chat_space_move import checks, files, move

    found = _plan(data, default_space, args)
    out = {"plan": _summary(found)}
    if not found.chats and not found.memories:
        out["result"] = "nothing to move"
        return out
    before = checks.totals(files.space_files(data)[1:])
    space_files = move.prepare(data, found)
    result = move.execute(data / files.FRAMEWORK, found, space_files)
    after_files = files.space_files(data)
    after = checks.totals(after_files[1:])
    out.update({"files": result.files, "rows_moved": result.moved, "registered": result.registered,
                "totals_equal": before == after, "checks": checks.report(after_files)})
    if before != after:
        out["totals_diff"] = {key: (before[key], after[key]) for key in set(before) | set(after)
                              if before[key] != after[key]}
    return out


def main() -> int:
    from engine.core import persons
    from engine.core.settings.loading import get_settings
    from engine.maintenance.chat_space_move import files
    from engine.maintenance.chat_space_move.plan import SYSTEM_USER_CHAT, SYSTEM_USER_MAIN
    from engine.storage.space_ids import person_space

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--data", help="the data folder (default: settings.paths.data_dir)")
    parser.add_argument("--chat", action="append", default=[], help="a chat that goes to CarlEgid's space")
    parser.add_argument("--editor-log", help="the engine's log (default <data>/logs/engine.log)")
    parser.add_argument("--no-editor-log", action="store_true", help="no VS Code chats from the log")
    parser.add_argument("--system-user", choices=(SYSTEM_USER_MAIN, SYSTEM_USER_CHAT), default=SYSTEM_USER_MAIN,
                        help="CarlEgid's space with the main account (default) or with each chat's own user")
    parser.add_argument("--dry-run", action="store_true", help="the default: everything on a copy, nothing written")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--offline-copy", action="store_true", help="--execute on a copy while an engine answers")
    parser.add_argument("--port", type=int, action="append", help="a port the engine may answer on (default: the "
                        "engine's and the interface's, 8770 and 8771)")
    parser.add_argument("--person", help="the default space's person id (default: settings.paths.person_id)")
    args = parser.parse_args()
    settings = get_settings()
    live = Path(settings.paths.data_dir).resolve()
    data = Path(args.data or live).resolve()
    person_id = args.person or settings.paths.person_id
    if person_id not in persons.folders(data):
        print(f"no person {person_id!r} in {data}: name the default space's person with --person")
        return 2
    default_space = person_space(person_id)
    args.editor_log = args.editor_log or str(data / "logs" / "engine.log")     # the real log, for the copy too

    if not args.execute or args.dry_run:
        (data / "backups").mkdir(parents=True, exist_ok=True)          # the copy stays inside the data folder
        with tempfile.TemporaryDirectory(prefix="chat_spaces_dry_run_", dir=data / "backups") as scratch:
            files.snapshot(data, Path(scratch))
            out = run(Path(scratch), default_space, args)
        out["dry_run"] = True
        print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
        return 0
    if args.offline_copy and data == live:
        print("--offline-copy is for a copy of the data folder, not the configured one: nothing was moved.")
        return 2
    if not args.offline_copy and any(engine_answers(port) for port in args.port or (8770, 8771)):
        print("The engine is running: stop it first (scripts/launch/stop_carlegid.sh), nothing was moved.")
        return 2
    found = _plan(data, default_space, args)
    if not found.chats and not found.memories:
        print(json.dumps({"plan": _summary(found), "result": "nothing to move"}, ensure_ascii=False, indent=1))
        return 0                                       # a second run: no backup, nothing opened for writing
    print("backup:", files.backup(data))
    try:
        out = run(data, default_space, args)
    except (RuntimeError, sqlite3.Error) as exc:
        print(f"nothing was moved: {exc}")
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    return 0 if out.get("totals_equal", True) else 1


if __name__ == "__main__":
    sys.exit(main())
