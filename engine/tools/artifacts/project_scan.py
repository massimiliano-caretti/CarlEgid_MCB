"""
The project map's scan (the projectmap AppliCE kind, kinds/projectmap.py): a folder of this computer read by code,
its Python and JavaScript / TypeScript files, their imports between them, the packages they use and the entry points.
Nothing is guessed by a model; the map shows what the files say.

  refusal(root, context)   why this turn may not read that folder ("" when it may): a network user's turn or a chat
                           without computer access, a remote workspace, a hidden or secret-looking folder, or a
                           permission rule of the user that denies or asks for reads there (the rules of the file
                           tools, engine/security/permissions/path_rules.py; a dialog cannot be shown from here)
  folder_of(text, context) the folder a projectmap.md names ('~' and paths relative to the chat's project)
  scan(root, allowed)      the map's data (projectmap.json, kinds/projectmap_data.py documents it): the files found
                           by the indexer's walker (git ls-files, else a walk that skips .git, node_modules, virtual
                           environments, caches and build outputs), at most MAX_FILES (the shallowest first); a file
                           over MAX_READ_BYTES is shown but its imports are not read; a file `allowed(path)` refuses
                           (a rule, a secret-looking name) is left out; every file left out is counted, by reason.
                           A file read carries its first lines ("h", preview()): at most PREVIEW_LINES lines of
                           PREVIEW_LINE_CHARS, with the secret scanner's high-confidence secrets masked
                           (engine/coding/verification/security/secret_scan.redact_secrets), never for an env file or
                           a file with NUL bytes, and no more once the map carries PREVIEW_BUDGET characters of them
"""

from __future__ import annotations

import json
import os
import re
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from engine.core.service_views import PermissionsSandbox
from engine.tools.artifacts.project_imports import (Resolver, about, is_script, is_std, js_imports,
                                                    python_imports)

MAX_FILES = 1500
MAX_LISTED = 40_000                  # what the walker may list before the language filter
MAX_READ_BYTES = 400_000
MAX_SECONDS = 25.0
PREVIEW_LINES, PREVIEW_LINE_CHARS, PREVIEW_CHARS = 12, 160, 1000
PREVIEW_WINDOW = 20_000                   # characters the secret scanner reads to mask the first lines
PREVIEW_BUDGET = 200_000                  # characters of first lines in one map (its page stays light)
LANGUAGES = {".py": "python", ".js": "js", ".mjs": "js", ".cjs": "js", ".jsx": "js", ".ts": "ts", ".tsx": "ts",
             ".mts": "ts", ".cts": "ts"}
VENV_MARKER = "pyvenv.cfg"
_SCRIPT_SRC = re.compile(r"""<script[^>]+\bsrc\s*=\s*["']([^"':]+)["']""", re.I)
_SETUP_SCRIPT = re.compile(r"""['"]?[\w.-]+\s*=\s*([\w.]+)\s*:\s*\w+""")


class Refused(Exception):
    """The folder may not be read in this turn (the message is for the model, plain English)."""


# ----- where, and whether it may be read ----------------------------------------------------------------------------

def folder_of(text: str, context: Any) -> Path:
    raw = os.path.expanduser(str(text or "").strip().strip("'\"`"))
    if os.path.isabs(raw):
        return Path(os.path.abspath(raw))
    base = getattr(context, "code_root", None)
    path = Path(raw) if base is None else Path(base) / raw
    return Path(os.path.abspath(path))


def _rules(context: Any) -> list:
    services: PermissionsSandbox | None = getattr(context, "services", None)
    store = getattr(services, "path_rules", None)
    if store is None:
        return []
    try:
        return store.rules_for(context)
    except Exception as error:                     # fails closed: a deny rule that cannot be read still holds
        raise Refused("the user's permission rules could not be read, so the folder cannot be checked against "
                      "them: nothing was read") from error


