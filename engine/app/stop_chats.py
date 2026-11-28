"""
Stops every chat turn running now, from this computer: `python -m engine.app.stop_chats` (scripts/launch/stop_chats.sh).

The owner, 25/11, asked to stop every chat in progress at once; the per-chat route POST /api/chat/{id}/stop, called
from this computer without a session, answers "Conversation not found" for a signed-in user's chat (chat spaces). This
asks the owner route POST /api/chat-active/all/stop instead (no session here = the owner, as for stop_guard.py): each
turn ends as after its own Stop button, and CarlEgid itself keeps running.
Exit codes: 0 stopped (or nothing was running), 1 the engine does not answer.
"""

from __future__ import annotations

import json
import ssl
import sys
import urllib.request

from engine.app import launch
from engine.app.stop_guard import engine_url

ROUTE = "/api/chat-active/all/stop"
TIMEOUT_S = 10.0
UNREACHABLE = 1


def _post(url: str) -> dict | None:
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE                     # the engine's own self-signed certificate
    request = urllib.request.Request(url, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=context) as answer:
            found = json.loads(answer.read().decode("utf-8") or "{}")
    except (OSError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def stop_all(config: dict, out=sys.stdout, post=_post) -> int:
    answer = post(engine_url(config) + ROUTE)
    if answer is None:
        print("CarlEgid does not answer: no chat stopped.", file=out)
        return UNREACHABLE
    stopped = answer.get("conversation_ids") or []
    print(f"Stopped {len(stopped)} chat(s): {', '.join(stopped)}." if stopped else "No chat was running.", file=out)
    return 0


def main() -> int:
    return stop_all(launch.load_config())


if __name__ == "__main__":
    sys.exit(main())
