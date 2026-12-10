"""
The container's local settings (entrypoint.sh, at every start): settings.docker.yaml plus the choices of
scripts/install/server_install.sh, passed as environment variables.
  - first start: the file is written whole, and the choices recorded beside it (installer-choices.json);
  - later starts: only a choice that changed since the last start is written into the file, as text (the other lines
    and comments stay: engine/core/settings/local_edit.py), so `--lan` / `--no-lan` and a new port take effect while
    the rest of the file stays the owner's, edits of Settings included;
  - a file without the record (a volume from before the installer): today's choices become the record, the file
    stays as it is.

    CARLEGID_ENGINE_PORT, CARLEGID_INTERFACE_PORT, CARLEGID_ARTIFACTS_PORT    server ports (8780, 8781, 8782)
    CARLEGID_LAN_ACCESS     1 = other devices of the local network may connect (they sign in); 0 = this computer only
    CARLEGID_OLLAMA_URL     Ollama's address (http://127.0.0.1:11434)

    python seed_settings.py [TARGET]        TARGET: CARLEGID_LOCAL_CONFIG by default
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

TEMPLATE = Path(__file__).with_name("settings.docker.yaml")
ROOT = Path(__file__).resolve().parents[3]           # /opt/carlegid in the image
RECORD = "installer-choices.json"
MANAGED = ("server.engine_port", "server.interface_port", "server.artifacts_port", "server.lan_access",
           "ollama.base_url")
PORTS = {"engine_port": ("CARLEGID_ENGINE_PORT", 8780), "interface_port": ("CARLEGID_INTERFACE_PORT", 8781),
         "artifacts_port": ("CARLEGID_ARTIFACTS_PORT", 8782)}
FORBIDDEN_PORTS = range(8770, 8780)          # another program's on the owner's computer: never CarlEgid's
HEADER = ("# CarlEgid's local settings in the container, written at the first start from settings.docker.yaml and\n"
          "# the installer's choices (scripts/install/docker/seed_settings.py). Yours now: a later start changes only\n"
          "# an installer choice that changed (ports, LAN access, Ollama's address).\n")


class SeedError(ValueError):
    pass


def port(name: str, default: int, env: dict[str, str]) -> int:
    text = (env.get(name) or str(default)).strip()
    if not text.isdigit() or not 1024 <= int(text) <= 65535:
        raise SeedError(f"{name}={text!r}: a port number between 1024 and 65535")
    if int(text) in FORBIDDEN_PORTS:
        raise SeedError(f"{name}={text}: ports 8770-8779 are never CarlEgid's")
    return int(text)


def settings(env: dict[str, str]) -> dict:
    """The template with the environment's choices; SeedError for a value that is not valid."""
    data = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    server = {key: port(name, default, env) for key, (name, default) in PORTS.items()}
    if len(set(server.values())) != len(server):
        raise SeedError(f"the three ports must differ: {sorted(server.values())}")
    lan = (env.get("CARLEGID_LAN_ACCESS") or "0").strip().lower()
    if lan not in {"0", "1", "true", "false"}:
        raise SeedError(f"CARLEGID_LAN_ACCESS={lan!r}: 0 or 1")
    server["lan_access"] = lan in {"1", "true"}
    data["server"] = server
    url = (env.get("CARLEGID_OLLAMA_URL") or "").strip()
    if url:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.query or parts.fragment:
            raise SeedError(f"CARLEGID_OLLAMA_URL={url!r}: an http(s) address such as http://127.0.0.1:11434")
        data["ollama"]["base_url"] = url.rstrip("/")
    return data


def choices(env: dict[str, str]) -> dict[str, Any]:
    data = settings(env)
    return {key: data[key.split(".")[0]][key.split(".")[1]] for key in MANAGED}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_text(text, encoding="utf-8")
    partial.replace(path)


def seed(target: Path, env: dict[str, str]) -> list[str]:
    """
    Bring `target` to the environment's choices: the changed keys ("server.lan_access", ...), every key when the
    file was missing. SeedError for a bad value; ValueError when the file cannot be edited as text (it then stays).
    """
    wanted, record = choices(env), target.with_name(RECORD)
    if not target.exists():
        _write(target, HEADER + yaml.safe_dump(settings(env), sort_keys=False))
        _write(record, json.dumps(wanted, indent=1) + "\n")
        return list(MANAGED)
    try:
        last = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        last = None
    changed = [key for key in MANAGED if isinstance(last, dict) and last.get(key) != wanted[key]]
    if changed:
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from engine.core.settings.local_edit import edited_text
        text = edited_text(target.read_text(encoding="utf-8"), [(key.split("."), wanted[key]) for key in changed])
        _write(target, text)
    if last != wanted:
        _write(record, json.dumps(wanted, indent=1) + "\n")
    return changed


def main(argv: list[str]) -> int:
    target = Path(argv[0] if argv else os.environ.get("CARLEGID_LOCAL_CONFIG", "/var/lib/carlegid/settings.local.yaml"))
    try:
        changed = seed(target, dict(os.environ))
    except SeedError as error:
        print(f"seed_settings: {error}", file=sys.stderr)
        return 2
    except ValueError as error:                  # the owner's file has a shape the text editor refuses: kept as it is
        print(f"seed_settings: {target} kept as it is ({error}); set the installer's choices there by hand",
              file=sys.stderr)
        return 0
    if changed:
        print(f"seed_settings: {target}: {', '.join(changed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
