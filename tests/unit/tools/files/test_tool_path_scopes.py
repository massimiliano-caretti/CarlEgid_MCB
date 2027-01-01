"""open_path and open_project declare the paths they act on, so the user's folder rules apply to them."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.tools.framework.base import PATH_SCOPE_READ
from engine.tools.files.files import OpenPathTool
from engine.tools.code.project import OpenProjectTool


def context(tmp_path):
    return SimpleNamespace(code_root=tmp_path, project_root=None, workspace=tmp_path)


def test_open_path_declares_files_but_not_urls(tmp_path):
    tool = OpenPathTool()
    assert tool.path_scope == PATH_SCOPE_READ
    target = tmp_path / "report.pdf"
    assert tool.target_paths({"target": str(target)}, context(tmp_path)) == [target.resolve()]
    assert tool.target_paths({"target": "https://example.org/page"}, context(tmp_path)) == []
    home = tool.target_paths({"target": "~/Documents"}, context(tmp_path))
    assert home == [(Path.home() / "Documents").resolve()]


def test_open_project_declares_the_folder(tmp_path):
    tool = OpenProjectTool()
    assert tool.path_scope == PATH_SCOPE_READ
    assert tool.target_paths({"path": str(tmp_path)}, context(tmp_path)) == [tmp_path.resolve()]
