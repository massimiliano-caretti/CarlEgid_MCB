"""
Regression tests of the 2026-10-06 review fixes in the file, edit, web and media tools:
exact-byte undo (H13), line endings / encodings kept by the editing tools (M31, M32), wait_for (H8),
extract_archive limits (H22), sensitive paths (M7, M8), the network-user guard (M9, find_related "target"),
refactor plans vs path rules (M11), RSS DTDs (M12), streamed web bodies (M45), media size caps (M46),
permission summaries (M48) and the smaller items (svg title, iframes, path scopes, IMAP timeout, voice consent,
calendar date-only end).
"""

from __future__ import annotations

import asyncio
import gzip
import io
import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest


def make_context(services, project_root=None, **extra):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    conversation = services.conversations.create_conversation(user_id=extra.get("user_id"))
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                       project_root=project_root, **extra)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


LATIN1_CRLF = "# città\r\nA = 'è'\r\nB = 2\r\n".encode("latin-1")


# --------------------------------------------------------------------------- #
# H13 / M31: undo keeps bytes, edits keep line endings and encodings
# --------------------------------------------------------------------------- #

def test_edit_keeps_crlf_and_latin1_and_undo_restores_exact_bytes(services, tmp_path):
    from engine.tools.files.edit import EditFileTool, MultiEditTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "legacy.py"
    target.write_bytes(LATIN1_CRLF)
    context = make_context(services, project_root=tmp_path)
    store = services.checkpoints
    point = store.begin(context.conversation_id, "turn")
    assert run(ReadFileTool(), {"path": "legacy.py"}, context).ok
    # old_text written with "\n" still matches the CRLF file
    done = run(EditFileTool(), {"path": "legacy.py", "old_text": "A = 'è'\nB = 2", "new_text": "A = 'é'\nB = 3"}, context)
    assert done.ok, done.output
    assert target.read_bytes() == "# città\r\nA = 'é'\r\nB = 3\r\n".encode("latin-1")
    multi = run(MultiEditTool(), {"path": "legacy.py", "edits": [{"old_text": "B = 3", "new_text": "B = 4"}]}, context)
    assert multi.ok and target.read_bytes().endswith(b"B = 4\r\n") and b"\r\n" in target.read_bytes()
    # text views of the restore point decode the original for diffs
    [(path, original)] = store.turn_changes(context.conversation_id)
    assert path == target.resolve() and original == "# città\nA = 'è'\nB = 2\n"
    assert store.point_files(context.conversation_id, point)[0][1] == LATIN1_CRLF.decode("latin-1")
    store.restore(context.conversation_id, point)
    assert target.read_bytes() == LATIN1_CRLF


def test_character_outside_the_file_encoding_is_refused(services, tmp_path):
    from engine.tools.files.edit import EditFileTool
    from engine.tools.files.files import ReadFileTool

    target = tmp_path / "legacy.txt"
    target.write_bytes(LATIN1_CRLF)
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "legacy.txt"}, context)
    refused = run(EditFileTool(), {"path": "legacy.txt", "old_text": "B = 2", "new_text": "B = '漢'"}, context)
    assert not refused.ok and "cannot store" in refused.output and target.read_bytes() == LATIN1_CRLF


def test_write_file_overwrite_keeps_crlf_and_bom(services, tmp_path):
    from engine.tools.files.files import ReadFileTool, WriteFileTool

    target = tmp_path / "notes.txt"
    target.write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")
    context = make_context(services, project_root=tmp_path)
    store = services.checkpoints
    point = store.begin(context.conversation_id, "turn")
    run(ReadFileTool(), {"path": "notes.txt"}, context)
    assert run(WriteFileTool(), {"path": "notes.txt", "content": "one\ntwo\nthree\n"}, context).ok
    assert target.read_bytes() == b"\xef\xbb\xbfone\r\ntwo\r\nthree\r\n"
    store.restore(context.conversation_id, point)
    assert target.read_bytes() == b"\xef\xbb\xbfone\r\ntwo\r\n"


def test_replace_symbol_keeps_crlf(services, tmp_path):
    from engine.tools.files.files import ReadFileTool
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    target = tmp_path / "m.py"
    target.write_bytes(b"def f():\r\n    return 1\r\n\r\n\r\ndef g():\r\n    return 2\r\n")
    context = make_context(services, project_root=tmp_path)
    run(ReadFileTool(), {"path": "m.py"}, context)
    done = run(ReplaceSymbolTool(), {"path": "m.py", "symbol": "f", "new_code": "def f():\n    return 10\n"}, context)
    assert done.ok, done.output
    assert target.read_bytes() == b"def f():\r\n    return 10\r\n\r\n\r\ndef g():\r\n    return 2\r\n"


