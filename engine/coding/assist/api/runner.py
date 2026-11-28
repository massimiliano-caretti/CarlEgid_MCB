"""
Subprocess helpers of api_cards.run_json_script (engine/coding/assist/api_cards.py): the folders an interpreter
needs inside the sandbox, the restricted run (`python -I` + import guard, never an interpreter of the project) and
the JSON records printed one per line (partial on timeout).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
from pathlib import Path

from engine.coding.assist.api.resolver_script import GUARD_PRELUDE, GUARD_VARIABLE

logger = logging.getLogger(__name__)


def _inside(path: Path, root: Path) -> bool:
    try:
        return Path(os.path.realpath(path)).is_relative_to(Path(os.path.realpath(root)))
    except (OSError, ValueError):
        return True                                    # unsure: treated as part of the project


def _interpreter_dirs(python: str) -> list[Path]:
    """Folders an interpreter needs to start inside the sandbox (its venv and its real prefix), never HOME itself."""
    home = Path(os.path.realpath(Path.home()))
    found: list[Path] = []
    for executable in (Path(os.path.abspath(python)), Path(os.path.realpath(python))):
        prefix = executable.parent.parent if executable.parent.name in ("bin", "Scripts") else executable.parent
        prefix = Path(os.path.realpath(prefix))
        if prefix != Path(prefix.anchor) and not home.is_relative_to(prefix) and prefix not in found:
            found.append(prefix)
    return found


def _restricted_env(root: Path) -> dict[str, str]:
    from engine.sandbox.core import SECRET_ENV
    env = {name: value for name, value in os.environ.items() if not SECRET_ENV.search(name)}
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg",
                GUARD_VARIABLE: str(Path(os.path.realpath(root)))})
    return env


def _project_interpreter(python: str, root: Path) -> bool:
    """The interpreter lives in the project (e.g. .venv/bin/python, a symbolic link to a system Python: its
    site-packages and .pth files are the project's own, so starting it runs the project's code)."""
    path = Path(os.path.abspath(os.path.expanduser(python)))
    roots = {Path(os.path.abspath(root)), Path(os.path.realpath(root))}
    return any(path.is_relative_to(base) for base in roots) or _inside(path, root)


def _restricted_run(python: str, script: str, payload: object, root: Path, timeout_s: float, label: str) -> list[dict]:
    """No isolation: `python -I` with the import guard, never an interpreter of the project itself."""
    if _project_interpreter(python, root):
        logger.debug("%s skipped: the interpreter %s is inside the project and no isolated sandbox is available",
                     label, python)
        return []
    import tempfile
    return _run_records([python, "-I", "-c", GUARD_PRELUDE + script], payload, Path(tempfile.gettempdir()),
                        _restricted_env(root), timeout_s, label)


def _run_records(command: list[str], payload: object, cwd: Path, env: dict[str, str], timeout_s: float,
                 label: str) -> list[dict]:
    posix = os.name == "posix"
    try:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, cwd=str(cwd) if Path(cwd).is_dir() else None, env=env,
                                   start_new_session=posix)
    except (OSError, ValueError) as exc:
        logger.debug("%s not started (%s): %s", label, command[0], exc)
        return []
    data = json.dumps(payload).encode()
    try:
        output, _ = process.communicate(data, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        logger.debug("%s timed out after %.1f s", label, timeout_s)
        _kill(process, posix)
        try:
            output, _ = process.communicate(timeout=2)        # what was printed before the kill
        except (subprocess.TimeoutExpired, OSError, ValueError):
            output = b""
    except OSError as exc:
        logger.debug("%s failed: %s", label, exc)
        return []
    records = []
    for line in (output or b"").decode("utf-8", errors="replace").splitlines():
        if line.startswith("{"):
            try:
                records.append(json.loads(line))
            except ValueError:
                continue
    return records


def _kill(process: subprocess.Popen, posix: bool) -> None:
    try:
        if posix:
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except (OSError, ProcessLookupError):
        pass
