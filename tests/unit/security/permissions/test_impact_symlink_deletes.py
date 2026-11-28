"""T14b (owner 2026-11-12): deleting a symbolic link is judged as deleting the link, never its target."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from engine.security.permissions.impact import python_impact, shell_impact


@pytest.fixture
def tree(tmp_path):
    project = tmp_path / "Documenti" / "progetto"
    project.mkdir(parents=True)
    (project / "a.txt").write_text("x")
    (tmp_path / "link").symlink_to(project, target_is_directory=True)
    (tmp_path / "file_link").symlink_to(project / "a.txt")
    return Path(os.path.realpath(tmp_path)), Path(os.path.realpath(project))


@pytest.mark.parametrize("command", ["rm link", "rm -f ./link", "unlink link", "rm -r link", "rmdir link"])
def test_an_unlink_of_a_link_deletes_the_link(tree, command):
    root, project = tree
    assert shell_impact(command, root).deletes == [root / "link"]


@pytest.mark.parametrize("command", ["rm -r link/", "rm -rf link/*", "shred file_link"])
def test_what_reaches_through_the_link_is_judged_on_the_target(tree, command):
    root, project = tree
    deletes = shell_impact(command, root).deletes
    assert deletes and all(path.is_relative_to(project) for path in deletes), deletes


def test_an_absolute_or_home_spelling_and_a_link_in_a_linked_folder(tree, monkeypatch):
    root, project = tree
    monkeypatch.setenv("HOME", str(root))
    assert shell_impact("rm ~/file_link", Path("/")).deletes == [root / "file_link"]
    assert shell_impact(f"rm {root}/link", Path("/")).deletes == [root / "link"]
    (project / "inner").symlink_to(project / "a.txt")
    assert shell_impact("rm link/inner", root).deletes == [project / "inner"]   # its folder resolved, its name kept


def test_a_plain_file_and_python_unlinks(tree):
    root, project = tree
    assert shell_impact("rm Documenti/progetto/a.txt", root).deletes == [project / "a.txt"]
    code = 'import os, shutil\nfrom pathlib import Path\nos.remove("link")\nPath("file_link").unlink()\nshutil.rmtree("link")\n'
    deletes = python_impact(code, root).deletes
    assert root / "link" in deletes and root / "file_link" in deletes and project in deletes   # rmtree: the target