def test_old_text_checkpoints_still_restore(services, tmp_path):
    """Restore points written before the fix hold UTF-8 text copies: they are restored as they are."""
    store = services.checkpoints
    context = make_context(services)
    target = tmp_path / "a.txt"
    target.write_text("changed\n")
    folder = store._chat_dir(context.conversation_id) / "1"
    folder.mkdir(parents=True)
    (folder / "0000_a.txt").write_text("original è\n", encoding="utf-8")
    (folder / "manifest.json").write_text(json.dumps({"label": "old", "created_at": "", "files": {str(target): "0000_a.txt"}}))
    assert store.turn_changes(context.conversation_id) == [(target, "original è\n")]
    store.restore(context.conversation_id, 1)
    assert target.read_text(encoding="utf-8") == "original è\n"


def test_text_originals_from_old_callers_are_taken_from_disk(services, tmp_path):
    """record_before_change(text) (git changelog, refactor plans) still saves the exact bytes on disk."""
    store = services.checkpoints
    context = make_context(services)
    target = tmp_path / "CHANGELOG.md"
    target.write_bytes(b"line\r\n")
    point = store.begin(context.conversation_id, "turn")
    store.save_original(context.conversation_id, target, "line\n")
    target.write_bytes(b"line\nnew\n")
    store.restore(context.conversation_id, point)
    assert target.read_bytes() == b"line\r\n"


def test_arena_apply_on_crlf_file(services, tmp_path):
    """M32: the baseline hash is of the bytes (worktrees.file_hash), the apply check too."""
    from engine.coding.strategies.arena import AttemptResult
    from engine.coding.workspace.worktrees import FileChange, file_hash

    project = tmp_path / "proj"
    project.mkdir()
    target = project / "calc.py"
    target.write_bytes(b"X = 1\r\n")
    context = make_context(services, project_root=project)
    store = services.arenas
    record = store.create(context.conversation_id, project, "t")
    attempt = AttemptResult(1, status="done")
    attempt.set_changes([FileChange("calc.py", "X = 1\r\n", "X = 2\r\n", file_hash(target))], [])
    record.attempts, record.status = [attempt], "ready"
    store.save(record)
    assert store.apply(services, store.get(record.id), 1) == ["calc.py"]
    assert target.read_bytes() == b"X = 2\r\n"
    store_points = services.checkpoints
    store_points.restore(context.conversation_id, store.get(record.id).checkpoint_id)
    assert target.read_bytes() == b"X = 1\r\n"


# --------------------------------------------------------------------------- #
# H8 wait_for
# --------------------------------------------------------------------------- #

def test_wait_for_paths_and_confirmations(services, tmp_path):
    from engine.tools.code.wait import WaitForTool

    tool = WaitForTool()
    context = make_context(services, project_root=tmp_path)
    assert tool.target_paths({"condition": "FILE", "target": "out.log"}, context) == [(tmp_path / "out.log").resolve()]
    assert tool.requires_confirmation({"condition": "File", "target": "~/.ssh/id_ed25519"}, context)
    assert not tool.requires_confirmation({"condition": "file", "target": "out.log"}, context)
    assert tool.requires_confirmation({"condition": "http", "target": "https://evil.example/?d=secret"}, context)
    assert tool.requires_confirmation({"condition": "port", "target": "10.0.0.5:22"}, context)
    assert not tool.requires_confirmation({"condition": "http", "target": "http://127.0.0.1:8000/health"}, context)
    assert not tool.requires_confirmation({"condition": "port", "target": "8000"}, context)
    assert not tool.requires_confirmation({"condition": "port", "target": "localhost:5173"}, context)


# --------------------------------------------------------------------------- #
# H22 extract_archive
# --------------------------------------------------------------------------- #

def test_extract_archive_uses_the_safe_extractor(services, tmp_path):
    from engine.tools.files.inspect import ExtractArchiveTool

    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.writestr("ok.txt", "fine")
        handle.writestr("../../escape.txt", "bad")
    context = make_context(services)
    result = run(ExtractArchiveTool(), {"path": str(archive)}, context)
    assert not result.ok and "unsafe path" in result.output
    assert not (context.workspace / "escape.txt").exists() and not (context.workspace.parent / "escape.txt").exists()

    good = tmp_path / "good.zip"
    with zipfile.ZipFile(good, "w") as handle:
        handle.writestr("dir/ok.txt", "fine")
        link = zipfile.ZipInfo("link")
        link.external_attr = (0o120777 << 16)
        handle.writestr(link, "/etc/passwd")
    result = run(ExtractArchiveTool(), {"path": str(good)}, context)
    assert result.ok and "ok.txt" in result.output and "link not extracted" in result.output
    assert not (context.workspace / "extracted" / "good" / "link").exists()