def refusal(root: Path, context: Any) -> str:
    from engine.security.permissions.path_rules import ACTION_ALLOW, match_rule
    from engine.tools.files.files import is_sensitive_path
    from engine.tools.framework.base import PATH_SCOPE_READ

    if getattr(context, "restricted", False) or not getattr(context, "computer_access", True):
        return ("a project map reads the files of this computer: only the owner's chats with computer access may "
                "make one")
    if getattr(context, "remote", None) is not None:
        return "a project map reads folders of this computer, not of the chat's remote workspace"
    if is_sensitive_path(str(root)):
        return f"{root} is a hidden or secret-looking folder: it is never mapped"
    if not root.is_dir():
        return f"{root} is not a folder on this computer: give the project's folder ('folder: ~/code/my_app')"
    try:
        rules = _rules(context)
    except Refused as error:
        return str(error)
    decision = match_rule(rules, PATH_SCOPE_READ, Path(os.path.realpath(root)), getattr(context, "project_root", None))
    if decision is not None and decision.action != ACTION_ALLOW:
        return (f"a permission rule of the user ({decision.action} {decision.rule.scope} '{decision.rule.path}') covers "
                f"{root}: the map would read it without asking. Do not retry; the user may change the rule in Settings")
    return ""


def allowed_by(root: Path, context: Any) -> Callable[[str], bool]:
    """allowed(relative path): not secret-looking below the folder, and no rule that denies or asks for it."""
    from engine.security.permissions.path_rules import ACTION_ALLOW, match_rule
    from engine.tools.files.files import is_sensitive_in_folder
    from engine.tools.framework.base import PATH_SCOPE_READ

    rules = _rules(context)
    project = getattr(context, "project_root", None)

    def allowed(relative: str) -> bool:
        path = root / relative
        if is_sensitive_in_folder(path, root):
            return False
        if not rules:
            return True
        decision = match_rule(rules, PATH_SCOPE_READ, Path(os.path.realpath(path)), project)
        return decision is None or decision.action == ACTION_ALLOW
    return allowed


# ----- the scan -----------------------------------------------------------------------------------------------------

def _shown_root(root: Path) -> str:
    """The folder as the page shows it: under the home folder as '~/...' (a shared map does not show the account)."""
    home = Path.home()
    try:
        return "~/" + root.relative_to(home).as_posix() if root != home else "~"
    except ValueError:
        return root.as_posix()


def _in_venv(root: Path, relative: str, seen: dict[str, bool]) -> bool:
    parts = PurePosixPath(relative).parts[:-1]
    for size in range(1, len(parts) + 1):
        folder = "/".join(parts[:size])
        if folder not in seen:
            seen[folder] = (root / folder / VENV_MARKER).is_file()
        if seen[folder]:
            return True
    return False


def _listed(root: Path) -> tuple[list[str], bool]:
    from engine.coding.repo_index.walker import list_source_files

    found, truncated = list_source_files(root, MAX_LISTED)
    return [path for path in found if PurePosixPath(path).suffix.lower() in LANGUAGES], truncated


def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", errors="replace")


def preview(text: str, relative: str) -> str:
    """A file's first lines for the map's details panel (module doc); "" for an env file or a binary one."""
    from engine.coding.verification.security.secret_scan import is_env_file, redact_secrets

    if not text or "\x00" in text[:4096] or is_env_file(relative):
        return ""
    window = "\n".join(text.splitlines()[:PREVIEW_LINES * 4])[:PREVIEW_WINDOW]
    masked, _ = redact_secrets(window)          # whole lines first: a key past a line's cut or over lines is caught
    lines = [line.rstrip()[:PREVIEW_LINE_CHARS] for line in masked.splitlines()[:PREVIEW_LINES]]
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)[:PREVIEW_CHARS]


def _package_entries(root: Path, folder: str, resolver: Resolver) -> set[str]:
    """The files a package.json names as its main, module, bin or exports (folder: where it is)."""
    try:
        data = json.loads(_read(root / folder / "package.json"))
    except (OSError, ValueError):
        return set()
    if not isinstance(data, dict):
        return set()
    named = [data.get("main"), data.get("module"), data.get("exports") if isinstance(data.get("exports"), str) else None]
    named += list(data["bin"].values()) if isinstance(data.get("bin"), dict) else [data.get("bin")]
    anchor = f"{folder}/package.json" if folder else "package.json"
    return {hit for item in named if isinstance(item, str) for hit in [resolver.js(anchor, "./" + item.lstrip("./"))[0]]
            if hit}


