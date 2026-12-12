"""
What the thin trial wrappers of scripts/trials/ share: the facts file the runner reads back, the engine client (the
terminal client's own EngineClient, on the staging engine of the run), a scratch git repository in a folder with no
hidden part, the GPU-busy wait of supervise.py for the wrappers that pause their own work ("self"), and where the
staging copy of the run keeps its configuration and its data (read only, and only a staging copy's: never the live
data).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# ROOT too: a wrapper is started as `python scripts/trials/<name>.py`, so Python puts only scripts/trials/ on the path
# (the runner's cwd does not count), and a wrapper reading the engine's code (`from engine...`) needs the repository
# root; inserted first, so the folders below come before it (trials of 2026-12-12: gpu-artifact-list stopped there)
for folder in (ROOT, HERE, ROOT / "integrations" / "cli", ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
FORBIDDEN_PORTS = range(8770, 8780)
STAGING_ENV = "CARLEGID_STAGING"                 # scripts/dev/staging.py environment(): "1" in a staging copy's
GIT_IDENTITY = ("-c", "user.name=CarlEgid trial", "-c", "user.email=trial@localhost")


def parser(description: str, engine: bool = True) -> argparse.ArgumentParser:
    found = argparse.ArgumentParser(description=description)
    found.add_argument("--facts", type=Path, required=True, help="the JSON the runner reads back")
    if engine:
        found.add_argument("--engine", required=True, help="the trials' staging engine (8783)")
        found.add_argument("--model", default="qwen3.5:9b")
        found.add_argument("--work", type=Path, help="scratch folder (no hidden part)")
    return found


def finish_on_sigterm() -> None:
    """The runner's stop at a cap (SIGTERM) ends the wrapper like Ctrl+C: its `finally` still writes the facts."""
    from live_chat_guard import stop_on_sigterm
    stop_on_sigterm()


def check_engine(url: str) -> None:
    """Only a staging engine on this computer: never ports 8770-8779, never the live 8780 / 8781."""
    from live_chat_guard import live_engine_problem
    from urllib.parse import urlsplit

    port = urlsplit(url).port
    if port in FORBIDDEN_PORTS or live_engine_problem(url):
        raise SystemExit(f"{url}: the trials run only on their staging engine (8783-8785)")


def write_facts(path: Path, status: str, numbers: dict, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"status": status, "numbers": numbers, "text": text}, indent=1, default=str),
                    encoding="utf-8")


def client(url: str):
    from carlegid_cli.client import EngineClient
    return EngineClient(url, timeout=120.0)


def find_key(data: Any, key: str) -> Any:
    """The first value of `key` anywhere in a JSON answer (the engine's tool results nest it)."""
    if isinstance(data, dict):
        if key in data:
            return data[key]
        values = data.values()
    elif isinstance(data, list):
        values = data
    else:
        return None
    for value in values:
        found = find_key(value, key)
        if found is not None:
            return found
    return None


def staging_config(env: dict | None = None) -> Path | None:
    """The staging copy's configuration file (CARLEGID_CONFIG) when the environment is a staging copy's
    (CARLEGID_STAGING=1, set by run_all.py for the trials that need the engine); None otherwise, never the live one."""
    env = os.environ if env is None else env
    config = str(env.get("CARLEGID_CONFIG") or "")
    return Path(config) if config and env.get(STAGING_ENV) == "1" else None


def staging_data_dir(env: dict | None = None) -> Path | None:
    """paths.data_dir of the staging copy's configuration (None: not a staging copy, or unreadable)."""
    import yaml

    config = staging_config(env)
    if config is None:
        return None
    try:
        data = ((yaml.safe_load(config.read_text(encoding="utf-8")) or {}).get("paths") or {}).get("data_dir")
    except (OSError, ValueError, AttributeError):
        return None
    return Path(str(data)).expanduser() if data else None


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT_IDENTITY, *args], cwd=str(folder), capture_output=True, text=True,
                          check=True).stdout


def scratch_repo(folder: Path, files: dict[str, str]) -> Path:
    """A new git repository with these files committed (the folder must be new or empty: nothing is overwritten)."""
    if any(part.startswith(".") for part in folder.resolve().parts[1:]):
        raise SystemExit(f"{folder}: a hidden folder on the path makes every read ask a permission (T54)")
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} is not empty: the trial never writes over files")
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "trial: start")
    return folder


def wait_while_busy(busy: Callable[[], str], on_busy: Callable[[], None], on_free: Callable[[], None],
                    sleep: Callable[[float], None] = time.sleep, poll_s: float = 15.0) -> float:
    """When the GPU is busy: on_busy() (stop the work, a checkpoint first), wait, on_free() (resume it). Seconds."""
    reason = busy()
    if not reason:
        return 0.0
    started = time.monotonic()
    print(f"GPU busy ({reason}): pausing the work", flush=True)
    on_busy()
    while busy():
        sleep(poll_s)
    on_free()
    print("GPU free: the work goes on", flush=True)
    return time.monotonic() - started


SLUGIFY_FILES = {"textkit/__init__.py": "", "textkit/strings.py": "def normalize_spaces(text):\n"
                 "    return \" \".join(text.split())\n",
                 "tests/test_strings.py": "from textkit.strings import normalize_spaces\n\n\n"
                 "def test_normalize_spaces():\n    assert normalize_spaces(\"a  b\") == \"a b\"\n",
                 "README.md": "# textkit\n\nSmall text helpers.\n"}
