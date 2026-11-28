"""The editor's note is dropped when it shows another project (coding audit G10)."""

from types import SimpleNamespace

from engine.integrations.editor_context import same_project


def test_same_project(tmp_path):
    other, project = tmp_path / "other", tmp_path / "project"
    assert same_project(SimpleNamespace(workspace=str(project)), project)
    assert same_project(SimpleNamespace(workspace=str(project / "sub")), project)
    assert same_project(SimpleNamespace(workspace=str(tmp_path)), project)
    assert not same_project(SimpleNamespace(workspace=str(other)), project)
    assert same_project(SimpleNamespace(workspace=""), project) and same_project(SimpleNamespace(workspace="x"), None)
