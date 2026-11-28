"""
Removes every temporary chat and its TEMPORARY_CHAT folder, with CarlEgid stopped:

    python -m engine.maintenance.temporary_cleanup            lists what would be removed (nothing is touched)
    python -m engine.maintenance.temporary_cleanup --write    removes it

Each chat goes through the engine's own end of a temporary chat (engine/api/chat_deletion.remove_temporary: the
ordinary deletion, every row naming it in every chat space, its folder and the paths of its manifest), then the
folders whose chat is gone and the paths ended chats could not remove then. The same safety rules: only the folders
under data/TEMPORARY_CHAT and the exact paths of a manifest, links refused. Refused while the engine runs. Only ids,
counts and the paths not removed are printed, never a chat's text.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from pathlib import Path
from typing import Any

from engine.core.service_views import ChatRemoval, ConversationStorage


def engine_answers(port: int) -> bool:
    """The engine answers on this computer, over HTTPS (server.https, its own certificate) or HTTP. Live 2026-11-06:
    asked over HTTP only, an HTTPS engine looked stopped and a maintenance step would have run beside it."""
    import ssl
    import urllib.error
    import urllib.request

    local = ssl.create_default_context()
    local.check_hostname, local.verify_mode = False, ssl.CERT_NONE     # 127.0.0.1 only: nothing leaves this computer
    for url, context in ((f"https://127.0.0.1:{port}/api/health", local), (f"http://127.0.0.1:{port}/api/health", None)):
        try:
            with urllib.request.urlopen(url, timeout=3, context=context):    # noqa: S310 - localhost
                return True
        except urllib.error.HTTPError:
            return True                                # it answered (an error status is still an engine)
        except (OSError, ssl.SSLError):
            continue
    return False


def engine_running(settings: Any) -> bool:
    """The engine answers on its port, or a live engine process holds the data folder."""
    from engine.maintenance.plan_memories import engine_running as holds

    port = int(getattr(getattr(settings, "server", None), "engine_port", 8780) or 8780)
    return engine_answers(port) or holds(Path(settings.paths.data_dir) / "TEMPORARY_CHAT")


def found(services: ConversationStorage) -> tuple[list[dict], list[str]]:
    """(the temporary chats: space, id, user, messages, folder present) and the orphan folders."""
    from engine.storage import space_routing
    from engine.storage.temporary_chat import container, removal

    base = container(services.settings.paths.data_dir)

    def in_space(_space: str) -> list[dict]:
        rows = services.database.query(
            "SELECT c.id, c.user_id, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS messages "
            "FROM conversations c WHERE c.temporary = 1")
        return [{"id": row["id"], "user": (row["user_id"] or "guest")[:8], "messages": row["messages"],
                 "folder": (base / row["id"]).exists()} for row in rows]

    chats = [{"space": space or "default", **chat} for space, rows in space_routing.each(services.database, in_space)
             for chat in rows]
    return chats, removal.orphans(services)


async def clean(services: ChatRemoval, chats: list[dict], orphans: list[str]) -> None:
    from engine.api.chat_deletion import remove_temporary
    from engine.storage.chat_spaces import chat_space
    from engine.storage.temporary_chat import removal

    for chat in chats:
        space = "" if chat["space"] == "default" else chat["space"]
        with chat_space(space) if space else contextlib.nullcontext():
            await remove_temporary(services, chat["id"])
    from engine.storage.temporary_chat import wipe

    for conversation_id in orphans:
        for path in wipe.retry(services.settings.paths.data_dir, conversation_id):   # what it made outside, again
            print(f"not removed: {path}")
        removal.remove_folder(services.settings.paths.data_dir, conversation_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Remove every temporary chat and its TEMPORARY_CHAT folder")
    parser.add_argument("--write", action="store_true", help="remove them (default: only list them)")
    arguments = parser.parse_args(argv)
    from engine.core.settings import get_settings

    settings = get_settings()
    if engine_running(settings):
        print("The engine is running: stop CarlEgid first. Nothing was removed.")
        return 2
    from engine.app.container import build_services
    from engine.core import person_roles, persons

    persons.configure(settings.paths.data_dir, person_roles.admin_account(settings.paths.database_file) or None)
    if getattr(settings.paths, "person_dir", None) is None:
        settings.paths.person_id = persons.MAIN
    services = build_services(settings)
    try:
        chats, orphans = found(services)
        for chat in chats:
            print(f"chat {chat['id']}  space {chat['space']}  user {chat['user']}  {chat['messages']} messages  "
                  f"folder {'yes' if chat['folder'] else 'no'}")
        for name in orphans:
            print(f"folder without a chat: TEMPORARY_CHAT/{name}")
        if not chats and not orphans:
            print("No temporary chat to remove.")
        elif not arguments.write:
            print(f"Dry run: {len(chats)} chat(s) and {len(orphans)} folder(s) would be removed (add --write).")
        else:
            asyncio.run(clean(services, chats, orphans))
            left, gone = found(services)
            print(f"Removed {len(chats) - len(left)} chat(s) and {len(orphans) - len(gone)} folder(s).")
    finally:
        services.database.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
