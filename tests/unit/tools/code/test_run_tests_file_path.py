"""
run_tests given a test FILE as its folder (live 2026-11-17, FACE_TAG: path="tests/test_core.py" answered "folder does not
exist" twice, then the model gave up on run_tests): the file becomes the target, run from the project's folder.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.code import tests as test_tools


class Planned(Exception):
    pass


def _target_and_root(arguments, tmp_path, monkeypatch):
    seen = {}

    def chat_test_target(target, root, context):
        seen.update(target=target, root=root)
        raise Planned

    monkeypatch.setattr(test_tools, "chat_test_target", chat_test_target)
    monkeypatch.setattr("engine.coding.workspace.paths.resolve_code_path", lambda raw, ctx: tmp_path / raw)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        python_executable="python"))), workspace=tmp_path / "ws", code_root=tmp_path, project_root=tmp_path)
    with pytest.raises(Planned):
        asyncio.run(test_tools.RunTestsTool().run(arguments, context))
    return seen


def test_a_test_file_as_path_is_run_as_the_target_from_the_project(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_core.py").write_text("def test_x():\n    pass\n")
    seen = _target_and_root({"path": "tests/test_core.py"}, tmp_path, monkeypatch)
    assert seen == {"target": "tests/test_core.py", "root": tmp_path}
    seen = _target_and_root({"path": "tests/test_core.py::test_x"}, tmp_path, monkeypatch)
    assert seen["target"] == "tests/test_core.py::test_x" and seen["root"] == tmp_path


def test_a_folder_and_an_explicit_target_are_unchanged(tmp_path, monkeypatch):
    (tmp_path / "tests").mkdir()
    assert _target_and_root({"path": "tests"}, tmp_path, monkeypatch) == {"target": "", "root": tmp_path / "tests"}
    assert _target_and_root({"path": ".", "target": "tests"}, tmp_path, monkeypatch)["target"] == "tests"
