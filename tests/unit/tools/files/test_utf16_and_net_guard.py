"""
UTF-16 text files edited in their own format (engine/coding/atomic_write.decode_text / encode_text, edit_file,
write_file, apply_patch) and the shared deletion-snapshot guard (engine/security/deletion_runtime.net_guard).
"""

from __future__ import annotations

import asyncio

import pytest

from engine.core.atomic_write import TextFormat, decode_text, encode_text

NOTEPAD = "﻿città = 1\r\nB = 2\r\n".encode("utf-16-le")         # Notepad "Unicode": BOM + LE, CRLF
BIG_ENDIAN = "﻿x = 'é'\ny = 2\n".encode("utf-16-be")


def make_context(services, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_decode_and_encode_keep_bom_byte_order_and_line_endings():
    text, fmt = decode_text(NOTEPAD)
    assert text == "città = 1\nB = 2\n" and fmt == TextFormat("utf-16", "\r\n", "le")
    assert encode_text(text, fmt) == NOTEPAD
    text, fmt = decode_text(BIG_ENDIAN)
    assert text == "x = 'é'\ny = 2\n" and fmt.byte_order == "be" and fmt.newline == "\n"
    assert encode_text(text, fmt) == BIG_ENDIAN
    # The encoding name still decodes the bytes as they are (checkpoints read files this way)
    assert NOTEPAD.decode(fmt.encoding).replace("\r\n", "\n") == "città = 1\nB = 2\n"
    # Not UTF-16 after all (odd length): the 8-bit fallback, never an exception
    assert decode_text(b"\xff\xfeA")[1].encoding in ("cp1252", "latin-1")
    # UTF-8 files are unchanged
    assert decode_text(b"a\r\nb\r\n") == ("a\nb\n", TextFormat("utf-8", "\r\n"))


def test_edit_file_edits_a_notepad_file_and_keeps_it_utf16(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool, WriteFileTool

    target = tmp_path / "settings.txt"
    target.write_bytes(NOTEPAD)
    context = make_context(services, project_root=tmp_path)
    shown = run(ReadFileTool(), {"path": "settings.txt"}, context)
    assert shown.ok and "città = 1" in shown.output
    done = run(EditFileTool(), {"path": "settings.txt", "old_text": "B = 2", "new_text": "B = 3"}, context)
    assert done.ok, done.output
    assert target.read_bytes() == "﻿città = 1\r\nB = 3\r\n".encode("utf-16-le")
    written = run(WriteFileTool(), {"path": "settings.txt", "content": "nuovo = 'ü'\n"}, context)
    assert written.ok, written.output
    assert target.read_bytes() == "﻿nuovo = 'ü'\r\n".encode("utf-16-le")


def test_apply_patch_accepts_a_utf16_file(services, tmp_path):
    from engine.tools.files.files import ReadFileTool
    from engine.tools.files.patch import ApplyPatchTool

    target = tmp_path / "list.txt"
    target.write_bytes("﻿one\ntwo\nthree\n".encode("utf-16-le"))
    context = make_context(services, project_root=tmp_path)
    assert run(ReadFileTool(), {"path": "list.txt"}, context).ok
    patch = "--- a/list.txt\n+++ b/list.txt\n@@ -1,3 +1,3 @@\n one\n-two\n+TWO\n three\n"
    done = run(ApplyPatchTool(), {"patch": patch}, context)
    assert done.ok, done.output
    assert target.read_bytes() == "﻿one\nTWO\nthree\n".encode("utf-16-le")


class FakeNet:
    def __init__(self, fail: bool = False):
        self.calls = 0
        self.fail = fail
        self.settled = False

    async def settle(self) -> str:
        self.calls += 1
        if self.fail:
            raise RuntimeError("net broken")
        return "restored"


def test_net_guard_settles_on_success_error_and_cancellation():
    from engine.security.guards.deletion_runtime import net_guard

    async def success():
        net = FakeNet()
        async with net_guard(net):
            pass
        return net.calls

    async def error():
        net = FakeNet(fail=True)                     # the net's own failure never hides the original error
        with pytest.raises(ValueError):
            async with net_guard(net):
                raise ValueError("the run failed")
        return net.calls

    async def cancelled():
        net = FakeNet()
        started = asyncio.Event()

        async def work():
            async with net_guard(net):
                started.set()
                await asyncio.sleep(60)
        task = asyncio.create_task(work())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return net.calls

    assert asyncio.run(success()) == 1
    assert asyncio.run(error()) == 1
    assert asyncio.run(cancelled()) == 1

    async def none():
        async with net_guard(None) as handle:
            return handle
    assert asyncio.run(none()) is None


def test_net_handle_settle_is_idempotent(monkeypatch):
    from engine.security.guards import deletion_runtime

    calls = []

    async def fake_settle(self):
        calls.append(1)
        return "note"

    monkeypatch.setattr(deletion_runtime.NetHandle, "_settle", fake_settle)
    handle = deletion_runtime.NetHandle(context=None, snapshot=None)

    async def scenario():
        async with deletion_runtime.net_guard(handle):
            pass
        return await handle.settle()                  # the tool's own settle (settle_into) gets the same note

    assert asyncio.run(scenario()) == "note" and calls == [1]


def test_a_stopped_run_shell_settles_its_snapshot(services, tmp_path, monkeypatch):
    """The snapshot of a run interrupted by Stop is settled (what the command deleted is put back)."""
    from engine.security.guards import deletion_runtime
    from engine.tools.code import execution as code_tools

    settled = []

    class Net:
        async def settle(self):
            settled.append(True)
            return ""

    async def fake_open_net(*args, **kwargs):
        return Net(), None

    async def stopped(*args, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(code_tools, "open_net", fake_open_net)
    monkeypatch.setattr(code_tools, "run_sandboxed", stopped)
    assert deletion_runtime.net_guard is code_tools.net_guard
    context = make_context(services, project_root=tmp_path)
    with pytest.raises(asyncio.CancelledError):
        run(code_tools.RunShellTool(), {"command": "echo hi"}, context)
    assert settled == [True]


def test_a_byte_order_mark_is_never_written_twice():
    from engine.core.atomic_write import decode_text, encode_text
    for data in ("\ufeffone\n".encode(), "\ufeffone\n".encode("utf-16-le")):
        text, fmt = decode_text(data)
        assert text == "one\n" and encode_text(text, fmt) == encode_text("\ufeff" + text, fmt) == data
    assert encode_text("\ufeffa") == "\ufeffa".encode()             # a file without a mark holds what was written
