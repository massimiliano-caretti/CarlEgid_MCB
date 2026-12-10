"""
E003: the paths and commands the living documents cite exist in this revision (README, the reference pages of docs/,
eval/). A `module.attribute` reference counts when the module file exists. Dated reviews and generated snapshots
(docs/MAINTAINABILITY.md, "Generated on ... at G:...") describe their own revision and are not checked.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LIVING = ["README.md", "eval/README.md", "eval/REPRODUCE.md"] + [f"docs/{name}.md" for name in (
    "CLIENTS", "EXTENDING", "CONNECTORS", "OFF_FEATURES", "DEVELOPMENT_RULES", "TOOL_MODEL",
    "SCALE_OUT", "LLM_WIKI", "SDK_TOOLS", "QA", "BLUEPRINTS", "LOCAL_CERTIFICATE",
    "RELEASE_ARTIFACTS", "CLAIMS", "COMPARISONS", "DEPENDENCY_MAP")]
LOCAL_ONLY = {"config/settings.local.yaml"}          # the owner's own file, never versioned
CITED = re.compile(r"`((?:engine|scripts|bench|eval|requirements|config|interface|integrations|docs|tests)/[\w./-]+)`")
COMMAND = re.compile(r"python (?:-m pytest )?((?:scripts|bench|tests)/[\w/.-]+\.py)")


def exists(cited: str) -> bool:
    path = cited.rstrip("/").rstrip(".")
    if (ROOT / path).exists():
        return True
    module, _, attribute = path.rpartition(".")
    return bool(attribute) and "/" not in attribute and (ROOT / f"{module}.py").is_file()


@pytest.mark.parametrize("document", LIVING)
def test_every_cited_path_exists(document):
    text = (ROOT / document).read_text(encoding="utf-8")
    cited = set(CITED.findall(text)) | set(COMMAND.findall(text))
    missing = sorted(path for path in cited if path not in LOCAL_ONLY and "<" not in path and "*" not in path
                     and not exists(path))
    assert missing == [], f"{document} cites paths that do not exist: {missing}"
