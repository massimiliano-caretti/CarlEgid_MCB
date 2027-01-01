"""
CarlEgid's own chats (data/CARLEGID_SYSTEM/<user folder>/conversations, the retired chat spaces) are protected as a
left profile folder is: the file tools and the coding turn's write scope (in `ask` mode too) refuse every way of
naming it.
"""

from __future__ import annotations

import asyncio
import os

from engine.coding.workspace.protected_paths import write_problem
from engine.core import accounts_folder
from engine.storage import media_home
from tests.unit.security.permissions.test_path_rules import context_for


def _setup(services):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    user_folder = accounts_folder.user_folder_name("some.user", "a1b2c3d4e5f6")
    target = media_home.system_home(services.settings.paths.data_dir) / user_folder / "conversations" / \
        "conversations.sqlite3"
    target.parent.mkdir(parents=True)
    conversation = services.conversations.create_conversation()
    services.permissions.set_full_access(conversation["id"], True)      # "approve all" opens nothing of it
    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)
    context.workspace.mkdir(parents=True, exist_ok=True)
    return context, target


def test_the_file_tools_refuse_carlegids_chat_files(services):
    context, target = _setup(services)
    write_file = services.tools.get("write_file")
    relative = os.path.relpath(target, context.workspace)
    for path in (str(target), relative, str(target.parent.parent / "other.sqlite3")):
        full = path if os.path.isabs(path) else context.workspace / path
        assert write_problem(full, context), path
        result = asyncio.run(write_file.run({"path": path, "content": "x"}, context))
        assert not result.ok and "CarlEgid's own" in result.output, (path, result.output)
    assert not target.exists()


def test_the_coding_write_scope_refuses_them_in_ask_mode(services, tmp_path):
    from engine.security.permissions.write_scope import refusal_for

    _context, target = _setup(services)
    services.settings.agent.write_scope = "ask"
    project = tmp_path / "project"
    project.mkdir()
    coding = context_for(services, project_root=project)
    assert refusal_for(services.tools.get("write_file"), {"path": str(target)}, coding)
