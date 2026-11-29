"""
The doctor's security checks (2026-11-28, security review gap #10 and the exposure the competitors' advisories show):
what on this computer is reachable or readable in a way the owner may not know.

  ollama_exposure   Ollama has no password of its own: an `ollama serve` listening on every address (OLLAMA_HOST
                    0.0.0.0) lets anyone on the network run, pull, push or create models (the Ollama advisories of
                    2025-2026); WARN with the fix, OK when it listens on this computer only
  open_sign_up      LAN access on with remote sign-up and no invite code: anyone on the network can make an account
  secret_files      a file of <data>/secrets readable by other users of the computer (not 0600 / owner-only)
  backup_encryption the daily backups not encrypted: a copy of the chats and settings in clear (INFO)

Read-only, quick (no network): a check that cannot read (no psutil, another platform) says so as INFO.
"""

from __future__ import annotations

import stat
from pathlib import Path
from typing import Any

from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.maintenance.doctor import INFO, OK, WARN, check

OLLAMA_PORT = 11434


def ollama_exposure() -> dict:
    try:
        import psutil
        listening = [c for c in psutil.net_connections(kind="tcp")
                     if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == OLLAMA_PORT]
    except (ImportError, OSError, AttributeError) as exc:
        return check("ollama_exposure", "security", INFO, msg("Ollama on the network"),
                     msg("Not checked: {error}", error=str(exc)[:120]))
    if not listening:
        return check("ollama_exposure", "security", INFO, msg("Ollama on the network"),
                     msg("No Ollama server listens on port {port}", port=OLLAMA_PORT))
    exposed = [c for c in listening if c.laddr.ip in ("0.0.0.0", "::", "")]
    if exposed:
        return check("ollama_exposure", "security", WARN, msg("Ollama on the network"),
                     msg("Ollama listens on every address: anyone on your network can use, download or remove models "
                         "(Ollama has no password)."),
                     msg("Set OLLAMA_HOST=127.0.0.1 for the Ollama service and restart it"))
    return check("ollama_exposure", "security", OK, msg("Ollama on the network"),
                 msg("Ollama answers this computer only"))


def open_sign_up(services: SettingsView) -> dict:
    server = services.settings.server
    lan = bool(getattr(server, "lan_access", False))
    open_door = lan and bool(getattr(server, "remote_registration", True)) and not bool(
        getattr(server, "registration_invites", False))
    if open_door:
        return check("open_sign_up", "security", WARN, msg("Sign-up from the network"),
                     msg("Anyone on your network can create an account."),
                     msg("Turn on invite codes in Settings > Users and network"))
    return check("open_sign_up", "security", OK, msg("Sign-up from the network"),
                 msg("Closed or by invitation") if lan else msg("Network access is off"))


def secret_files(services: SettingsView) -> dict:
    folder = Path(services.settings.paths.data_dir) / "secrets"
    loose: list[str] = []
    try:
        for path in folder.iterdir() if folder.is_dir() else ():
            if path.is_file() and stat.S_IMODE(path.stat().st_mode) & 0o077:
                loose.append(path.name)
    except OSError as exc:
        return check("secret_files", "security", INFO, msg("Secret files"), msg("Not checked: {error}", error=str(exc)[:120]))
    if loose:
        return check("secret_files", "security", WARN, msg("Secret files"),
                     msg("Readable by other users of this computer: {names}", names=", ".join(sorted(loose)[:5])),
                     f"chmod 600 {folder}/*")
    return check("secret_files", "security", OK, msg("Secret files"), msg("Readable by you only"))


def backup_encryption(services: SettingsView) -> dict | None:
    backup: Any = getattr(services.settings, "backup", None)       # the daily backup of data/ always runs
    if backup is None:
        return None
    if getattr(backup, "encrypt", False):
        return check("backup_encryption", "security", OK, msg("Backups"), msg("Encrypted"))
    return check("backup_encryption", "security", INFO, msg("Backups"),
                 msg("Not encrypted: a copy of your chats and settings in clear"),
                 msg("Turn on backup encryption in Settings > Backup"))


def security_checks(services: SettingsView) -> list[dict]:
    found = [ollama_exposure(), open_sign_up(services), secret_files(services), backup_encryption(services)]
    return [item for item in found if item is not None]


__all__ = ["security_checks"]
