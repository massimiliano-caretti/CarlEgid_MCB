"""
The pieces of a delegation that come from the settings and the machine: which harness, which model alias, the
endpoint's base URL, where the harness's program is, its version, and whether the endpoint answers.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from engine.coding.harnesses.base import Harness
from engine.coding.harnesses.hermes import HermesHarness
from engine.coding.harnesses.opencode import OpenCodeHarness
from engine.coding.harnesses.pi import PiHarness

HARNESSES: dict[str, Harness] = {item.name: item for item in (PiHarness(), OpenCodeHarness(), HermesHarness())}
AUTO = "auto"
# User-level install folders searched after the PATH (the engine may start without the login shell's PATH)
USER_BINS = ("~/.npm-global/bin", "~/.local/bin")


# --------------------------------------------------------------------------- #
# Settings -> harness, model, endpoint
# --------------------------------------------------------------------------- #

def section(settings: Any) -> Any:
    return getattr(settings, "coding_harnesses", None)


def enabled(settings: Any) -> bool:
    return bool(getattr(section(settings), "enabled", False))


def pick(settings: Any, requested: str | None) -> Harness | None:
    """The harness of a call: its name, or the configured default for "auto" / nothing; None = unknown name."""
    name = (requested or AUTO).strip().lower()
    if name == AUTO:
        name = str(getattr(section(settings), "default", "") or "opencode").strip().lower()
    return HARNESSES.get(name)


def model_for(settings: Any, harness: Harness) -> str:
    models = dict(getattr(section(settings), "models", None) or {})
    return str(models.get(harness.name) or f"qwen3.8:27b-{harness.name}")


def own_base_url(settings: Any) -> str:
    server = getattr(settings, "server", None)
    host = str(getattr(server, "engine_host", "") or "127.0.0.1")
    host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    return f"http://{host}:{int(getattr(server, 'engine_port', 8780) or 8780)}/v1"


def base_url(settings: Any) -> str:
    """The configured endpoint, or CarlEgid's own /v1 (the raw local models, no CarlEgid prompt added)."""
    configured = str(getattr(section(settings), "base_url", "") or "").strip().rstrip("/")
    return configured or own_base_url(settings)


def uses_own_api(settings: Any) -> bool:
    return base_url(settings) == own_base_url(settings)


# --------------------------------------------------------------------------- #
# The machine: program, version, endpoint
# --------------------------------------------------------------------------- #

def binary_for(settings: Any, harness: Harness) -> str | None:
    """The harness's program: the configured path, else the PATH, else the user-level install folders."""
    configured = str((dict(getattr(section(settings), "binaries", None) or {})).get(harness.name) or "").strip()
    if configured:
        path = Path(os.path.expanduser(configured))
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    found = shutil.which(harness.program)
    if found:
        return found
    for folder in USER_BINS:
        candidate = Path(os.path.expanduser(folder)) / harness.program
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def version_of(binary: str, harness: Harness, timeout_s: float = 30) -> str:
    """The first line the program prints for its version ("" when it cannot tell)."""
    try:
        done = subprocess.run([binary, *harness.version_args], capture_output=True, text=True, timeout=timeout_s)
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = [line.strip() for line in (done.stdout + done.stderr).splitlines() if line.strip()]
    return lines[0][:120] if done.returncode == 0 and lines else ""


def endpoint_answers(url: str, key: str = "", timeout_s: float = 5) -> tuple[bool, str]:
    """(answers, detail) of GET <base>/models: any HTTP answer below 500 means the server is there."""
    request = urllib.request.Request(f"{url.rstrip('/')}/models", headers={"Content-Type": "application/json"})
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:       # noqa: S310 - a local URL
            return True, f"HTTP {response.status}"
    except urllib.error.HTTPError as error:
        return error.code < 500, f"HTTP {error.code}"
    except (OSError, ValueError) as error:
        return False, f"{type(error).__name__}: {error}"[:200]


def read_roots(binary: str) -> list[Path]:
    """
    The folders the program needs read-only inside the sandbox (the home is hidden there): its bin folder, the npm
    package tree it lives in, and for a launcher script the install folder it points into (Hermes' checkout).
    """
    real = Path(os.path.realpath(binary))
    roots = {Path(binary).parent, real.parent}
    for parent in real.parents:
        if parent.name in ("node_modules", "hermes-agent"):
            roots.add(parent)
            break
    try:
        head = real.read_bytes()[:4096].decode("utf-8", "replace") if real.stat().st_size < 65536 else ""
    except OSError:
        head = ""
    for word in head.replace('"', " ").replace("'", " ").split():
        if word.startswith("/") and "hermes-agent" in word:
            roots.add(Path(word[:word.index("hermes-agent") + len("hermes-agent")]))
    return sorted(root for root in roots if root.is_dir())
