"""
The one guard every stop of CarlEgid goes through: `python -m engine.app.stop_guard` (stop_carlegid.sh,
`python -m engine.launch stop`, and any script that calls them).

A script's own check of GET /api/chat-active is not enough: a request without a session is answered as the guest
(always empty). The guard asks the owner route instead, from this computer (no session = the owner):

  /api/chat-active/all       every user's chat with a turn running

Non-empty: the stop is refused (exit code BUSY) and the reasons are printed; the owner overrides with --force (or
CARLEGID_STOP_FORCE=1). An engine that does not answer is stopped as before: a hung engine must stay stoppable.
"""

from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.request

from engine.app import launch

BUSY = 3                        # exit code of a refused stop
TIMEOUT_S = 4.0
ROUTE = "/api/chat-active/all"


def engine_url(config: dict) -> str:
    return launch.health_url(config).removesuffix("/api/health")


def _get(url: str) -> dict | None:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE                     # the engine's own self-signed certificate
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S, context=context) as answer:
            found = json.loads(answer.read().decode("utf-8") or "{}")
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def reasons(config: dict, fetch=_get) -> list[str] | None:
    """Why a stop must wait now ([] = free), or None when the engine does not answer."""
    chats = fetch(engine_url(config) + ROUTE)
    if chats is None:
        return None
    return [f"a chat turn is running ({conversation})" for conversation in chats.get("conversation_ids") or []]


def forced(argv: list[str]) -> bool:
    return "--force" in argv or os.environ.get("CARLEGID_STOP_FORCE", "").strip().lower() in ("1", "true", "yes")


def check(config: dict, argv: list[str], out=sys.stdout, fetch=_get) -> int:
    """0 = the stop may go on, BUSY = refused (the reasons printed)."""
    if forced(argv):
        return 0
    found = reasons(config, fetch)
    if not found:
        return 0
    print("CarlEgid not stopped: " + "; ".join(found) + ".", file=out)
    print("Wait until the chats end (GET /api/chat-active/all empty), or stop anyway with --force.", file=out)
    return BUSY


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    return check(launch.load_config(), argv)


if __name__ == "__main__":
    sys.exit(main())
