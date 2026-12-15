"""
Jump to the next edit (GRK-05): POST /api/editor/next-edit, engine/integrations/editor_next_edit.py.

  - a changed signature of the open file (unsaved text) is compared with the last commit: the incompatible callers
    are the targets, certain ones first, the open file's own calls read from its unsaved text, callers that already
    fit and test files never listed;
  - the baseline the editor sends wins over the commit; a folder without git compares with the file on disk;
  - a file outside the project folder is refused, a language without signatures gives nothing;
  - the route is owner only and announced in the capabilities (the extension asks only when it is offered).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.integrations.editor_next_edit import NextEditError, next_edit_targets

LOCAL = ("127.0.0.1", 50000)
GIT = shutil.which("git")

LIB = "def area(width, height):\n    return width * height\n\n\ndef double(x):\n    return 2 * x\n"
CHANGED = ("def area(width, height, depth):\n    return width * height * depth\n\n\ndef double(x):\n    return 2 * x\n\n\n"
           "TOTAL = area(1, 2)\n")


def project(root: Path, git: bool = True) -> Path:
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (root / "pkg" / "lib.py").write_text(LIB, encoding="utf-8")
    (root / "main.py").write_text("from pkg.lib import area\n\n\nprint(area(2, 3))\n", encoding="utf-8")
    (root / "fits.py").write_text("from pkg.lib import area\n\nprint(area(1, 2, 3))\n", encoding="utf-8")
    (root / "other.py").write_text("import ast\n\nast.parse('x')\nprint(double(2))\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_lib.py").write_text("from pkg.lib import area\n\nassert area(1, 2) == 2\n", encoding="utf-8")
    if git:
        for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                                       "commit", "-q", "-m", "start"]):
            subprocess.run([GIT, *args], cwd=root, check=True, capture_output=True)
    return root


@pytest.mark.skipif(GIT is None, reason="git not installed")
def test_the_incompatible_callers_of_an_unsaved_signature_change_are_the_targets(tmp_path):
    root = project(tmp_path / "proj")
    lib = root / "pkg" / "lib.py"
    result = next_edit_targets(str(root), str(lib), CHANGED)
    assert result["baseline"] == "commit"
    assert [c["symbol"] for c in result["changes"]] == ["area"] and result["changes"][0]["line"] == 1
    places = [(t["rel"], t["line"], t["certain"]) for t in result["targets"]]
    # the open file's own call (unsaved text) first, then the caller on disk; fits.py and the test file never
    assert places == [("pkg/lib.py", 9, True), ("main.py", 4, True)], places
    assert result["targets"][1]["path"] == str((root / "main.py").resolve())
    assert result["targets"][1]["text"] == "print(area(2, 3))"

    # saved (or auto-saved) change: still compared with the commit
    lib.write_text(CHANGED, encoding="utf-8")
    assert [t["rel"] for t in next_edit_targets(str(root), "pkg/lib.py", CHANGED)["targets"]] == ["pkg/lib.py", "main.py"]

    # the callers fixed: nothing left to jump to
    (root / "main.py").write_text("from pkg.lib import area\n\n\nprint(area(2, 3, 4))\n", encoding="utf-8")
    fixed = CHANGED.replace("area(1, 2)", "area(1, 2, 3)")
    assert next_edit_targets(str(root), str(lib), fixed)["targets"] == []

    # the signature put back: no change, no target
    back = next_edit_targets(str(root), str(lib), LIB)
    assert (back["changes"], back["targets"]) == ([], [])


@pytest.mark.skipif(GIT is None, reason="git not installed")
def test_the_baseline_sent_by_the_editor_wins_over_the_commit(tmp_path):
    root = project(tmp_path / "proj")
    lib = root / "pkg" / "lib.py"
    result = next_edit_targets(str(root), str(lib), CHANGED, before=CHANGED)
    assert result["baseline"] == "editor" and result["changes"] == [] and result["targets"] == []


def test_without_git_the_file_on_disk_is_the_baseline(tmp_path):
    root = project(tmp_path / "plain", git=False)
    result = next_edit_targets(str(root), str(root / "pkg" / "lib.py"), CHANGED)
    assert result["baseline"] == "disk"
    assert [t["rel"] for t in result["targets"]] == ["pkg/lib.py", "main.py"]


def test_refusals_and_files_without_signatures(tmp_path):
    root = project(tmp_path / "plain", git=False)
    outside = tmp_path / "elsewhere.py"
    outside.write_text(LIB, encoding="utf-8")
    with pytest.raises(NextEditError) as refused:
        next_edit_targets(str(root), str(outside), CHANGED)
    assert refused.value.status == 400
    with pytest.raises(NextEditError) as missing:
        next_edit_targets(str(tmp_path / "nope"), str(outside), CHANGED)
    assert missing.value.status == 404
    (root / "notes.md").write_text("area(1)\n", encoding="utf-8")
    assert next_edit_targets(str(root), str(root / "notes.md"), "x")["targets"] == []


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        yield client


def test_the_route_is_owner_only_and_announced(api, tmp_path):
    root = project(tmp_path / "plain", git=False)
    assert "next_edit" in api.get("/api/editor/capabilities").json()["features"]
    body = {"root": str(root), "path": str(root / "pkg" / "lib.py"), "text": CHANGED}
    answer = api.post("/api/editor/next-edit", json=body)
    assert answer.status_code == 200, answer.text
    assert [(t["rel"], t["line"]) for t in answer.json()["targets"]] == [("pkg/lib.py", 9), ("main.py", 4)]
    assert api.post("/api/editor/next-edit", json={**body, "path": str(tmp_path / "x.py")}).status_code == 400
    remote = TestClient(api.app, client=("192.168.1.50", 40000))
    assert remote.post("/api/editor/next-edit", json=body).status_code in (401, 403)
