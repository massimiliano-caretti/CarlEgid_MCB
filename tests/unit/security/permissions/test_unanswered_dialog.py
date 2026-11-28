"""
Live 2026-11-21 (FACE_TAG): writing the project's .gitignore asked the hidden-file dialog, nobody saw it, and after its
10 minutes the model was told "the user DENIED the permission". Project dotfiles such as .gitignore are not sensitive
(a hidden folder above them, .env and the secret names still are), and a dialog nobody answered is told as unanswered.
Later the same day an unanswered `pytest>=8` install was told "NOT approved ... unattended run" and asked twice more.
"""
from __future__ import annotations

from pathlib import Path

from engine.agents.loop.tools import UNANSWERED_INSTALL, UNANSWERED_PERMISSION
from engine.security.permissions import permission_manager
from engine.tools.files.files import is_sensitive_path
from tests.unit.security.permissions.test_nodelete_chat_runner import make_project, tool_results, two_turns
from tests.unit.agents.loop.test_tools_turns import tool_call


def test_project_dotfiles_are_not_sensitive_but_secrets_and_hidden_folders_are(tmp_path):
    project = tmp_path / "proj"
    for name in (".gitignore", ".editorconfig", ".pre-commit-config.yaml", "src/.gitkeep"):
        assert not is_sensitive_path(str(project / name)), name
    for name in (".env", ".npmrc", ".git/config", ".ssh/.gitignore", "secrets.txt", "id_rsa"):
        assert is_sensitive_path(str(project / name)), name
    assert is_sensitive_path(str(Path.home() / ".ssh" / "id_ed25519"))


def test_an_unanswered_dialog_is_not_told_as_a_refusal(services, tmp_path, monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.3)       # nobody answers the dialog
    project = make_project(tmp_path)
    turn_1 = [tool_call("write_file", path=".env", content="KEY=1\n"), {"message": {"content": "Asked."}, "done": True}]
    turn_2 = [tool_call("write_file", path=".gitignore", content=".venv/\n"), {"message": {"content": "Ok."}, "done": True}]
    first, second, requests_1, requests_2, _ = two_turns(services, project, turn_1, turn_2,
                                                         tools=("write_file", "read_file"))
    assert any(e["type"] == "permission_request" for e in first)
    results_1 = tool_results(requests_1)
    assert any(UNANSWERED_PERMISSION in text for text in results_1), results_1
    assert not any("DENIED" in text for text in results_1)
    assert not (project / ".env").exists()
    assert not any(e["type"] == "permission_request" for e in second)        # .gitignore: no dialog
    assert (project / ".gitignore").read_text() == ".venv/\n"


def test_an_unanswered_install_dialog_is_not_told_as_a_refusal(services, tmp_path, monkeypatch):
    monkeypatch.setattr(permission_manager, "PERMISSION_TIMEOUT_S", 0.3)       # nobody answers the dialog
    project = make_project(tmp_path)
    turn_1 = [tool_call("install_package", packages=["pytest>=8"]), {"message": {"content": "Asked."}, "done": True}]
    turn_2 = [{"message": {"content": "Ok."}, "done": True}]
    first, _, requests_1, _, _ = two_turns(services, project, turn_1, turn_2, tools=("install_package", "read_file"))
    assert any(e["type"] == "permission_request" for e in first)
    results_1 = tool_results(requests_1)
    assert any(UNANSWERED_INSTALL.format(packages="pip:pytest>=8") in text for text in results_1), results_1
    assert not any("was NOT approved" in text for text in results_1)
