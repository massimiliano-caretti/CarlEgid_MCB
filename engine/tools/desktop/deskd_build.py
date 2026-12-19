"""
Is carlegid-deskd (the desktop agent's helper, docs/DESKD.md) built here, and from today's source? Read by the doctor
(engine/maintenance/doctor_capabilities.py, only while desktop_agent is on) and written by
scripts/install/build_deskd.py, which builds it into the per-user folder (never into the repository).

  status()        {"built": False} or {"built": True, "path", "version", "protocol_ok", "current"}: current = built
                  from the source now in native/carlegid_deskd/ (the hash recorded at build time)
  source_hash()   SHA-256 over Cargo.toml, Cargo.lock and src/ (the same function for the build and the check)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from engine.tools.desktop.deskd_client import binary_path, default_path, protocol_ok, version_of

CRATE = Path(__file__).resolve().parents[3] / "native" / "carlegid_deskd"
INFO_NAME = "carlegid-deskd.build.json"


def info_path(binary: Path | None = None) -> Path:
    return (binary or default_path()).with_name(INFO_NAME)


def source_hash(crate: Path = CRATE) -> str:
    digest = hashlib.sha256()
    for path in [crate / "Cargo.toml", crate / "Cargo.lock", *sorted((crate / "src").rglob("*.rs"))]:
        if path.is_file():
            digest.update(str(path.relative_to(crate)).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def status() -> dict:
    binary = binary_path()
    if binary is None:
        return {"built": False, "path": str(default_path())}
    version = version_of(binary)
    try:
        info = json.loads(info_path(binary).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    current = not CRATE.is_dir() or info.get("source_sha256") == source_hash()
    return {"built": True, "path": str(binary), "version": version, "protocol_ok": protocol_ok(version),
            "current": current}
