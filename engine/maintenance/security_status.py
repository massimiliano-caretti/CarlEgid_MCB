"""
SR26-38: one Security status for the owner (Settings > Security; GET /api/system/security). Each line reads the state
that already exists, never a secret value (paths and names of where a secret lives, never its content), and keeps
apart what is switched OFF, what this computer cannot do (UNAVAILABLE), what could not be read or has no current
evidence (UNKNOWN) and what was checked and found wrong (FAILED); OK only with evidence read now (the sandbox's from
its self-test, cached: stale after a change of its settings or after STALE_AFTER_S).

  sandbox       the effective self-test (engine/sandbox/core/self_test.py, SR26-22): configured, available, applied
  local_proof   the local owner proof's effective mode (engine/security/auth/local_proof.py, SEC-16b)
  seal          the credentials of data/secrets sealed at rest or not (engine/core/platform/secret_seal.py, SR26-07)
  backups       backup encryption and where its passphrase comes from (engine/maintenance/backup_crypto.py, SR26-08)
  disk          data/ on an encrypted volume (disk_encryption.py, SR26-09)
  private_files data/ and the local settings readable by others, with the fix's preview (private_files.py, SR26-10)
  signature     the release signature of the installed version (engine/app/release_signature.py, SEC-4b)
  web           the owner's WEB button (engine/core/platform/net_block.py)
  trap          the network trap behind it (engine/sandbox/network/trap.py)
  audit         the audit chain and its checkpoint outside data/ (audit_checkpoint.py, SR26-37)

  status(settings, database, proof=..., user_id=...)   {"lines": [{id, state, reason, data}], "counts", "checked_at"}
  background_checks(settings, database)                the self-test and the audit checkpoint: once at start in the
                                                       background, then daily (the "Security checks" system job)
Blocking (a few subprocesses, the chain read): always called in a thread. Nothing here is on a chat turn's path.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

OK, OFF, UNAVAILABLE, UNKNOWN, FAILED = "ok", "off", "unavailable", "unknown", "failed"
STATES = (OK, OFF, UNAVAILABLE, UNKNOWN, FAILED)
STALE_AFTER_S = 2 * 24 * 3600
ROOT = Path(__file__).resolve().parents[2]
SANDBOX_STATES = {"working": OK, "degraded": FAILED, "unsupported": UNAVAILABLE, "unknown": UNKNOWN, "off": OFF}


def line(name: str, state: str, reason: str = "", **data: Any) -> dict[str, Any]:
    return {"id": name, "state": state, "reason": reason, "data": data}


def sandbox_line(settings: Any) -> dict[str, Any]:
    from engine.sandbox.core import self_test
    from engine.sandbox.core.detection import bwrap_path, bwrap_works

    agent = settings.agent
    configured = {"profile": str(getattr(agent, "sandbox", "task")), "backend": str(getattr(agent, "sandbox_backend", "")),
                  "seccomp": bool(getattr(agent, "sandbox_seccomp", True))}
    available = {"bubblewrap": bool(bwrap_path()), "namespaces": bwrap_works()}
    result = self_test.cached(agent)
    if result is None:
        return line("sandbox", UNKNOWN, "not_run", configured=configured, available=available, result=None)
    old = time.time() - float(result.get("checked_at") or 0) > STALE_AFTER_S
    if result["stale"] or old:
        return line("sandbox", UNKNOWN, "stale", configured=configured, available=available, result=result)
    return line("sandbox", SANDBOX_STATES.get(result["state"], UNKNOWN), result.get("reason", ""),
                configured=configured, available=available, result=result)


def local_proof_line(settings: Any, proof: Any = None) -> dict[str, Any]:
    from engine.security.auth import local_proof

    mode = local_proof.mode_of(settings.server)
    required = bool(getattr(proof, "required", local_proof.is_required(settings.server)))
    if not required:
        return line("local_proof", OFF, "auto_off" if mode == "auto" else "off", mode=mode)
    if proof is not None and not proof.has_key:
        return line("local_proof", FAILED, "no_key", mode=mode)
    return line("local_proof", OK, "", mode=mode)


def _sealed_files(folder: Path) -> tuple[int, int]:
    """(sealed, in clear) files of data/secrets; only each file's first bytes are read, never shown."""
    from engine.core.platform.secret_seal import PREFIX

    sealed = plain = 0
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            with open(path, "rb") as handle:
                head = handle.read(len(PREFIX)).decode("utf-8", "replace")
        except OSError:
            continue
        sealed, plain = (sealed + 1, plain) if head == PREFIX else (sealed, plain + 1)
    return sealed, plain


def seal_line(settings: Any) -> dict[str, Any]:
    from engine.core.platform import secret_seal

    enabled = bool(getattr(settings.safety, "seal_secrets", False))
    key_exists = secret_seal.key_path().is_file()
    sealed, plain = _sealed_files(Path(settings.paths.data_dir) / "secrets")
    data = {"enabled": enabled, "key_path": str(secret_seal.key_path()), "key_exists": key_exists,
            "sealed_files": sealed, "plain_files": plain}
    if sealed and not key_exists:
        return line("seal", FAILED, "key_missing", **data)
    return line("seal", OK if enabled else OFF, "" if enabled else "off", **data)


