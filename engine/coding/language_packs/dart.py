"""
The Dart / Flutter language pack: pubspec.yaml projects. The note says the package, the SDK constraint, Flutter and
the tests; the pack's tools run dart analyze / flutter analyze and dart format (check only).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import make_pack, read_text


def facts(root: Path) -> list[str]:
    text = read_text(root / "pubspec.yaml")
    name = re.search(r"^name:\s*(\S+)", text, re.MULTILINE)
    sdk = re.search(r"^\s*sdk:\s*['\"]?([^'\"\n]+)", text, re.MULTILINE)
    parts = [f"package {name.group(1)}" if name else "Dart code"]
    if sdk:
        parts.append(f"SDK {sdk.group(1).strip()}")
    if "flutter:" in text:
        parts.append("Flutter app" + (" (android / ios folders)" if (root / "android").is_dir() else ""))
    parts.append("pubspec.lock present" if (root / "pubspec.lock").exists() else "no pubspec.lock")
    if (root / "test").is_dir():
        parts.append("test/ folder")
    return ["; ".join(parts) + "."]


RULES = (
    "Sound null safety; small widgets, const where possible; dart test / flutter test for the tests; pub get "
    "downloads: only with the user's OK.",
)

SEARCH = SearchSpec("dart", "dart", ("dart.dev", "docs.flutter.dev"), "pub.dev")

PACK = make_pack("dart", "Dart / Flutter", facts, RULES, search=SEARCH)
