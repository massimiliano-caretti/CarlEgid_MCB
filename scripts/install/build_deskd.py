"""
Builds carlegid-deskd, the desktop agent's helper (docs/DESKD.md), from native/carlegid_deskd/ into the per-user
folder where the engine looks for it (engine/tools/desktop/deskd_client.default_path(): normally
~/.local/share/carlegid/deskd/carlegid-deskd). Nothing is written into the repository: cargo's build folder is
~/.cache/carlegid/deskd-target.

    python scripts/install/build_deskd.py            # build (cargo build --release --locked) and install
    python scripts/install/build_deskd.py --check    # only say whether the installed helper is current

Needs Rust's cargo (https://rustup.rs). The crates are the ones pinned in Cargo.lock (x11rb 0.14 and its pure-Rust
dependencies, MIT / Apache-2.0, about 4.2 MB of crates downloaded once from crates.io; add --offline once they are cached).
Without cargo nothing changes: the desktop tools keep today's path (xdotool), and the doctor says the helper is not
built. A build info file next to the binary records the source's hash, so the doctor can tell a helper built from an
older source.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.tools.desktop.deskd_build import CRATE, info_path, source_hash, status  # noqa: E402 (standard library only)
from engine.tools.desktop.deskd_client import BINARY_NAME as BINARY, default_path  # noqa: E402


def target_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "carlegid" / "deskd-target"


def find_cargo() -> str | None:
    found = shutil.which("cargo")
    fallback = Path.home() / ".cargo" / "bin" / "cargo"
    return found or (str(fallback) if fallback.is_file() else None)


def build(offline: bool = False) -> tuple[Path | None, str]:
    """(the installed binary, "") or (None, why not)."""
    if sys.platform != "linux":
        return None, "the desktop helper is for Linux (X11 / XWayland) only"
    cargo = find_cargo()
    if cargo is None:
        return None, "cargo is not installed (https://rustup.rs): the desktop tools keep today's path"
    command = [cargo, "build", "--release", "--locked", "--bin", BINARY, *(["--offline"] if offline else [])]
    env = {**os.environ, "CARGO_TARGET_DIR": str(target_dir())}
    done = subprocess.run(command, cwd=CRATE, env=env)
    if done.returncode != 0:
        return None, f"cargo build failed (exit code {done.returncode})"
    built = target_dir() / "release" / BINARY
    folder = default_path().parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".deskd-", delete=False) as part:
        part.write(built.read_bytes())
    os.chmod(part.name, 0o755)
    os.replace(part.name, folder / BINARY)                # atomic: a running helper keeps its old file
    version = subprocess.run([str(folder / BINARY), "--version"], capture_output=True, text=True, timeout=10)
    info = {"version": version.stdout.strip(), "source_sha256": source_hash(),
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "bytes": built.stat().st_size}
    info_path(folder / BINARY).write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    return folder / BINARY, ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only report, build nothing")
    parser.add_argument("--offline", action="store_true", help="use only crates already in cargo's cache")
    options = parser.parse_args(argv)
    if options.check:
        print(json.dumps(status()))
        return 0
    binary, why = build(options.offline)
    if binary is None:
        print(f"carlegid-deskd not built: {why}")
        return 1
    print(f"carlegid-deskd built: {binary}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