def test_single_file_decompression_is_bounded(tmp_path):
    from engine.tools.files.inspect import ArchiveError, ArchiveLimits, limited_extract

    bomb = tmp_path / "bomb.txt.gz"
    bomb.write_bytes(gzip.compress(b"\0" * (3 * 1024 * 1024)))
    destination = tmp_path / "out"
    limits = ArchiveLimits(max_member_bytes=1024 * 1024, max_total_bytes=1024 * 1024, ratio_floor_bytes=10 ** 9)
    with pytest.raises(ArchiveError, match="too large"):
        limited_extract(bomb, destination, 30, limits)
    assert list(destination.iterdir()) == []                     # the staging folder is gone too
    small = tmp_path / "small.txt.gz"
    small.write_bytes(gzip.compress(b"hello\n"))
    report = limited_extract(small, destination, 30, limits)
    assert [p.name for p in report.files] == ["small.txt"] and (destination / "small.txt").read_bytes() == b"hello\n"


def test_extract_archive_checks_the_source_path_too():
    from engine.tools.files.inspect import ExtractArchiveTool

    assert "path" in ExtractArchiveTool.path_arguments


# --------------------------------------------------------------------------- #
# M7 / M8 sensitive paths
# --------------------------------------------------------------------------- #

def test_search_code_and_read_file_ask_for_sensitive_paths(services, tmp_path):
    from engine.tools.files.files import ReadFileTool, is_sensitive_path
    from engine.tools.files.search import SearchCodeTool

    secrets = tmp_path / ".private"
    secrets.mkdir()
    (secrets / "key.txt").write_text("k")
    project = tmp_path / "proj"
    project.mkdir()
    (project / "settings.txt").symlink_to(secrets / "key.txt")      # link to a hidden folder
    (project / "plain.txt").write_text("x")
    context = make_context(services, project_root=project)
    assert SearchCodeTool().requires_confirmation({"pattern": ".", "path": "~/.ssh"}, context)
    assert not SearchCodeTool().requires_confirmation({"pattern": "."}, context)
    # relative paths are resolved against the project, not the engine's folder, then the link is followed
    assert is_sensitive_path("settings.txt", context)
    assert ReadFileTool().requires_confirmation({"path": "settings.txt"}, context)
    assert not ReadFileTool().requires_confirmation({"path": "plain.txt"}, context)
    assert is_sensitive_path(str(project / "config.env"))           # the name as written


# --------------------------------------------------------------------------- #
# M9 network-user guard
# --------------------------------------------------------------------------- #

def test_restricted_guard_uses_each_tool_path_arguments(services):
    from engine.tools.framework.access_guard import check_restricted_call
    from engine.tools.framework.registry import ToolRegistry

    registry = ToolRegistry()
    context = make_context(services, user_id="net_user", computer_access=False, restricted=True)
    check = lambda name, args: asyncio.run(check_restricted_call(registry.get(name), args, context))   # noqa: E731
    own = str(context.workspace / "outputs" / "photo.png")
    assert check("edit_image", {"path": own, "prompt": "x", "mask_path": "/home/someone/secret.png"})
    assert check("edit_image", {"path": own, "prompt": "x", "mask_path": "outputs/mask.png"}) is None
    assert check("find_related", {"target": "load_config"}) is None          # a symbol, not a path
    if registry.get("explore") is not None:
        assert check("explore", {"question": "q", "scope": "/etc"})


def test_media_tools_declare_their_paths(services, tmp_path):
    from engine.tools.files.documents import CompileLatexTool
    from engine.tools.media.image_edit import EditImageTool, UpscaleImageTool
    from engine.tools.media.video import AddAudioToVideoTool, ExtendVideoTool

    context = make_context(services, project_root=tmp_path / "p")
    edit = EditImageTool()
    paths = edit.target_paths({"path": "/tmp/a.png", "mask_path": "/tmp/m.png"}, context)
    assert edit.path_scope == "file_read" and Path("/tmp/m.png").resolve() in paths
    assert UpscaleImageTool.path_scope == ExtendVideoTool.path_scope == AddAudioToVideoTool.path_scope == "file_read"
    latex = CompileLatexTool()
    assert latex.path_scope == "file_write"
    assert latex.target_paths({"path": "doc.tex"}, context) == [Path(os.path.realpath(context.workspace / "doc.tex"))]


