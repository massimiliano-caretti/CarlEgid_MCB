"""
Conventions digest (engine/coding/knowledge/conventions_digest.py): the detector's bullets as a compact block for
projects whose notes document no conventions.

  - content on a Python + JavaScript sample project: linter configuration, indentation, quotes, naming, tests;
    within MAX_DIGEST_CHARS, without the volatile counts, deterministic;
  - the cache: a second call does not re-detect; a changed sampled file or linter configuration does, an unrelated
    file does not; the stamp names the sampled files and the configuration files only;
  - documents_conventions: headings and sentences that name conventions / code style;
  - no root, an empty project, a project with no detectable conventions: "";
  - the public facade (engine/coding/turn/project_knowledge.py) re-exports the helper the reviewer brief calls.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine.coding.knowledge import conventions_digest as cd
from engine.coding.knowledge.base import walk_sources
from tests.unit.agents.specialists.test_curated_memory_team import python_repo, write

JS_BODY = "".join(f"export const value{i} = (input) => {{\n  const text = 'item {i}';\n  return text + input;\n}};\n\n"
                  for i in range(12))


@pytest.fixture(autouse=True)
def fresh_cache():
    cd.clear_cache()
    yield
    cd.clear_cache()


def mixed_repo(tmp_path: Path) -> Path:
    """The Python sample repository of the knowledge tests plus a small JavaScript side."""
    root = python_repo(tmp_path / "mixed")
    write(root, "package.json", json.dumps({"name": "web", "devDependencies": {"jest": "29"},
                                            "prettier": {"semi": True, "singleQuote": True}}))
    write(root, "src/values.js", "import { join } from 'node:path';\nimport fs from 'node:fs';\n\n" + JS_BODY)
    write(root, "src/values.test.js", "import { value1 } from './values.js';\n\ntest('v', () => {\n"
                                      "  expect(value1('a')).toBe('item 1a');\n});\n")
    return root


# --------------------------------------------------------------------------- #
# Content
# --------------------------------------------------------------------------- #

def test_digest_of_a_python_and_javascript_project(tmp_path):
    root = mixed_repo(tmp_path)
    digest = cd.conventions_digest(root)
    lines = digest.splitlines()
    assert lines[0] == cd.DIGEST_TITLE and all(line.startswith("- ") for line in lines[1:])
    assert len(digest) <= cd.MAX_DIGEST_CHARS
    for expected in ("- Configured tools: ruff: line length 110; prettier: semi=True, singleQuote=True",
                     "- Python indentation: 4 spaces", "- Strings: double quotes",
                     "- Naming: snake_case functions, PascalCase classes", "- Type hints on functions",
                     "- Paths: pathlib.Path (not os.path)",
                     "- Error handling / output: custom exception classes, `raise ... from` chaining, logging module",
                     "- Tests: pytest functions in tests/ (test_*.py); uses fixtures, parametrize",
                     "- JS/TS indentation: 2 spaces"):
        assert expected in lines, expected
    # The counts that move with every edit are not in the block
    assert "%" not in digest and "in the sample" not in digest and "2 custom exception" not in digest
    # Deterministic: the same bytes from the cache and after a fresh detection
    assert cd.conventions_digest(root) == digest
    cd.clear_cache()
    assert cd.conventions_digest(root) == digest


def test_render_strips_counts_and_keeps_whole_bullets_within_the_limit():
    bullets = ["Strings: double quotes (93%)", "Data containers: @dataclass (3 in the sample)",
               "Error handling / output: 2 custom exception classes, logging module", "Type hints on functions (85%)"]
    rendered = cd.render_digest(bullets)
    assert rendered == (f"{cd.DIGEST_TITLE}\n- Strings: double quotes\n- Data containers: @dataclass\n"
                        "- Error handling / output: custom exception classes, logging module\n- Type hints on functions")
    # A bullet that would cross the limit is left out whole; the shorter ones after it still fit
    limit = len(cd.DIGEST_TITLE) + len("\n- Strings: double quotes") + len("\n- Type hints on functions")
    assert cd.render_digest(bullets, limit) == f"{cd.DIGEST_TITLE}\n- Strings: double quotes\n- Type hints on functions"
    assert cd.render_digest([]) == "" and cd.render_digest(["", "  "]) == ""


def test_no_root_empty_project_or_nothing_detected_gives_nothing(tmp_path):
    assert cd.conventions_digest(None) == ""
    empty = tmp_path / "empty"
    empty.mkdir()
    assert cd.conventions_digest(empty) == ""
    (empty / "notes.txt").write_text("not a source file\n", encoding="utf-8")
    assert cd.conventions_digest(empty) == ""
    assert cd.conventions_digest(tmp_path / "missing") == ""          # never raises


# --------------------------------------------------------------------------- #
# Cache and stamp
# --------------------------------------------------------------------------- #

def test_cache_recomputes_only_when_a_sampled_file_or_the_configuration_changes(tmp_path, monkeypatch):
    root = mixed_repo(tmp_path)
    detections = []
    real = cd.extract_conventions

    def counting(project, files=None):
        detections.append(project)
        return real(project, files)

    monkeypatch.setattr(cd, "extract_conventions", counting)
    first = cd.conventions_digest(root)
    assert cd.conventions_digest(root) == first and len(detections) == 1
    # An unrelated file (not a source, not a linter configuration): the stamp and the digest do not move
    write(root, "README.md", "# Demo\n\nMore words.\n")
    assert cd.conventions_digest(root) == first and len(detections) == 1
    # A sampled source changes: re-detected; the text stays the same (no counts in it)
    (root / "demo" / "alpha.py").write_text((root / "demo" / "alpha.py").read_text(encoding="utf-8")
                                            + '\n\ndef alpha_other(text: str) -> int:\n    """Other."""\n    return 1\n',
                                            encoding="utf-8")
    assert cd.conventions_digest(root) == first and len(detections) == 2
    # The linter configuration changes: re-detected and the digest follows it
    (root / "pyproject.toml").write_text((root / "pyproject.toml").read_text(encoding="utf-8").replace("110", "99"),
                                         encoding="utf-8")
    changed = cd.conventions_digest(root)
    assert len(detections) == 3 and "line length 99" in changed and "line length 110" not in changed


def test_stamp_covers_the_sampled_files_and_the_configuration_only(tmp_path):
    root = mixed_repo(tmp_path)
    files = walk_sources(root)
    sampled = {path.as_posix() for path in cd.sampled_files(root, files)}
    assert {"demo/core.py", "tests/test_core.py", "src/values.js", "pyproject.toml", "package.json"} <= sampled
    assert "README.md" not in sampled and "src/values.test.js" not in sampled      # JS tests are not sampled
    stamp = cd.content_stamp(root, files)
    assert stamp == cd.content_stamp(root, files)
    write(root, "README.md", "# Demo\n\nChanged.\n")
    assert cd.content_stamp(root, files) == stamp
    write(root, "demo/core.py", (root / "demo" / "core.py").read_text(encoding="utf-8") + "\n# tail\n")
    assert cd.content_stamp(root, files) != stamp


def test_cache_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(cd, "MAX_CACHED_PROJECTS", 2)
    roots = [python_repo(tmp_path / name) for name in ("a", "b", "c")]
    for root in roots:
        assert cd.conventions_digest(root)
    assert len(cd._cache) == 2 and str(roots[0]) not in cd._cache


# --------------------------------------------------------------------------- #
# Documented conventions, facade
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, documented", [
    ("# Project\n\n## Conventions\n- snake_case\n", True),
    ("Follow the code style of the surrounding file.\n", True),
    ("Style guide: PEP 8.\n", True),
    ("Our coding standards are in docs/.\n", True),
    ("Run pytest -q before declaring a fix done.\n", False),
    ("The conventional commits format applies.\n", False),       # "conventional" is not "conventions"
    ("", False),
])
def test_documents_conventions(text, documented):
    assert cd.documents_conventions(text) is documented


def test_facade_reexports_the_helpers():
    from engine.coding.turn import project_knowledge as pk

    assert pk.conventions_digest is cd.conventions_digest and pk.documents_conventions is cd.documents_conventions
