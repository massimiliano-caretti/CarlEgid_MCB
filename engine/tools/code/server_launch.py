"""
A server started by run_python / run_shell: it never ends by itself, so the call waited for its time limit.

Live 2026-11-18 (chat 00000000, FACE_TAG, qwen3.5:9b): `run_python path=src/web/app.py` (Flask's `app.run()` under
`__main__`) waited 600 s twice, then "✅ Applicazione attiva su http://127.0.0.1:5000" was written while the server had
been stopped at the time limit. shell_session `start` keeps a server running in the background; check_app looks at it.

    starts_server(code)        Python code that runs a server (Flask / FastAPI / http.server / aiohttp / Dash...)
    shell_server(command)      a shell line that runs one in the foreground (flask run, uvicorn, npm run dev...)
    refusal(what, command)     the answer before the dialog: start it with shell_session instead
    stopped_note(output)       after a timeout whose output shows a server listening: it is NOT running now
"""

from __future__ import annotations

import re

# A call that serves until stopped, at the start of a line (not a comment, not inside a string on one line)
PY_SERVER = re.compile(r"^[ \t]*(?!#)[^#\n]*?(?:\b(?!asyncio\.|trio\.|anyio\.)\w+\.run\([^)\n]*(?:host|port|debug)|"
                       r"\bapp\.run\(|\buvicorn\.run\(|"
                       r"\.serve_forever\(|socketio\.run\(|web\.run_app\(|waitress\.serve\(|\w+\.run_server\(|"
                       r"\w+\.launch\([^)\n]*server_port)", re.MULTILINE)
# The server program at a COMMAND position (line start or after ; & | ( , past exec/time/env, VAR=x and a folder such
# as .venv/bin/): live 2026-11-20 "pip install numpy mcp uvicorn starlette" was refused as a server (a package name)
COMMAND_START = r"(?:^|[;&|(])\s*(?:(?:exec|time|sudo|nice|env)\s+)*(?:[A-Za-z_]\w*=\S*\s+)*(?:[^\s;&|()]*/)?"
SHELL_SERVER = re.compile(COMMAND_START + r"(?:flask\s+run|uvicorn\s+\S|gunicorn\s+\S|hypercorn\s+\S|"
                          r"python3?\s+-m\s+(?:http\.server|flask\s+run|uvicorn)|streamlit\s+run|"
                          r"npm\s+(?:run\s+)?(?:dev|start|serve)\b|(?:npx\s+)?vite(?:\s+(?:dev|serve|preview))?\s*$|"
                          r"php\s+-S\s|rails\s+s(?:erver)?\b|manage\.py\s+runserver)")
BACKGROUND = re.compile(r"(?:^|\s)(?:nohup\s|setsid\s)|&\s*(?:$|[;)]|disown)")
LISTENING = re.compile(r"(?:Running on|Uvicorn running on|Serving HTTP on|Local:|listening on|Listening at|Server "
                       r"(?:started|running) (?:at|on)|available at)\s*:?\s*(https?://[^\s'\")]+|port \d+|\S+ port \d+)",
                       re.IGNORECASE)
TIMED_OUT = re.compile(r"Timed out after \d+")

REFUSAL = ("Not run: {what} starts a server, which keeps running until it is stopped: this call would wait for its "
           "time limit and then stop it. Start it in the background instead: shell_session action=start "
           "name=\"app\" command={command!r}; then shell_session action=logs name=\"app\" shows its address, and "
           "check_app url=<that address> looks at the page. Tell the user the address only once it answers.")
STOPPED = ("[CarlEgid: the output shows a server listening ({where}), but the call reached its time limit and the "
           "server was STOPPED: it is not running now, nothing answers at that address. Start it with shell_session "
           "action=start (background), then check_app url=... before telling the user it is up.]")


def starts_server(code: str) -> bool:
    return bool(PY_SERVER.search(code or ""))


def shell_server(command: str) -> bool:
    return bool(SHELL_SERVER.search(command or "")) and not BACKGROUND.search(command or "")


PY_FILE = re.compile(r"(?:^|[;&|(]\s*|\s)python3?(?:\.\d+)?\s+(?:-u\s+)?(\"[^\"]+\.py\"|'[^']+\.py'|\S+\.py)\b")


def shell_script_server(command: str, cwd) -> bool:
    """`python <file>.py` in the foreground whose file runs a server (read from the command's folder)."""
    from pathlib import Path

    if BACKGROUND.search(command or ""):
        return False
    for raw in PY_FILE.findall(command or ""):
        path = Path(raw.strip("\"'"))
        if not path.is_absolute():
            if cwd is None:
                continue
            path = Path(cwd) / path
        try:
            if path.is_file() and path.stat().st_size < 2_000_000 and starts_server(path.read_text(errors="replace")):
                return True
        except OSError:
            continue
    return False


def refusal(what: str, command: str) -> str:
    return REFUSAL.format(what=what, command=command)


def stopped_note(output: str) -> str:
    if not TIMED_OUT.search(output or ""):
        return ""
    found = LISTENING.search(output or "")
    return STOPPED.format(where=found.group(1)) if found else ""



def python_refusal(arguments: dict) -> str:
    """run_python's refusal of a script that runs a server ("" = run it). The `path` a model passes for a project
    script (repaired into code by script_repair.expand_call) names the command to start in the background."""
    if not starts_server(str(arguments.get("code") or "")):
        return ""
    where = str(arguments.get("path") or "").strip()
    return refusal("this script", f"python {where}" if where else "python <the script saved in the project>")

__all__ = ["python_refusal", "refusal", "shell_script_server", "shell_server", "starts_server", "stopped_note"]
