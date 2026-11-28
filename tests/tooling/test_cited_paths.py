"""
The engine paths cited in the comments of the clients (interface/js, integrations) exist: the engine's modules move
(package splits), and a stale path sends the reader nowhere.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CITED = re.compile(r"engine/[A-Za-z0-9_/]+\.py")


def test_every_engine_path_cited_by_a_client_exists():
    tracked = subprocess.run(["git", "ls-files", "interface/js", "integrations"], cwd=ROOT, capture_output=True,
                             text=True, timeout=30).stdout.split("\n")
    missing = [f"{name}: {path}" for name in tracked if re.search(r"\.(js|kt|ts|py|md)$", name)
               for path in set(CITED.findall((ROOT / name).read_text(encoding="utf-8", errors="ignore")))
               if not (ROOT / path).exists()]
    assert missing == []