def _python_entries(root: Path, resolver: Resolver) -> set[str]:
    """The modules pyproject.toml ([project.scripts]) or setup.cfg / setup.py console scripts name."""
    targets: list[str] = []
    try:
        project = tomllib.loads(_read(root / "pyproject.toml"))
        scripts = (project.get("project") or {}).get("scripts") or {}
        targets += [str(value).split(":")[0] for value in scripts.values()]
        poetry = ((project.get("tool") or {}).get("poetry") or {}).get("scripts") or {}
        targets += [str(value).split(":")[0] for value in poetry.values()]
    except (OSError, ValueError, AttributeError):
        pass
    for name in ("setup.cfg", "setup.py"):
        try:
            text = _read(root / name)
        except OSError:
            continue
        if "console_scripts" in text:
            targets += _SETUP_SCRIPT.findall(text.split("console_scripts", 1)[1][:4000])
    return {hit for target in targets for hit in [resolver.modules.get(target.strip())] if hit}


def _html_entries(root: Path, resolver: Resolver) -> set[str]:
    try:
        text = _read(root / "index.html")[:200_000]
    except OSError:
        return set()
    return {hit for src in _SCRIPT_SRC.findall(text) for hit in [resolver.js("index.html", "./" + src.lstrip("./"))[0]]
            if hit}


def scan(root: Path, allowed: Callable[[str], bool], excluded: tuple[str, ...] = ()) -> dict:
    """The map's data (module doc); `excluded`: folders the source asks to leave out (a prefix of the path)."""
    started = time.monotonic()
    listed, truncated = _listed(root)
    left = {"cap": 0, "big": 0, "rules": 0, "excluded": 0, "unread": 0, "time": 0, "venv": 0}
    venvs: dict[str, bool] = {}
    paths: list[str] = []
    for path in sorted(listed, key=lambda item: (item.count("/"), item)):
        if any(path == item or path.startswith(item.rstrip("/") + "/") for item in excluded):
            left["excluded"] += 1
        elif _in_venv(root, path, venvs):
            left["venv"] += 1
        elif not allowed(path):
            left["rules"] += 1
        elif len(paths) >= MAX_FILES:
            left["cap"] += 1
        else:
            paths.append(path)
    paths.sort()
    resolver = Resolver(paths)
    index = {path: number for number, path in enumerate(paths)}
    files: list[dict] = []
    budget = PREVIEW_BUDGET
    for path in paths:
        language = LANGUAGES[PurePosixPath(path).suffix.lower()]
        item: dict[str, Any] = {"p": path, "l": language, "s": 0, "n": 0, "i": [], "x": [], "d": [], "e": 0, "a": ""}
        files.append(item)
        if time.monotonic() - started > MAX_SECONDS:
            left["time"] += 1
            continue
        try:
            size = (root / path).stat().st_size
            item["s"] = size
            if size > MAX_READ_BYTES:
                left["big"] += 1
                continue
            text = _read(root / path)
        except OSError:
            left["unread"] += 1
            continue
        item["n"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
        item["a"] = about(text, "python" if language == "python" else "js")
        head = preview(text, path) if budget > 0 else ""
        if head:
            item["h"] = head
            budget -= len(head)
        internal: list[str] = []
        outside: list[str] = []
        if language == "python":
            item["e"] = int(is_script(path, text))
            for module, level, names in python_imports(text):
                hits, names_out = resolver.python(path, module, level, names)
                internal += hits
                outside += names_out
        else:
            for specifier in js_imports(text):
                hit, package = resolver.js(path, specifier)
                internal += [hit] if hit else []
                outside += [package] if package else []
        item["i"] = sorted({index[hit] for hit in internal if hit in index})
        outside = sorted(set(outside))
        item["d"] = [name for name in outside if is_std(name, "python" if language == "python" else "js")]
        item["x"] = [name for name in outside if name not in item["d"]]
    entries = _python_entries(root, resolver) | _html_entries(root, resolver)
    folders = {""} | {str(parent) for path in paths for parent in PurePosixPath(path).parents}
    for folder in sorted(folder for folder in folders if folder != "."):
        if (root / folder / "package.json").is_file():
            entries |= _package_entries(root, folder, resolver)
    for path in entries:
        files[index[path]]["e"] = 1
    left["cap"] += 1 if truncated else 0
    return {"version": 1, "root": _shown_root(root), "name": root.name or str(root),
            "scanned": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "files": files,
            "left": {key: value for key, value in left.items() if value}}


__all__ = ["MAX_FILES", "Refused", "allowed_by", "folder_of", "refusal", "scan"]
