"""
The Rust language pack: Cargo.toml crates and workspaces. The note says the crate / workspace, the edition, the
rust-version and the toolchain file; the pack's tools run Clippy, rustfmt --check and cargo check (offline) and
cargo-audit (online, with the user's OK).
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text, read_toml


def facts(root: Path) -> list[str]:
    data = read_toml(root / "Cargo.toml")
    package = data.get("package") or {}
    workspace = data.get("workspace") or {}
    parts = []
    if package:
        parts.append(f"crate {package.get('name', '')} {package.get('version', '')}".strip())
        if package.get("edition"):
            parts.append(f"edition {package['edition']}")
        if package.get("rust-version"):
            parts.append(f"rust-version {package['rust-version']}")
    if workspace:
        parts.append(f"workspace members {joined(workspace.get('members') or [], 8)}")
    for name in ("rust-toolchain.toml", "rust-toolchain"):
        if (root / name).exists():
            parts.append(f"toolchain file {name}" + (" (nightly)" if "nightly" in read_text(root / name) else ""))
    parts.append("Cargo.lock present" if (root / "Cargo.lock").exists() else "no Cargo.lock")
    found = ["; ".join(parts) + "."]
    deps = list((data.get("dependencies") or {}).keys())
    if deps:
        found.append(f"dependencies: {joined(deps, 10)}.")
    return found


RULES = (
    "No unwrap() / expect() on paths that can fail in library code (return Result); unsafe only with a SAFETY "
    "comment; cargo test (cargo test name for one test); new crates with cargo add only after the user's OK.",
)

SEARCH = SearchSpec("rust", "rust", ("doc.rust-lang.org", "docs.rs"), "crates.io")

PACK = make_pack("rust", "Rust", facts, RULES, search=SEARCH)