def backup_line(settings: Any) -> dict[str, Any]:
    from engine.maintenance.backup_crypto import passphrase_from, passphrase_source

    backup = getattr(settings, "backup", None)
    data = {"enabled": bool(getattr(backup, "encrypt", False)), "source": passphrase_source(settings),
            "env_var": str(getattr(backup, "passphrase_env_var", "") or ""),
            "file": str(getattr(backup, "passphrase_file", "") or "")}
    if not data["enabled"]:
        return line("backups", OFF, "off", **data)
    if not passphrase_from(settings):
        return line("backups", FAILED, "no_passphrase", **data)
    return line("backups", OK, "", **data)


def disk_line(settings: Any) -> dict[str, Any]:
    from engine.maintenance import disk_encryption

    found = disk_encryption.state(Path(settings.paths.data_dir))
    state = {disk_encryption.ENCRYPTED: OK, disk_encryption.NOT_ENCRYPTED: OFF}.get(found["state"], UNKNOWN)
    return line("disk", state, found["reason"] or found["state"], method=found["method"], device=found["device"])


def private_paths(settings: Any) -> dict[str, Any]:
    """The arguments of private_files.scan / fix for this installation."""
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path

    configured = [settings.paths.database_file]
    try:
        configured.append(settings.paths.conversations_file)
    except Exception:  # noqa: BLE001 - the persons' layout not configured (a script): the main file only
        pass
    main = config_file()
    return {"data_dir": Path(settings.paths.data_dir), "local_settings": local_config_path(main),
            "config_dir": main.parent, "database_paths": configured}


def private_line(settings: Any) -> dict[str, Any]:
    from engine.maintenance import private_files

    found = private_files.scan(**private_paths(settings))
    if not found["supported"]:
        return line("private_files", UNAVAILABLE, "platform", **found)
    if found["changes"] or any(not item["fixable"] and item["kind"] != "entry" for item in found["open"]):
        return line("private_files", FAILED, "readable_by_others", **found)
    return line("private_files", OK, "covered" if found["entries_open"] else "", **found)


def signature_line(root: Path = ROOT) -> dict[str, Any]:
    from engine.app import release_signature

    if not release_signature.required(root):
        return line("signature", OFF, "not_configured")
    verdict = release_signature.verify(root, "HEAD")
    data = {"principal": verdict.get("principal", ""), "fingerprint": verdict.get("fingerprint", ""),
            "keys": len(verdict.get("keys") or [])}
    if verdict.get("verified"):
        return line("signature", OK, "verified", **data)
    if verdict.get("reason") == release_signature.ERROR:
        return line("signature", UNKNOWN, "error", **data)
    return line("signature", FAILED, str(verdict.get("reason") or "invalid"), **data)


def web_line(user_id: str | None) -> dict[str, Any]:
    from engine.core.platform import net_block

    blocked = net_block.blocked_for(user_id)
    return line("web", OK if blocked else OFF, "blocked" if blocked else "allowed", blocked=blocked,
                refused=net_block.refused_count())


def trap_line(user_id: str | None) -> dict[str, Any]:
    from engine.core.platform import net_block

    wired = getattr(net_block, "_trap", [None])[0] is not None
    if not wired:
        return line("trap", OFF, "not_wired", available=False, blocked=net_block.blocked_for(user_id))
    from engine.sandbox.network import trap

    available = trap.available()
    return line("trap", OK if available else UNAVAILABLE, "" if available else "no_namespaces", available=available,
                blocked=net_block.blocked_for(user_id))


def audit_line(database: Any) -> dict[str, Any]:
    if database is None:
        return line("audit", UNKNOWN, "no_database")
    from engine.maintenance import audit_checkpoint

    found = audit_checkpoint.check(database)
    reason = found["finding"] or ("problems" if found["problems"] else found.get("error", ""))
    return line("audit", found["state"], reason, lines=found["lines"], since=found["since"],
                unchained=found["unchained"], problems=found["problems"][:5], problem_count=len(found["problems"]),
                checkpoint=found["checkpoint"])


def _safe(name: str, build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    try:
        return build()
    except Exception as exc:  # noqa: BLE001 - one line that cannot be read never hides the others
        return line(name, UNKNOWN, f"error:{exc.__class__.__name__}")


def status(settings: Any, database: Any = None, proof: Any = None, user_id: str | None = None,
           root: Path = ROOT) -> dict[str, Any]:
    lines = [_safe("sandbox", lambda: sandbox_line(settings)),
             _safe("local_proof", lambda: local_proof_line(settings, proof)),
             _safe("seal", lambda: seal_line(settings)), _safe("backups", lambda: backup_line(settings)),
             _safe("disk", lambda: disk_line(settings)), _safe("private_files", lambda: private_line(settings)),
             _safe("signature", lambda: signature_line(root)), _safe("web", lambda: web_line(user_id)),
             _safe("trap", lambda: trap_line(user_id)), _safe("audit", lambda: audit_line(database))]
    counts = {state: sum(item["state"] == state for item in lines) for state in STATES}
    return {"lines": lines, "counts": counts, "checked_at": time.time()}


def background_checks(settings: Any, database: Any) -> dict[str, Any]:
    """The sandbox self-test and the audit checkpoint (safety.security_self_checks; off: nothing)."""
    if not getattr(getattr(settings, "safety", None), "security_self_checks", True):
        return {"skipped": True}
    from engine.sandbox.core import self_test

    done: dict[str, Any] = {"sandbox": self_test.run(settings.agent)["state"]}
    if database is not None:
        from engine.maintenance import audit_checkpoint

        done["audit"] = audit_checkpoint.check(database)["state"]
    return done


__all__ = ["FAILED", "OFF", "OK", "STATES", "UNAVAILABLE", "UNKNOWN", "background_checks", "private_paths", "status"]
