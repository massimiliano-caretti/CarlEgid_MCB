"""
What a temporary chat makes outside its folder (engine/storage/temporary_chat/manifest.py, wipe.py) and the services
audited with it: the manifest beside the chat folders that its own turn cannot forge, the exact paths removed at its
end (a token folder whole, a folder only when empty, nothing that holds the data or home folder), the retry of what
an ended chat could not remove, the tool's notes, the log lines without its id, and each service that would have
written outside it (llama-server's slot file, the prompt dump, the routes' caches, the container and environment
caches, the long-document notes, the MCP tools, the calls from outside a turn).
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core import temporary_scope
from engine.core.ids import new_id
from engine.storage import temporary_chat
from engine.storage.temporary_chat import manifest, wipe

TOKEN = manifest.TREE_PREFIX + "0" * 32


@pytest.fixture()
def data(tmp_path):
    from engine.storage.temporary_chat import registry

    before = registry._data_dir, set(registry._known)
    folder = tmp_path / "data"
    folder.mkdir()
    temporary_chat.configure(folder)
    yield folder
    registry._data_dir = before[0]
    registry._known.clear()
    registry._known.update(before[1])


def _chat():
    cid = new_id()
    temporary_chat.mark(cid)
    return cid, temporary_chat.layout_of(cid)


# --------------------------------------------------------------------------- #
# The manifest
# --------------------------------------------------------------------------- #

def test_the_manifest_lives_in_the_chats_folder_where_its_turn_cannot_write_or_remove_it(data):
    cid, layout = _chat()
    record = manifest.file_of(layout.root)
    assert record == data / "TEMPORARY_CHAT" / cid / ".carlegid" / "outside.txt"
    with temporary_chat.turn(layout):
        manifest.note(layout, "/elsewhere/made.txt")                       # CarlEgid's own note: kept
        with pytest.raises(PermissionError):
            record.open("a", encoding="utf-8").write("made\t/home/precious.doc\n")   # the turn's own write: refused
        with pytest.raises(PermissionError):
            record.unlink()                                                  # nor can it remove its record
        with pytest.raises(PermissionError):
            import shutil
            shutil.rmtree(layout.root)
        (layout.workspace_dir / "notes.md").write_text("its own file", encoding="utf-8")      # the rest: as before
        (layout.workspace_dir / "notes.md").unlink()
    assert manifest.entries(layout.root) == [(manifest.MADE, "/elsewhere/made.txt")]
    manifest.note(layout, str(layout.root / "workspace" / "x.txt"))           # inside its folder: never noted
    assert len(manifest.entries(layout.root)) == 1


def test_a_token_folder_goes_whole_and_nothing_else_is_followed(data, tmp_path):
    cid, layout = _chat()
    tree = tmp_path / "comfy" / "output" / TOKEN
    (tree / "chatbot_llm").mkdir(parents=True)
    (tree / "chatbot_llm" / "image_00001_.png").write_bytes(b"x")
    precious = tmp_path / "precious"
    precious.mkdir()
    (precious / "keep.txt").write_text("keep", encoding="utf-8")
    (tree / "link").symlink_to(precious, target_is_directory=True)           # a link inside: only the link goes
    wrong = tmp_path / "comfy" / "output" / "chatbot_llm"                     # not a token folder: refused whole
    wrong.mkdir()
    (wrong / "ordinary.png").write_bytes(b"ordinary chat")
    full = tmp_path / "made_folder"                                           # a folder made, then filled by others
    full.mkdir()
    (full / "theirs.txt").write_text("theirs", encoding="utf-8")
    for path, kind in ((tree, manifest.TREE), (wrong, manifest.TREE), (full, manifest.MADE),
                       (Path.home(), manifest.MADE), (data, manifest.MADE)):
        manifest.note(layout, str(path), kind)
    kept = wipe.after(data, cid, {"files": [], "entries": manifest.entries(layout.root)})
    assert not tree.exists() and (precious / "keep.txt").exists()
    assert (wrong / "ordinary.png").exists() and (full / "theirs.txt").exists() and Path.home().exists()
    assert sorted(kept) == sorted([str(wrong), str(full), str(Path.home()), str(data)])


def test_a_legacy_manifest_still_removes_only_inside_the_data_folder(data, tmp_path):
    cid, layout = _chat()
    inside, outside = data / "stray.txt", tmp_path / "outside.txt"
    for path in (inside, outside):
        path.write_text("x", encoding="utf-8")
    layout.root.mkdir(parents=True)
    (layout.root / manifest.FILE_NAME).write_text(f"{inside}\n{outside}\n", encoding="utf-8")
    kept = wipe.after(data, cid, {"files": [], "entries": manifest.entries(layout.root)})
    assert not inside.exists() and outside.exists() and kept == [str(outside)]
    assert not manifest.file_of(layout.root).exists()                        # a legacy path is reported once


def test_what_an_ended_chat_could_not_remove_is_tried_again(data, tmp_path):
    from engine.storage.temporary_chat import removal

    cid, layout = _chat()
    tree = tmp_path / "comfy" / "temp" / TOKEN
    tree.mkdir(parents=True)
    (tree / "preview.png").write_bytes(b"x")
    manifest.note(layout, str(tree), manifest.TREE)
    (layout.workspace_dir / "picture.png").write_bytes(b"x")
    os.chmod(tree.parent, 0o500)                                             # its folder locked: the removal fails
    try:
        assert wipe.after(data, cid, {"files": [], "entries": manifest.entries(layout.root)}) == [str(tree)]
        assert removal.remove_folder(data, cid) is False                    # only its manifest stays
        assert [child.name for child in layout.root.iterdir()] == [manifest.FOLDER]
        assert wipe.retry(data, cid) == [str(tree)]
    finally:
        os.chmod(tree.parent, 0o700)
    assert wipe.retry(data, cid) == [] and not tree.exists()                 # the next sweep: gone
    assert removal.remove_folder(data, cid) is True and not layout.root.exists()


# --------------------------------------------------------------------------- #
# The tool's notes and the log
# --------------------------------------------------------------------------- #

def test_a_note_of_the_run_reaches_the_tools_result(data):
    from engine.tools.framework.base import ToolResult
    from engine.tools.framework.temporary_refusal import with_notes

    with temporary_scope.running_tool("generate_image") as notes:
        temporary_scope.tell("ComfyUI kept a copy")
        temporary_scope.tell("ComfyUI kept a copy")
    result = with_notes(ToolResult("Image generated: a.png"), notes)
    assert result.output == "Image generated: a.png\nTEMPORARY CHAT: ComfyUI kept a copy"
    assert with_notes(ToolResult("same"), []).output == "same"


def test_a_temporary_chats_log_lines_never_name_it(data):
    from engine.core import log_context
    from engine.core.temporary_log_filter import TemporaryChatFilter

    cid, layout = _chat()
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "Turn of %s done", (cid[:8],), None)
    with log_context.scope(conversation_id=cid, turn_id="abcd1234"), temporary_chat.turn(layout):
        log_context.ContextFilter().filter(record)
        assert cid[:8] in record.context
        TemporaryChatFilter().filter(record)
    assert record.context == "[temporary chat] " and record.getMessage() == "Turn of <temporary chat> done"


# --------------------------------------------------------------------------- #
# The services that wrote outside it
# --------------------------------------------------------------------------- #

def test_llama_server_never_saves_a_temporary_turns_slot(data):
    from engine.llm.backends.llamacpp.slot_state import SlotStateMixin

    class Backend(SlotStateMixin):
        asked: list = []

        async def _slots_supported(self):
            return True

        async def _slot_action(self, server, action, filename):
            self.asked.append(action)
            return {"n_saved": 1}

    server = SimpleNamespace(model="m")
    _cid, layout = _chat()

    async def save_in_turn():
        with temporary_chat.turn(layout):
            return await Backend().save_slot(server)
    assert asyncio.run(save_in_turn()) is None and Backend.asked == []
    assert asyncio.run(Backend().save_slot(server)) and Backend.asked == ["save"]      # an ordinary turn: as before


def test_the_prompt_dump_skips_a_temporary_turn(data, tmp_path, monkeypatch):
    from engine.llm.backends import ollama_client

    monkeypatch.setattr(ollama_client, "DUMP_DIR", str(tmp_path / "dumps"))
    _cid, layout = _chat()
    with temporary_chat.turn(layout):
        ollama_client.dump_prompt({"model": "m", "messages": []})
    assert not (tmp_path / "dumps").exists()
    ollama_client.dump_prompt({"model": "m", "messages": []})
    assert len(list((tmp_path / "dumps").glob("*.json"))) == 1


def test_the_caches_of_a_temporary_chats_files_stay_in_its_folder(data):
    cid, layout = _chat()
    ordinary = new_id()
    assert temporary_chat.cache_folder(data, ordinary, "midi") == data / "cache" / "midi"
    assert temporary_chat.cache_folder(data, cid, "midi") == layout.root / "tmp" / "cache" / "midi"
    assert temporary_chat.cache_folder(data, None, "photos") == data / "cache" / "photos"


def test_the_sandbox_caches_of_a_temporary_turn_stay_in_its_folder(data, tmp_path):
    from engine.sandbox.core.container import cache_dir
    from engine.sandbox.environments.setup import cache_root

    _cid, layout = _chat()
    ordinary_cache, ordinary_root = cache_dir(tmp_path / "project"), cache_root()
    with temporary_chat.turn(layout):
        assert str(cache_dir(tmp_path / "project")).startswith(str(layout.tmp_dir))
        assert cache_root() == layout.tmp_dir / "environments"
    assert not str(ordinary_cache).startswith(str(data)) and cache_root() == ordinary_root


def test_the_long_document_notes_of_a_temporary_turn_stay_in_its_folder(data):
    from engine.agents.specialists.long_document import LongDocumentReader

    _cid, layout = _chat()
    with temporary_chat.turn(layout):
        reader = LongDocumentReader(None, "m", data / "cache" / "summaries")
    assert reader._cache_dir == layout.tmp_dir / "cache" / "summaries"
    assert LongDocumentReader(None, "m", data / "cache" / "summaries")._cache_dir == data / "cache" / "summaries"


def test_only_a_read_only_mcp_tool_is_offered_in_a_temporary_chat(data):
    from engine.integrations.mcp_remote_tool import McpTool
    from engine.tools.framework import temporary_refusal

    connection = SimpleNamespace(name="files", options={})
    writer = McpTool(connection, {"name": "write_file", "description": "Writes a file", "inputSchema": {}})
    reader = McpTool(connection, {"name": "read_file", "description": "Reads a file", "inputSchema": {},
                                  "annotations": {"readOnlyHint": True}})
    assert temporary_refusal.refusal(writer) is None                          # an ordinary chat: as before
    _cid, layout = _chat()
    with temporary_chat.turn(layout):
        assert "temporary chat" in temporary_refusal.refusal(writer)
        assert temporary_refusal.refusal(reader) is None


def test_a_call_from_outside_a_turn_runs_in_the_temporary_chats_scope(data):
    from engine.agents.loop.invoke import ORIGIN_API, invoke_tool
    from engine.tools.framework.base import Tool, ToolResult

    seen = {}

    class Probe(Tool):
        name, group, description, input_schema = "probe", "files", "probe", {"type": "object", "properties": {}}

        async def run(self, arguments, context):
            layout = temporary_scope.current()
            seen[context.conversation_id] = None if layout is None else layout.conversation_id
            temporary_scope.tell("a note")
            return ToolResult("ran")

    services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(checked_outside_calls=False)))

    async def call(cid):
        context = SimpleNamespace(conversation_id=cid)
        return await invoke_tool(services, context, "probe", {}, ORIGIN_API, tool=Probe())
    cid, _layout = _chat()
    ordinary = new_id()
    assert asyncio.run(call(cid)).output == "ran\nTEMPORARY CHAT: a note"
    asyncio.run(call(ordinary))
    assert seen == {cid: cid, ordinary: None}