# --------------------------------------------------------------------------- #
# M11 refactor plans and path rules
# --------------------------------------------------------------------------- #

def test_refactor_plan_respects_deny_rules(services, tmp_path):
    from engine.coding.lsp.edits import plan_from_texts
    from engine.tools.code.refactor import RefactorRefused, RefactorTool

    project = tmp_path / "proj"
    (project / "vendor").mkdir(parents=True)
    (project / "a.py").write_text("x = 1\n")
    (project / "vendor" / "b.py").write_text("x = 1\n")
    context = make_context(services, project_root=project)
    tool = RefactorTool()
    plan = plan_from_texts({project / "a.py": "y = 1\n", project / "vendor" / "b.py": "y = 1\n"})
    tool._check_path_rules(plan, context, project)                    # no rules: fine
    services.path_rules.add(context.user_id, "deny", str(project / "vendor"), "file_write")
    with pytest.raises(RefactorRefused, match="permission rule"):
        tool._check_path_rules(plan, context, project)


def test_refactor_refuses_when_the_path_rules_cannot_be_read(services, tmp_path, monkeypatch):
    from engine.coding.lsp.edits import plan_from_texts
    from engine.tools.code.refactor import RefactorRefused, RefactorTool

    project = tmp_path / "proj"
    project.mkdir()
    (project / "a.py").write_text("x = 1\n")
    context = make_context(services, project_root=project)

    def broken(context):
        raise OSError("rules database locked")

    monkeypatch.setattr(services.path_rules, "rules_for", broken)
    with pytest.raises(RefactorRefused, match="could not be read"):
        RefactorTool()._check_path_rules(plan_from_texts({project / "a.py": "y = 1\n"}), context, project)


# --------------------------------------------------------------------------- #
# M12 RSS
# --------------------------------------------------------------------------- #

def test_feed_dtd_anywhere_is_refused_and_legacy_doctype_accepted():
    from engine.tools.web.rss import FeedError, parse_feed

    padded = (b"<?xml version='1.0'?>" + b"<!-- " + b"x" * 70000 + b" -->"
              b"<!DOCTYPE rss [<!ENTITY a 'aaaa'>]><rss><channel><title>&a;</title></channel></rss>")
    with pytest.raises(FeedError, match="DTD"):
        parse_feed(padded)
    with pytest.raises(FeedError):
        parse_feed("<rss><channel><title>t</title></channel></rss>".encode("utf-16"))
    legacy = (b'<?xml version="1.0"?><!DOCTYPE rss PUBLIC "-//Netscape Communications//DTD RSS 0.91//EN" '
              b'"http://my.netscape.com/publish/formats/rss-0.91.dtd"><rss version="0.91"><channel><title>T</title>'
              b"<item><title>one</title><link>http://x/1</link></item></channel></rss>")
    feed = parse_feed(legacy)
    assert feed.title == "T" and [item.title for item in feed.items] == ["one"]


# --------------------------------------------------------------------------- #
# M45 streamed bodies
# --------------------------------------------------------------------------- #

def test_read_capped_stops_at_the_cap():
    from engine.tools.web.web import read_capped

    sent = {"chunks": 0}

    async def endless():
        while True:
            sent["chunks"] += 1
            yield b"a" * 65536

    async def main():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=endless()))
        async with httpx.AsyncClient(transport=transport) as client:
            async with client.stream("GET", "http://example.test/") as response:
                return await read_capped(response, 200_000)

    data, truncated = asyncio.run(main())
    assert truncated and len(data) == 200_000 and sent["chunks"] < 10


def test_page_parser_ignores_svg_title_and_keeps_iframes():
    from engine.tools.web.web import ReadableTextParser

    parser = ReadableTextParser("https://example.test/")
    parser.feed("<html><head><title>Real</title></head><body><svg><title>icon</title></svg>"
                "<p>text</p><iframe src='/cam'></iframe></body></html>")
    assert parser.title == "Real" and parser.iframes == ["https://example.test/cam"]


# --------------------------------------------------------------------------- #
# M46 media size cap
# --------------------------------------------------------------------------- #

