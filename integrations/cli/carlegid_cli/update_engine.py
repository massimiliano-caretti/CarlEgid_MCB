"""
`carlegid update` with CarlEgid running: the engine does the update itself, exactly as Settings > Updates does
(engine/api/routes/system/updates.py, engine/app/update_apply.py): a safety backup of the data, a wait until nobody
chats, the restart on the new code, and the way back when the new version does not start.

hand_over() gives it to the engine and follows it to its end. It answers None when the engine cannot be asked (not
reachable, not signed in as the owner, older than these routes, another folder or another commit than the one shown
here): cmd_update then updates the folder directly, with its own checks.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable, TextIO

ROUTES = "/api/system/updates"
POLL_S = 2.0
APPLY_TIMEOUT_S = 3600.0                # the safety backup of a big data folder is made before the route answers
SILENT_LIMIT_S = 900.0                  # the engine restarts meanwhile: no answer for longer is no longer a restart
RUNNING = {"waiting": "Waiting until no chat or job is running", "stopping": "Stopping CarlEgid",
           "updating": "Updating the code", "starting": "Starting the new version"}
DONE = "done"


def default_client() -> Any:
    from carlegid_cli.client import EngineClient, default_engine_url, default_token

    return EngineClient(default_engine_url(), default_token())


def _text(said: Any) -> str:
    return str(said.get("text") or "") if isinstance(said, dict) else str(said or "")


def hand_over(client: Any, head: str, target: str, stdout: TextIO, stderr: TextIO, *,
              sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> int | None:
    """0 updated, 1 refused or undone (said on stderr), None: update the folder directly."""
    from carlegid_cli.client import EngineError

    try:
        found = client.post(f"{ROUTES}/check")
        if not isinstance(found, dict) or found.get("head") != head or found.get("remote_head") != target:
            stdout.write("The running engine does not follow this folder and commit: updating the folder directly\n")
            return None
        if not found.get("can_update"):
            reasons = [_text(item) for item in found.get("blockers") or [found.get("error")]]
            stderr.write(f"error: not updated: {'; '.join(filter(None, reasons)) or found.get('state')}\n")
            return 1
        stdout.write("Making a safety backup of the data...\n")
        started = client.request("POST", f"{ROUTES}/apply", {"target": target}, timeout=APPLY_TIMEOUT_S)
    except EngineError as exc:
        if exc.status == 409:                             # a full disk, GitHub changed meanwhile...: a real refusal
            stderr.write(f"error: not updated: {exc.detail}\n")
            return 1
        stdout.write(f"The running engine did not take the update ({exc.detail}): updating the folder directly\n")
        return None
    if started.get("backup"):
        stdout.write(f"Backup: {started['backup']}\n")
    try:
        return _follow(client, started, stdout, stderr, sleep, clock)
    except KeyboardInterrupt:
        stdout.write("\nThe update goes on without this command: Settings > Updates shows it and can cancel it "
                     "while it waits\n")
        return 1


def _follow(client: Any, state: dict, stdout: TextIO, stderr: TextIO, sleep, clock) -> int:
    from carlegid_cli.client import EngineError

    shown, answered = "", clock()
    while True:
        name = str(state.get("state") or "")
        if name not in RUNNING:
            break
        line = RUNNING[name]
        waiting = ", ".join(filter(None, (_text(item) for item in state.get("waiting_for") or [])))
        line += f": {waiting}" if waiting else ""
        if line != shown:
            stdout.write(f"{line}\n")
            stdout.flush()
            shown = line
        sleep(POLL_S)
        try:
            state = (client.get(ROUTES) or {}).get("apply") or {}
            answered = clock()
        except EngineError as exc:                        # restarting: no answer for a while is expected
            if clock() - answered > SILENT_LIMIT_S:
                stderr.write(f"error: CarlEgid has not answered since the update began ({exc.detail}): "
                             "see data/logs/update_apply.log\n")
                return 1
    if name == DONE:
        stdout.write(f"Updated: CarlEgid {state.get('running_version') or state.get('version') or ''} is running\n")
        return 0
    stderr.write(f"error: not updated ({name or 'unknown state'}): "
                 f"{_text(state.get('error')) or 'see data/logs/update_apply.log'}\n")
    return 1


def folder_client(folder: Path) -> Any | None:
    """The client of the engine that runs from this folder; None when the CLI is set to another one."""
    from carlegid_cli.client import engine_dir

    known = engine_dir()
    return default_client() if known is not None and known.resolve() == Path(folder).resolve() else None


__all__ = ["folder_client", "hand_over"]
