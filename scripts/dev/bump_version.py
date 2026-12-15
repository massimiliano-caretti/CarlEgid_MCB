"""
Raise CarlEgid's version by one (engine/core/version.py) and write it where the interfaces read it at build time:

    python scripts/dev/bump_version.py          # G:001.0001 -> G:001.0002, VERSION and the baked copies
    python scripts/dev/bump_version.py --sync   # only rewrite the baked copies from VERSION

Both also write again the built-in skill carlegid-builder (scripts/dev/builder_skill.py, RG-13): each release carries
the builder's guide of its own API and MCP tools.

The VS Code extension carries the same number (the owner, 2026-11-08): its package.json "version" must be semver
(digits only), so G:AAA.BBBB is written there as AAA.BBBB.0 without leading zeros (G:001.0055 -> 1.55.0), and its
"displayName" says it in full ("CarlEgid G:001.0055"), the name its list of extensions shows.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.core import version  # noqa: E402

# the copies baked into the clients: each tells which CarlEgid it was built with
BAKED = {
    ROOT / "interface" / "js" / "version.js":
        '/** CarlEgid\'s version this interface was built with (scripts/dev/bump_version.py; compared with the '
        'engine\'s). */\nexport const CARLEGID_VERSION = "{v}";\n',
    ROOT / "integrations" / "vscode-carlegid" / "lib" / "carlegid_version.js":
        '/** CarlEgid\'s version this extension was built with (scripts/dev/bump_version.py). */\n"use strict";\n\n'
        'module.exports = {{ CARLEGID_VERSION: "{v}" }};\n',
}


EXTENSION_MANIFEST = ROOT / "integrations" / "vscode-carlegid" / "package.json"


def extension_version(text: str) -> str:
    """G:AAA.BBBB -> "AAA.BBBB.0" as semver numbers (G:001.0055 -> "1.55.0")."""
    found = re.fullmatch(r"G:(\d+)\.(\d+)", text.strip())
    if not found:
        raise ValueError(f"not a CarlEgid version: {text!r}")
    return f"{int(found.group(1))}.{int(found.group(2))}.0"


def sync_extension(text: str) -> bool:
    """The extension's manifest: its version and its shown name, edited in place (the rest of the file unchanged)."""
    if not EXTENSION_MANIFEST.is_file():
        return False
    old = EXTENSION_MANIFEST.read_text(encoding="utf-8")
    new = re.sub(r'^(  "version": )"[^"]*"', rf'\g<1>"{extension_version(text)}"', old, count=1, flags=re.M)
    new = re.sub(r'^(  "displayName": )"[^"]*"', rf'\g<1>"CarlEgid {text}"', new, count=1, flags=re.M)
    if new == old:
        return False
    EXTENSION_MANIFEST.write_text(new, encoding="utf-8")
    return True


def sync(text: str) -> list[Path]:
    written = [EXTENSION_MANIFEST] if sync_extension(text) else []
    for path, template in BAKED.items():
        if path.parent.is_dir():
            content = template.format(v=text)
            if not path.exists() or path.read_text() != content:
                path.write_text(content)
                written.append(path)
    return written


def regenerate_builder_skill() -> None:
    """The built-in skill carlegid-builder written again from docs/openapi.json and the tool catalogue."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import builder_skill

    builder_skill.main([])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--sync", action="store_true")
    args = parser.parse_args(argv)
    text = version.current()
    if not text:
        raise SystemExit(f"{version.FILE} is missing or malformed")
    if not args.sync:
        text = version.following(text)
        version.FILE.write_text(text + "\n")
    for path in sync(text):
        print("wrote", path.relative_to(ROOT))
    regenerate_builder_skill()
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
