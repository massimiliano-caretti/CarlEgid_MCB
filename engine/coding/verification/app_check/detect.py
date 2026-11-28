"""Which app a project has and how it starts (configured, Node, Python, a static page)."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.verification.app_check.common import (
    FRONTEND_SUFFIXES,
    NODE_SCRIPTS,
    PYTHON_APP_FILES,
    STATIC_DIRS,
    WEB_DEPENDENCIES,
)


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

@dataclass
class AppSpec:
    kind: str                       # configured | node | django | flask | fastapi | static
    command: str                    # shell command; "{port}" is replaced by the chosen port
    cwd: Path
    url: str = ""                   # "" = http://127.0.0.1:{port}/ ; may contain {port}
    ready_text: str = ""            # wait for this text in the output before polling the URL
    env: dict[str, str] = field(default_factory=dict)
    reason: str = ""                # not runnable here (e.g. dependencies not installed): why

    def resolved(self, port: int) -> tuple[str, str, dict[str, str]]:
        url = (self.url or "http://127.0.0.1:{port}/").replace("{port}", str(port))
        env = {"PORT": str(port), "BROWSER": "none", "NO_COLOR": "1", "FORCE_COLOR": "0", "PYTHONUNBUFFERED": "1",
               **self.env}
        return self.command.replace("{port}", str(port)), url, env


def _join(arguments: list[str]) -> str:
    """Shell command line of the platform (the {port} placeholder survives quoting)."""
    if os.name == "nt":
        return subprocess.list2cmdline(arguments)
    return " ".join(a if a == "{port}" else shlex.quote(a) for a in arguments)


def configured_app(root: Path) -> AppSpec | None:
    try:
        from engine.coding.workspace.project_hooks import HOOKS_FILE, _front_matter
        notes = root / HOOKS_FILE
        if not notes.is_file():
            return None
        front = _front_matter(notes.read_text(encoding="utf-8", errors="replace")[:20000])
    except Exception:
        return None
    section = front.get("verification") if isinstance(front, dict) else None
    app = section.get("app") if isinstance(section, dict) else None
    if not isinstance(app, dict) or not (app.get("command") or app.get("url")):
        return None
    return AppSpec("configured", str(app.get("command") or ""), root, url=str(app.get("url") or ""),
                   ready_text=str(app.get("ready_text") or ""))


def _node_app(root: Path) -> AppSpec | None:
    try:
        package = json.loads((root / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(package, dict):
        return None
    scripts = package.get("scripts") or {}
    dependencies = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
    script = next((name for name in NODE_SCRIPTS if isinstance(scripts.get(name), str)), None)
    if script is None or not any(name in dependencies for name in WEB_DEPENDENCIES):
        return None
    text = scripts[script]
    if (root / "pnpm-lock.yaml").exists():
        manager = "pnpm"
    elif (root / "yarn.lock").exists():
        manager = "yarn"
    elif (root / "bun.lockb").exists() or (root / "bun.lock").exists():
        manager = "bun"
    else:
        manager = "npm"
    extra: list[str] = []
    if re.search(r"\b(vite|astro|nuxi?|svelte-kit)\b", text):
        extra = ["--port", "{port}", "--host", "127.0.0.1"] + (["--strictPort"] if "vite" in text else [])
    elif re.search(r"\bnext\b", text):
        extra = ["-p", "{port}"]
    elif re.search(r"webpack(-dev-server)?\b.*\bserve|webpack-dev-server|\bng serve\b", text):
        extra = ["--port", "{port}"]
    arguments = [manager, "run", script] + ((["--"] if manager == "npm" else []) + extra if extra else [])
    spec = AppSpec("node", _join(arguments), root, url="http://localhost:{port}/")
    if not (root / "node_modules").is_dir():
        spec.reason = "the dependencies are not installed (node_modules is missing; CarlEgid never installs them)"
    elif not shutil.which(manager):
        spec.reason = f"{manager} is not installed"
    return spec


def _python_app(root: Path, python: str) -> AppSpec | None:
    manage = root / "manage.py"
    if manage.is_file() and "django" in manage.read_text(encoding="utf-8", errors="replace").lower():
        return AppSpec("django", _join([python, "manage.py", "runserver", "127.0.0.1:{port}", "--noreload"]), root)
    for name in PYTHON_APP_FILES:
        path = root / name
        if not path.is_file():
            continue
        try:
            source = path.read_text(encoding="utf-8", errors="replace")[:200_000]
        except OSError:
            continue
        module = ".".join(Path(name).with_suffix("").parts)
        module = module[:-len(".__init__")] if module.endswith(".__init__") else module
        cwd = root
        if module.startswith("src."):
            module, cwd = module[4:], root / "src"
        if re.search(r"^\s*(from\s+flask\s+import|import\s+flask)", source, re.MULTILINE) and "Flask(" in source:
            return AppSpec("flask", _join([python, "-m", "flask", "--app", module, "run", "--port", "{port}",
                                           "--host", "127.0.0.1"]), cwd)
        match = re.search(r"^(\w+)\s*(?::[^=]+)?=\s*FastAPI\(", source, re.MULTILINE)
        if match and re.search(r"fastapi", source):
            return AppSpec("fastapi", _join([python, "-m", "uvicorn", f"{module}:{match.group(1)}", "--port", "{port}",
                                             "--host", "127.0.0.1"]), cwd)
    return None


def _static_app(root: Path) -> AppSpec | None:
    for folder in STATIC_DIRS:
        directory = (root / folder).resolve()
        if (directory / "index.html").is_file():
            return AppSpec("static", _join([sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1",
                                            "--directory", str(directory)]), root)
    return None


def static_file_spec(page: Path) -> AppSpec:
    """One HTML file: its folder served by the Python web server, the page itself opened."""
    from urllib.parse import quote

    page = Path(page).resolve()
    # quoted: a space, "#", "?" or "{" in the file name would cut or break the URL (review 2026-10-29)
    return AppSpec("static", _join([sys.executable, "-m", "http.server", "{port}", "--bind", "127.0.0.1", "--directory",
                                    str(page.parent)]), page.parent, url="http://127.0.0.1:{port}/" + quote(page.name))


def detect_app(root: Path, python: str = "") -> AppSpec | None:
    """How to run the web app of the project (None: not a web project CarlEgid recognises)."""
    root = Path(root)
    python = python or sys.executable
    for finder in (configured_app, _node_app, lambda r: _python_app(r, python), _static_app):
        try:
            spec = finder(root)
        except OSError:
            spec = None
        if spec is not None:
            return spec
    return None


def is_frontend_file(relative: str) -> bool:
    path = Path(relative)
    if path.suffix.lower() in FRONTEND_SUFFIXES:
        return True
    return bool(set(p.lower() for p in path.parts[:-1]) & {"templates", "static", "public"})
