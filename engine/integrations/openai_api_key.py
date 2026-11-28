"""
The key of the OpenAI-compatible API (/v1: Codex, Continue, Cline...) lives in the secrets store, not in settings.yaml.

Where the key is read from (the first one set wins):
    1. the environment variable CARLEGID_OPENAI_API_KEY;
    2. the protected file data/secrets/openai_api_key (mode 600 / an owner-only ACL on Windows);
    3. integrations.openai_api.api_key of the configuration files (older installations, until moved).

migrate_api_key() runs once at start: a key the owner wrote in the configuration is copied to the protected file,
read back, and only then taken out of the configuration text. The value is never lost:
    - config/settings.local.yaml (the owner's own file): the old line stays, commented out, with a note;
    - config/settings.yaml (versioned, shared): the value is replaced by "" (it is in the protected file now), and a
      copy of the file as it was is kept in data/secrets (protected) before the change.
A key already in the protected file is never overwritten: when the configuration holds a different one, nothing is
moved and a warning says so (the protected file wins). Anything unexpected (a file that cannot be parsed line by
line, a write error) leaves the files as they are: the key keeps working from the configuration.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

KEY_FILE_NAME = "openai_api_key"
KEY_ENV_VAR = "CARLEGID_OPENAI_API_KEY"
MOVED_NOTE = "moved to data/secrets/openai_api_key (protected file); this commented line is the old value"


def key_store(settings):
    from engine.integrations.channels.base import SecretStore

    return SecretStore(Path(settings.paths.data_dir) / "secrets", KEY_FILE_NAME, KEY_ENV_VAR)


def configured_key(settings) -> str:
    """The key written in the configuration files (the older place)."""
    section = (getattr(settings, "integrations", None) or {}).get("openai_api") or {}
    return str(section.get("api_key") or "").strip()


def effective_api_key(settings) -> str:
    """The key the /v1 routes require ('' = none set: only local clients are accepted)."""
    try:
        stored = key_store(settings).token()
    except (AttributeError, TypeError):                 # settings stand-ins without paths (tests, tools)
        stored = ""
    return stored or configured_key(settings)


# --------------------------------------------------------------------------- migration

def _key_line(lines: list[str]) -> int | None:
    """Index of the api_key line under integrations: -> openai_api: (block YAML), None when not found."""
    path: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        found = re.match(r"([A-Za-z0-9_\-]+)\s*:(.*)$", stripped)
        if not found:
            continue
        while path and path[-1][0] >= indent:
            path.pop()
        name = found.group(1)
        if name == "api_key" and [p[1] for p in path] == ["integrations", "openai_api"]:
            return index
        path.append((indent, name))
    return None


def _value_of(line: str) -> str:
    """The scalar value of a `key: value  # comment` line (quotes removed)."""
    import yaml

    try:
        parsed = yaml.safe_load(line.strip())
    except yaml.YAMLError:
        return ""
    value = parsed.get("api_key") if isinstance(parsed, dict) else None
    return str(value).strip() if value is not None else ""


def _atomic_write(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    try:
        os.chmod(temporary, path.stat().st_mode & 0o777)
    except OSError:
        pass
    os.replace(temporary, path)


def _take_out(path: Path, key: str, local: bool, backup_dir: Path) -> bool:
    """Takes the key out of one configuration file (see the module docstring); True when the file was changed."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    lines = text.splitlines(keepends=True)
    index = _key_line(lines)
    if index is None or _value_of(lines[index]) != key:
        return False
    line = lines[index]
    indent = line[: len(line) - len(line.lstrip(" "))]
    ending = "\n" if line.endswith("\n") else ""
    if local:
        lines[index] = f"{indent}# {line.strip()}    # {MOVED_NOTE}{ending}"
    else:
        from engine.core.platform.os_support import protect_secret_file

        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"{path.name}.before-key-move"
        backup.write_text(text, encoding="utf-8")
        protect_secret_file(backup)
        lines[index] = f'{indent}api_key: ""    # {MOVED_NOTE.split(";")[0]}{ending}'
    _atomic_write(path, "".join(lines))
    return True


def migrate_api_key(settings, config_path: Path | None = None) -> str:
    """
    Moves a key found in the configuration files to the protected file (see the module docstring). Returns what
    happened: "none" (no key in the configuration), "moved", "kept" (the protected file already holds a different
    key: nothing changed), "already" (the same key is already stored; the configuration text is cleaned), "failed".
    """
    from engine.core.settings import DEFAULT_CONFIG_PATH, local_config_path

    key = configured_key(settings)
    if not key:
        return "none"
    store = key_store(settings)
    try:
        stored = store.path.read_text(encoding="utf-8").strip() if store.path.is_file() else ""
    except OSError:
        stored = ""
    if stored and stored != key:
        logger.warning("integrations.openai_api.api_key differs from the key in %s: the protected file is used, "
                       "the configuration is left as it is", store.path)
        return "kept"
    try:
        if not stored:
            store.save(key)
        if store.path.read_text(encoding="utf-8").strip() != key:
            raise OSError("the stored key does not read back")
    except (OSError, ValueError) as exc:
        logger.warning("The OpenAI API key was not moved to the secrets store: %s", exc)
        return "failed"
    config = Path(config_path or os.environ.get("CARLEGID_CONFIG", DEFAULT_CONFIG_PATH))
    backup_dir = store.path.parent
    changed = []
    for path, local in ((local_config_path(config), True), (config, False)):
        try:
            if path.is_file() and _take_out(path, key, local, backup_dir):
                changed.append(path.name)
        except OSError as exc:
            logger.warning("The old OpenAI API key line of %s was not changed: %s", path, exc)
    if changed:
        logger.info("OpenAI API key moved to %s (%s updated)", store.path, ", ".join(changed))
    return "already" if stored else "moved"
