"""
F152: one synthetic person's tools never write another person's memory or identity. Her folder is refused through
every way of naming it: an absolute path, a relative one climbing out of the working folder, a nested subfolder and
a link placed in the working folder, both when it lives under the data folder (Synthetic_Person/<user>/<person>) and
when it is configured elsewhere (friend.data_dir); by the file tools (engine/coding/workspace/protected_paths.py)
and by the coding turn's write scope, in `ask` mode too (engine/security/permissions/write_scope.py).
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
    inside = data_dir / "Synthetic_Person" / "Owner_1234abcd" / "Psecond_Test_2026-10-27"
    elsewhere = (tmp_path / "elsewhere" / "second_profile").resolve()
    for folder in (inside / "mind", elsewhere / "mind"):
        folder.mkdir(parents=True)
    services.settings.friend.data_dir = str(elsewhere)
    conversation = services.conversations.create_conversation()
    services.permissions.set_full_access(conversation["id"], True)      # "approve all" opens nothing of hers
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    context.workspace.mkdir(parents=True, exist_ok=True)
    return context, inside, elsewhere


def _names(context, folder: Path) -> dict[str, str]:
    """Every way of naming her identity file from the working folder (the link is created here)."""
    link = context.workspace / f"link_{folder.name}"
    if not link.exists():
        link.symlink_to(folder, target_is_directory=True)
    relative = os.path.relpath(folder / "person.json", context.workspace)
    return {"absolute": str(folder / "person.json"), "relative": relative,
            "nested": str(folder / "mind" / "deep" / "store.sqlite3"), "link": str(link / "person.json")}


def test_every_way_of_naming_her_folder_is_refused_by_the_file_tools(setup):
    context, inside, elsewhere = setup
    write_file = context.services.tools.get("write_file")
    for folder in (inside, elsewhere):
        for way, path in _names(context, folder).items():
            target = Path(path) if os.path.isabs(path) else context.workspace / path
            assert write_problem(target, context), (folder, way)
            result = asyncio.run(write_file.run({"path": path, "content": "{}"}, context))
            assert not result.ok and "CarlEgid's own" in result.output, (folder, way, result.output)
        assert not (folder / "person.json").exists() and not (folder / "mind" / "deep").exists()


def test_the_working_folder_stays_writable(setup):
    context, _inside, _elsewhere = setup
    assert write_problem(context.workspace / "outputs" / "note.md", context) is None


def test_the_coding_write_scope_refuses_her_folder_even_in_ask_mode(setup, tmp_path):
    from engine.security.permissions.write_scope import carlegid_roots, refusal_for

    context, inside, elsewhere = setup
    services = context.services
    services.settings.agent.write_scope = "ask"
    project = tmp_path / "project"
    project.mkdir()
    coding = context_for(services, project_root=project)
    write_file = services.tools.get("write_file")
    for folder in (inside, elsewhere):
        assert refusal_for(write_file, {"path": str(folder / "person.json")}, coding), folder
    assert elsewhere in carlegid_roots(services)
    assert refusal_for(write_file, {"path": str(project / "app.py")}, coding) is None


def test_no_person_folder_configured_changes_nothing(services):
    from engine.coding.workspace.protected_paths import protected_roots
    from engine.security.permissions.write_scope import person_folders

    services.settings.friend.data_dir = ""
    assert person_folders(services) == []
    context = type("Context", (), {"services": services})()
    assert [area for area, _ in protected_roots(context)] in (["installation"], ["installation", "data"])
