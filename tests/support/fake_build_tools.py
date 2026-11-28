"""
Synthetic project trees and fake build tools for the build/test adapter tests
(tests/unit/coding/verification/test_build_adapters*.py).
"""

from __future__ import annotations

import stat
import sys
from pathlib import Path


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def fake_tool(bin_dir: Path, name: str, body: str = "import sys\nsys.exit(0)\n") -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / name
    path.write_text(f"#!{sys.executable}\n{body}")
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return path