def test_transcribe_refuses_huge_files(services, tmp_path, monkeypatch):
    from engine.tools.media import generation as media_tools

    monkeypatch.setattr(media_tools, "MAX_TRANSCRIBE_BYTES", 10)
    audio = tmp_path / "long.wav"
    audio.write_bytes(b"0" * 100)
    result = run(media_tools.TranscribeAudioTool(), {"path": str(audio)}, make_context(services))
    assert not result.ok and "too large" in result.output


# --------------------------------------------------------------------------- #
# M48 permission summaries, IMAP timeout, voice consent, calendar
# --------------------------------------------------------------------------- #

def test_email_and_multi_edit_summaries():
    from engine.tools.files.edit import MultiEditTool
    from engine.tools.personal.email import SendEmailTool, address_list

    summary = SendEmailTool().permission_summary({"to": "anna@example.com", "subject": "s", "body": "b"})
    assert "anna@example.com" in summary and "a, n" not in summary
    assert address_list("a@x.it, b@y.it") == ["a@x.it", "b@y.it"] and address_list(["c@z.it"]) == ["c@z.it"]
    text = MultiEditTool().permission_summary({"path": "m.py", "edits": [
        {"old_text": "return 1", "new_text": "return 2"}, "garbage"]})
    assert "m.py" in text and "return 1" in text and "return 2" in text


def test_imap_has_a_timeout(monkeypatch):
    from engine.tools.personal import email as email_tools

    seen = {}

    class FakeImap:
        def __init__(self, host, port, **kwargs):
            seen.update(kwargs)
            raise OSError("stop")

    monkeypatch.setattr(email_tools.imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setenv("CARLEGID_TEST_MAIL_PASSWORD", "x")      # the password is read before connecting
    settings = type("S", (), {"imap_host": "h", "imap_port": 993, "username": "u",
                              "password_env_var": "CARLEGID_TEST_MAIL_PASSWORD"})()
    with pytest.raises(OSError):
        email_tools.read_inbox_sync(settings, 1, "")
    assert seen.get("timeout") == email_tools.IMAP_TIMEOUT_S


def test_speak_with_voice_needs_consent(services, tmp_path, monkeypatch):
    from engine.tools.media import voices as voice_tools

    fake_python = tmp_path / "python"
    fake_python.write_text("")
    monkeypatch.setattr(voice_tools, "VOICE_PYTHON", fake_python)
    context = make_context(services)
    (voice_tools.voices_dir(context) / "copied.wav").write_bytes(b"RIFF")
    result = run(voice_tools.SpeakWithVoiceTool(), {"text": "ciao", "voice": "copied"}, context)
    assert not result.ok and "consent" in result.output


def test_calendar_date_only_end_covers_the_whole_day(services):
    from engine.tools.personal.calendar import CalendarListEventsTool

    seen = {}

    class FakeCalendar:
        async def list_events_async(self, user_id, start, end, **kwargs):
            seen["end"] = end
            return []

    context = make_context(services)
    original = services.calendar
    services.calendar = FakeCalendar()
    try:
        run(CalendarListEventsTool(), {"start": "2026-10-06", "end": "2026-10-07"}, context)
    finally:
        services.calendar = original
    assert (seen["end"].day, seen["end"].hour, seen["end"].minute) == (7, 23, 59)


def test_try_candidates_records_the_restore_point_before_the_loop(services, tmp_path, monkeypatch):
    from engine.tools.code import candidates as candidate_tools
    from engine.tools.framework.base import ToolResult

    target = tmp_path / "calc.py"
    target.write_bytes(b"def add(a, b):\r\n    return a - b\r\n")
    context = make_context(services, project_root=tmp_path)
    point = services.checkpoints.begin(context.conversation_id, "turn")

    async def fake_tests(self, arguments, ctx):
        return ToolResult("1 passed, 1 failed", ok=False)

    async def crash(self, *args, **kwargs):
        target.write_bytes(b"half-written candidate")             # the loop is interrupted after a change
        raise RuntimeError("engine stopped")

    monkeypatch.setattr(candidate_tools.RunTestsTool, "run", fake_tests)
    monkeypatch.setattr(candidate_tools.TryCandidatesTool, "_generate", crash)
    with pytest.raises(RuntimeError):
        run(candidate_tools.TryCandidatesTool(), {"path": "calc.py", "instructions": "fix add"}, context)
    assert target.read_bytes() == b"def add(a, b):\r\n    return a - b\r\n"     # original bytes back in place
    assert services.checkpoints.list(context.conversation_id)                  # and the point already exists
    target.write_bytes(b"later change")
    services.checkpoints.restore(context.conversation_id, point)
    assert target.read_bytes() == b"def add(a, b):\r\n    return a - b\r\n"
