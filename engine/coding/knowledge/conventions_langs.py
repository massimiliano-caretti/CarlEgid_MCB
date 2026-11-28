"""
The languages whose conventions are detected beyond Python and JS/TS, in the order of their measured share of the
owner's projects (2026-11-15, without virtual environments, hidden folders and copies: Java/Kotlin 46 files, Rust 13,
Go 12, C/C++ 10, C# 0; C# is kept for its wide use elsewhere).
detection.extract_conventions appends their lines; conventions_digest stamps the files they read.
"""

from __future__ import annotations

import logging
from pathlib import Path

from engine.coding.knowledge.conventions_common import Language
from engine.coding.knowledge.conventions_managed import CSHARP, JVM
from engine.coding.knowledge.conventions_native import CFAMILY, GO, RUST

logger = logging.getLogger(__name__)

LANGUAGES: tuple[Language, ...] = (JVM, RUST, GO, CFAMILY, CSHARP)


def other_conventions(root: Path, files: list[Path]) -> list[str]:
    """The convention lines of every language present in `files` (a failing detector is skipped, never raised)."""
    result: list[str] = []
    for language in LANGUAGES:
        if not any(path.suffix.lower() in language.suffixes for path in files):
            continue
        try:
            result += language.detect(root, files)
        except Exception as exc:                # one language's odd file never hides the others
            logger.debug("%s conventions not detected: %s", language.name, exc)
    return result


def other_sampled_files(root: Path, files: list[Path]) -> list[Path]:
    """The files those detectors read (samples and configuration files) for the digest stamp."""
    picked: list[Path] = []
    for language in LANGUAGES:
        if any(path.suffix.lower() in language.suffixes for path in files):
            picked += language.sampled(root, files)
    return picked
