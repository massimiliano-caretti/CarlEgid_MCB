"""
The local owner key (SEC-16b, engine/security/auth/local_proof.py): with server.local_owner_proof on, the engine
counts a request from this computer as its owner only when it carries "X-CarlEgid-Local-Proof: <key>", the key of
<data_dir>/run/local_owner.key that only this computer's user can read. The client sends it to an engine on the
loopback only, never to another host, and never prints it (the same rules as integrations/cli/carlegid_cli).

Where the file is: CARLEGID_LOCAL_KEY_FILE, else (with `engine_dir`) paths.data_dir of the engine folder's settings
(CARLEGID_CONFIG or config/settings.yaml, its settings.local.yaml or CARLEGID_LOCAL_CONFIG over it), else
<engine folder>/data. The file is read again only when it changes (one stat per request): a new key needs no restart.
"""

from __future__ import annotations

import os
from pathlib import Path

HEADER = "X-CarlEgid-Local-Proof"
KEY_FILE = Path("run") / "local_owner.key"
_KEY_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def _data_dir(engine_dir: Path) -> Path:
    settings = Path(os.environ.get("CARLEGID_CONFIG") or engine_dir / "config" / "settings.yaml")
    overlay = Path(os.environ.get("CARLEGID_LOCAL_CONFIG") or settings.with_name("settings.local.yaml"))
    value = "data"
    try:
        import yaml                      # available in the CarlEgid environment; optional here
        for path in (settings, overlay):
            try:
                paths = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("paths") or {}
            except (OSError, ValueError, AttributeError):
                continue
            value = str(paths.get("data_dir") or value)
    except Exception:                    # noqa: BLE001 - no PyYAML or an unreadable file: the default folder
        pass
    folder = Path(os.path.expanduser(value))
    return folder if folder.is_absolute() else (engine_dir / folder).resolve()


def key_file(engine_dir: Path | None) -> Path | None:
    override = os.environ.get("CARLEGID_LOCAL_KEY_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return _data_dir(engine_dir) / KEY_FILE if engine_dir is not None else None


def valid(text: str) -> bool:
    return 40 <= len(text) <= 128 and set(text) <= _KEY_CHARS


class LocalKey:
    """The key of one engine folder, read again only when its file changes (missing or invalid: None)."""

    def __init__(self, path: Path | None):
        self.path = path
        self._stamp: tuple | None = None
        self._key: str | None = None

    def current(self) -> str | None:
        if self.path is None:
            return None
        try:
            status = self.path.stat()
        except OSError:
            self._stamp, self._key = None, None
            return None
        stamp = (status.st_mtime_ns, status.st_size, status.st_ino)
        if stamp != self._stamp:
            try:
                text = self.path.read_text(encoding="ascii").strip()
            except (OSError, UnicodeDecodeError):
                text = ""
            self._stamp, self._key = stamp, (text if valid(text) else None)
        return self._key
