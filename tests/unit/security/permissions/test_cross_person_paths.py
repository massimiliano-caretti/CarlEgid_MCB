"""
F152: no tool writes a legacy profile folder kept under the data folder (Synthetic_Person/<user>/<profile>). It is
refused through every way of naming it: an absolute path, a relative one climbing out of the working folder, a nested
subfolder and a link placed in the working folder; by the file tools (engine/coding/workspace/protected_paths.py) and
by the coding turn's write scope, in `ask` mode too (engine/security/permissions/write_scope.py). A folder outside the
data folder is not CarlEgid's: no settings section names one any more.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from engine.coding.workspace.protected_paths import write_problem
from tests.unit.security.permissions.test_path_rules import context_for


@pytest.fixture()
def setup(services, tmp_path):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    data_dir = Path(services.settings.paths.data_dir).resolve()
    inside = data_dir / "Synthetic_Person" / "Owner_1234abcd" / "Profile_Test_2026-10-27"
    (inside / "mind").mkdir(parents=True)
    conversation = services.conversations.create_conversation()
    services.permissions.set_full_access(conversation["id"], True)      # "approve all" opens nothing of it
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    context.workspace.mkdir(parents=True, exist_ok=True)
    return context, inside


def _names(context, folder: Path) -> dict[str, str]:
    """Every way of naming the profile file from the working folder (the link is created here)."""
    link = context.workspace / f"link_{folder.name}"
    if not link.exists():
        link.symlink_to(folder, target_is_directory=True)
    relative = os.path.relpath(folder / "person.json", context.workspace)
    return {"absolute": str(folder / "person.json"), "relative": relative,
            "nested": str(folder / "mind" / "deep" / "store.sqlite3"), "link": str(link / "person.json")}


def test_every_way_of_naming_the_profile_folder_is_refused_by_the_file_tools(setup):
    context, inside = setup
    write_file = context.services.tools.get("write_file")
    for way, path in _names(context, inside).items():
        target = Path(path) if os.path.isabs(path) else context.workspace / path
        assert write_problem(target, context), way
        result = asyncio.run(write_file.run({"path": path, "content": "{}"}, context))
        assert not result.ok and "CarlEgid's own" in result.output, (way, result.output)
    assert not (inside / "person.json").exists() and not (inside / "mind" / "deep").exists()


def test_the_working_folder_stays_writable(setup):
    context, _inside = setup
    assert write_problem(context.workspace / "outputs" / "note.md", context) is None


def test_the_coding_write_scope_refuses_the_profile_folder_even_in_ask_mode(setup, tmp_path):
    from engine.security.permissions.write_scope import refusal_for

    context, inside = setup
    services = context.services
    services.settings.agent.write_scope = "ask"
    project = tmp_path / "project"
    project.mkdir()
    coding = context_for(services, project_root=project)
    write_file = services.tools.get("write_file")
    assert refusal_for(write_file, {"path": str(inside / "person.json")}, coding)
    assert refusal_for(write_file, {"path": str(project / "app.py")}, coding) is None


def test_only_the_installation_and_the_data_folder_are_protected(services, tmp_path):
    from engine.coding.workspace.protected_paths import protected_roots
    from engine.security.permissions.write_scope import carlegid_roots

    context = type("Context", (), {"services": services})()
    assert [area for area, _ in protected_roots(context)] in (["installation"], ["installation", "data"])
    assert not any((tmp_path / "elsewhere").resolve().is_relative_to(root) for root in carlegid_roots(services))
