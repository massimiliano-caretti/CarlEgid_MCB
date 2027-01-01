"""The path errors of a coding turn, replayed."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from engine.coding.workspace import project_alias
from engine.coding.workspace.paths import new_path_problem, resolve_code_path
from engine.integrations.editor_context import EditorContext
from engine.tools.framework.path_nearby import nearby
from engine.tools.framework.shell_quoting import quote_known_paths

CHAT = "9c4d2e7f1a3b4c5d8e6f7a8b9c0d1e2f"


def _layout(tmp_path):
    home = tmp_path / "home"
    project = home / "SOME PROJECTS" / "DIGITAL_GARDEN" / "GARDEN_APP"
    (project / "tests").mkdir(parents=True)
    workspace = home / "SOME PROJECTS" / "CarlEgid_MCB" / "data" / "workspace" / CHAT
    workspace.mkdir(parents=True)
    desktop = home / "Desktop"
    desktop.mkdir()
    (desktop / " SOME PROJECTS").symlink_to(home / "SOME PROJECTS")      # a link whose name begins with a space
    context = SimpleNamespace(project_root=project, workspace=workspace, code_root=project, conversation_id=CHAT)
    return home, project, workspace, context


def test_a_path_that_lost_its_leading_slash_is_absolute():
    context = SimpleNamespace(code_root=Path("/nonexistent-project"))
    home = Path.home()
    raw = str(home)[1:] + "/x/y.py"                              # "home/<user>/x/y.py"
    assert project_alias.absolute(raw, context) == "/" + raw
    assert new_path_problem(raw, SimpleNamespace(project_root=None, conversation_id="", code_root=Path("/p"))) == ""
    assert resolve_code_path(raw, context) == Path("/" + raw).resolve()       # never under the project as home/...
    assert project_alias.absolute("tests/test_x.py", context) == "tests/test_x.py"


def test_braces_and_globs_stay_outside_the_quotes(tmp_path):
    folder = tmp_path / "SOME PROJECTS"
    folder.mkdir()
    line, _ = quote_known_paths(f"mkdir -p {folder}/GARDEN_APP/{{tests,core,detector}}", [folder])
    subprocess.run(["bash", "-c", line], check=True)
    assert sorted(p.name for p in (folder / "GARDEN_APP").iterdir()) == ["core", "detector", "tests"]
    (folder / "a.py").write_text("")
    (folder / "b.py").write_text("")
    target = tmp_path / "out"
    target.mkdir()
    line, _ = quote_known_paths(f"cp {folder}/*.py {target}/", [folder])
    subprocess.run(["bash", "-c", line], check=True)
    assert sorted(p.name for p in target.iterdir()) == ["a.py", "b.py"]
    unchanged, quoted = quote_known_paths('ls ~/"SOME PROJECTS"', [folder])
    assert unchanged == 'ls ~/"SOME PROJECTS"' and quoted == []


def test_the_invented_desktop_path_finds_the_project(tmp_path):
    home, project, _, _ = _layout(tmp_path)
    invented = home / "Desktop" / "SOME PROJECTS" / "DIGITAL_GARDEN" / "GARDEN_APP"   # the space dropped
    assert nearby(invented) == project.resolve()
    assert nearby(home / "Desktop" / "x" / "GARDEN_APP" / "tests", project) == (project / "tests").resolve()


def test_the_editor_names_the_project_by_its_real_path(tmp_path):
    home, project, _, _ = _layout(tmp_path)
    linked = home / "Desktop" / " SOME PROJECTS" / "DIGITAL_GARDEN" / "GARDEN_APP"
    text = EditorContext(workspace=str(linked), file=f"{linked}/tests/test_core_engine.py").describe()
    assert f"Project open in the editor: {project.resolve()}" in text and "Desktop" not in text
