"""
The shared terminal's engine side (T44, engine/coding/workspace/terminal_feed.py and shell_sessions.py): the bounded
transcript of the chat's shell (who ran what, the output as it arrives, never the end marker), the bounded reads of a
background log, the local addresses a server prints (never another host), and the person's commands handed to the
agent once as a note.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.coding.workspace import shell_sessions
from engine.coding.workspace.terminal_feed import (BACKLOG_BYTES, CHUNK_BYTES, MAX_USER_RUNS, TerminalTranscript, UserRun,
                                                   local_urls, log_urls, read_log, user_run_note)


def test_the_transcript_is_bounded_and_says_what_a_late_reader_missed():
    feed = TerminalTranscript(limit=1000)
    feed.append(b"a" * 700)
    feed.append(b"b" * 700)
    assert len(feed.data) == 1000 and feed.end == 1400 and feed.start == 400
    data, offset, missed = feed.read(0, limit=300)
    assert missed == 400 and data == b"a" * 300 and offset == 700
    data, offset, missed = feed.read(offset, limit=10_000)
    assert missed == 0 and data == b"b" * 700 and offset == 1400
    assert feed.read(offset) == (b"", 1400, 0)                  # nothing new
    assert feed.read(99_999)[1] == 1400                         # an offset past the end is the end


def test_the_shell_echoes_the_output_but_never_its_end_marker(monkeypatch):
    monkeypatch.setattr(shell_sessions.secrets, "token_hex", lambda n: "abcdef123456")
    marker = b"__CARLEGID_END_abcdef123456__"
    stream = [b"hello ", b"world\n" + marker[:9], marker[9:20], marker[20:] + b" 3 /some/where", b"\n"]

    class Stdout:
        async def read(self, n):
            return stream.pop(0)

    class Stdin:
        def write(self, data):
            self.data = data

        async def drain(self):
            pass

    session = shell_sessions.ShellSession(SimpleNamespace(stdin=Stdin(), stdout=Stdout(), returncode=None, pid=0))
    session.transcript = TerminalTranscript()
    code, output, cwd = asyncio.run(session.run("make", 5, by_user=True))
    shown = bytes(session.transcript.data).decode()
    assert (code, output, cwd) == (3, "hello world", "/some/where")
    assert "[you]" in shown and "$ make\n" in shown and "hello world" in shown and "[exit 3]" in shown
    assert "__GARR" not in shown and "/some/where" not in shown


def test_a_real_shell_writes_agent_and_user_commands_to_the_chat_transcript(tmp_path):
    async def scenario():
        manager = shell_sessions.ShellSessionManager()
        session = await manager.session("c", tmp_path)
        await session.run("echo from-agent", 10)
        await session.run("echo from-user; false", 10, by_user=True)
        text = bytes(manager.transcript("c").data).decode()
        await manager.close_conversation("c")
        return text, manager.peek_transcript("c")

    text, after = asyncio.run(scenario())
    assert text.index("[agent]") < text.index("from-agent") < text.index("[you]") < text.index("from-user")
    assert "[exit 0]" in text and "[exit 1]" in text
    assert after is None                                        # the chat's terminal closed: its transcript goes


def test_a_log_is_read_in_bounded_chunks_and_a_rewritten_one_from_its_start(tmp_path):
    log = tmp_path / "server.log"
    log.write_bytes(b"x" * (BACKLOG_BYTES + 5000))
    data, offset, skipped = read_log(log, -1)                   # the panel opens: only the newest bytes
    assert skipped == 5000 and len(data) == min(CHUNK_BYTES, BACKLOG_BYTES)
    rest, offset, _ = read_log(log, offset, limit=10 ** 6)
    assert offset == log.stat().st_size and len(data) + len(rest) == BACKLOG_BYTES
    log.write_bytes(b"restarted\n")                             # the process was started again
    assert read_log(log, offset) == (b"restarted\n", 10, 0)
    assert read_log(tmp_path / "missing.log", 0) == (b"", 0, 0)


def test_only_local_addresses_are_offered_for_a_preview(tmp_path):
    text = ("\x1b[32m  ➜  Local:   \x1b[1mhttp://localhost:5173/\x1b[0m\n  Network: http://192.168.1.20:5173/\n"
            "Serving on http://0.0.0.0:8000. Docs at https://example.com/x and http://127.0.0.1:9000/app?x=1,\n"
            "again http://localhost:5173/ and http://[::1]:3000/")
    assert local_urls(text) == ["http://localhost:5173/", "http://localhost:8000", "http://127.0.0.1:9000/app?x=1",
                                "http://[::1]:3000/"]
    assert local_urls("http://localhost.evil.com/ http://127.0.0.10/ ftp://localhost/") == []
    log = tmp_path / "dev.log"
    log.write_text("ready on http://127.0.0.1:4321\n" + "noise\n" * 20000)
    assert log_urls(log) == ["http://127.0.0.1:4321"]


def test_the_person_s_commands_reach_the_agent_once_as_a_short_note():
    manager = shell_sessions.ShellSessionManager()
    for number in range(MAX_USER_RUNS + 2):
        manager.note_user_run("c", UserRun(f"echo {number}", 0, f"{number}\n"))
    runs = manager.take_user_runs("c")
    assert [run.command for run in runs] == [f"echo {n}" for n in range(2, MAX_USER_RUNS + 2)]   # the newest kept
    assert manager.take_user_runs("c") == []                    # told once
    output = "\n".join(f"line {n}" for n in range(30)) + "\n\x1b[31mFAIL\x1b[0m src/a.test.js"
    note = user_run_note(UserRun("npm   test", 1, output, "/project"))
    assert note.startswith("[Terminal] the user ran: npm test in /project (exit 1, last lines: ")
    assert note.endswith("line 25 | line 26 | line 27 | line 28 | line 29 | FAIL src/a.test.js)") and "\x1b" not in note
    assert user_run_note(UserRun("sleep 999", None, "")) == "[Terminal] the user ran: sleep 999 (timed out, no output)"
