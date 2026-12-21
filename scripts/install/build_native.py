"""
Builds carlegid_native, the optional native ports (docs/NATIVE.md; engine/core/ports.py), from native/carlegid_native/
into the per-user folder where the engine looks for it (engine/core/native_library.default_path(): normally
~/.local/share/carlegid/native/carlegid_native.abi3.so). Nothing is written into the repository or into a Python
environment: cargo's build folder is ~/.cache/carlegid/native-target.

    python scripts/install/build_native.py            # build (cargo build --release --locked) and install
    python scripts/install/build_native.py --check    # only say whether the installed library is current

Needs Rust's cargo (https://rustup.rs) and Python 3.12 or later (one stable-ABI library serves 3.12+). The crates are
the ones pinned in Cargo.lock (PyO3 0.30.1 and its build dependencies, MIT / Apache-2.0, about 3.2 MB of crates
downloaded once from crates.io; add --offline once they are cached). Linux only for now (the library is untested
elsewhere). Without it nothing changes: every port keeps its Python reference (the same results, slower), and a
running engine picks the library up at its next start. CARLEGID_REFERENCE_PORTS=1 forces the references even when
it is built.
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

from engine.core.native_library import (  # noqa: E402 (standard library only)
    API, CRATE, default_path, info_path, source_hash, status,
)

BUILT_NAME = "libcarlegid_native.so"


def target_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "carlegid" / "native-target"


def find_cargo() -> str | None:
    found = shutil.which("cargo")
    fallback = Path.home() / ".cargo" / "bin" / "cargo"
    return found or (str(fallback) if fallback.is_file() else None)


def build(offline: bool = False) -> tuple[Path | None, str]:
    """(the installed library, "") or (None, why not)."""
    if sys.platform != "linux":
        return None, "the native ports are built and tested on Linux only for now: the Python references stay"
    if sys.version_info < (3, 12):
        return None, "the native ports need Python 3.12 or later"
    cargo = find_cargo()
    if cargo is None:
        return None, "cargo is not installed (https://rustup.rs): the ports keep their Python references"
    command = [cargo, "build", "--release", "--locked", *(["--offline"] if offline else [])]
    env = {**os.environ, "CARGO_TARGET_DIR": str(target_dir()), "PYO3_PYTHON": sys.executable}
    done = subprocess.run(command, cwd=CRATE, env=env)
    if done.returncode != 0:
        return None, f"cargo build failed (exit code {done.returncode})"
    built = target_dir() / "release" / BUILT_NAME
    destination = default_path()
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".native-", delete=False) as part:
        part.write(built.read_bytes())
    os.chmod(part.name, 0o755)
    os.replace(part.name, destination)            # atomic: a running engine keeps the file it loaded
    info = {"api": API, "source_sha256": source_hash(), "python": sys.version.split()[0],
            "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "bytes": built.stat().st_size}
    info_path(destination).write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    probe = subprocess.run([sys.executable, "-c", "from engine.core.native_library import load; load()"], cwd=ROOT,
                           env={**os.environ, "CARLEGID_NATIVE_LIB": str(destination)}, capture_output=True, text=True)
    if probe.returncode != 0:
        return None, f"built, but it does not load: {probe.stderr.strip()[-500:]}"
    return destination, ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only report, build nothing")
    parser.add_argument("--offline", action="store_true", help="use only crates already in cargo's cache")
    options = parser.parse_args(argv)
    if options.check:
        print(json.dumps(status()))
        return 0
    library, why = build(options.offline)
    if library is None:
        print(f"carlegid_native not built: {why}")
        return 1
    print(f"carlegid_native built: {library}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
