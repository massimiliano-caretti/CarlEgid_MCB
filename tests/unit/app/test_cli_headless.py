"""
The headless flags of the `carlegid` command (integrations/cli/carlegid_cli/headless.py) against an in-memory engine
transport (EngineClient with its HTTP layer replaced: no server, no socket):
  - --allowed-tools / --disallowed-tools: names or Claude Code rules, repeatable or comma / space separated, sent as
    the request's permission_rules; --permission-mode ask | accept_edits | plan | full mapped to the request fields;
  - --system-prompt / --append-system-prompt as one system_prompt_append, sent with EVERY message of a chat (the
    prompt cache); --max-turns as max_steps; nothing at the defaults (the request of before);
  - --cwd (the folder and the code project), --resume ID (the chat), --output-format text | json | stream-json;
  - exit codes: 0, 1 (error), 2 (denied, or a usage error).
"""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parents[3] / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import app, client as client_module, headless  # noqa: E402

from tests.support.in_memory_engine import DENIED, InMemoryEngine  # noqa: E402  (the shared transport)


@pytest.fixture()
def engine(tmp_path, monkeypatch):
    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "cli.json")
    monkeypatch.delenv("CARLEGID_TOKEN", raising=False)
    fake = InMemoryEngine()
    monkeypatch.setattr(app, "EngineClient", lambda url, token=None: fake)
    monkeypatch.chdir(tmp_path)
    return fake


def run_cli(*argv: str, inputs: list[str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    lines = iter(inputs or [])

    def input_fn(_prompt):
        try:
            return next(lines)
        except StopIteration:
            raise EOFError from None
    try:
        code = app.main([*argv, "--engine", "http://engine.test"], stdin=io.StringIO(""), stdout=out, stderr=err,
                        prompter=None, input_fn=input_fn)
    except SystemExit as exc:                       # argparse usage errors
        code = exc.code
    return code, out.getvalue(), err.getvalue()


# --------------------------------------------------------------------------- #
# Rules and permission modes
# --------------------------------------------------------------------------- #

def test_rules_are_split_outside_parentheses():
    assert headless.split_rules(["Bash(git status:*),Read", "WebFetch(domain:a.com) Bash(git commit -m a,b)",
                                 "Read"]) == ["Bash(git status:*)", "Read", "WebFetch(domain:a.com)",
                                              "Bash(git commit -m a,b)"]
    assert headless.split_rules(None) == []


def test_defaults_send_the_request_of_before(engine):
    code, out, _ = run_cli("ask", "what is 6x7")
    assert code == 0 and "The answer is 42." in out
    body = engine.chats[0]
    assert not {"permission_rules", "plan_mode", "full_access", "system_prompt_append", "max_steps"} & set(body)


def test_allowed_and_disallowed_tools_become_request_rules(engine):
    code, _, _ = run_cli("ask", "--allowed-tools", "Bash(git status:*),Read", "--disallowedTools", "WebFetch",
                         "--disallowed-tools", "Bash(git push:*)", "hi")
    assert code == 0
    assert engine.chats[0]["permission_rules"] == {"allow": ["Bash(git status:*)", "Read"],
                                                   "deny": ["WebFetch", "Bash(git push:*)"]}


@pytest.mark.parametrize("mode, expected", [
    ("plan", {"plan_mode": True}),
    ("full", {"full_access": True}),
    ("accept_edits", {"permission_rules": {"allow": list(headless.ACCEPT_EDITS_RULES), "deny": []}}),
    ("ask", {}),
])
def test_permission_modes_map_to_the_request_fields(engine, mode, expected):
    assert run_cli("ask", "--permission-mode", mode, "hi")[0] == 0
    body = engine.chats[0]
    sent = {key: body[key] for key in ("plan_mode", "full_access", "permission_rules") if key in body}
    assert sent == expected


def test_system_prompts_and_max_turns(engine):
    code, _, _ = run_cli("ask", "--system-prompt", "Answer in one line.", "--append-system-prompt", "No emojis.",
                         "--max-turns", "4", "hi")
    assert code == 0
    assert engine.chats[0]["system_prompt_append"] == "Answer in one line.\n\nNo emojis."
    assert engine.chats[0]["max_steps"] == 4


def test_the_repl_sends_the_same_instructions_with_every_message(engine):
    code, _, _ = run_cli("chat", "--append-system-prompt", "Be terse.", inputs=["first", "second"])
    assert code == 0 and len(engine.chats) == 2
    assert {body["system_prompt_append"] for body in engine.chats} == {"Be terse."}      # prompt cache kept


def test_wrong_values_are_usage_errors(engine):
    assert run_cli("ask", "--max-turns", "0", "hi")[0] == 2
    assert run_cli("ask", "--permission-mode", "yolo", "hi")[0] == 2
    assert run_cli("ask", "--cwd", "/no/such/folder", "hi")[0] == 2
    assert engine.chats == []


# --------------------------------------------------------------------------- #
# Folder, chat, output formats, exit codes
# --------------------------------------------------------------------------- #

def test_cwd_moves_there_and_becomes_the_code_folder(engine, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    code, _, err = run_cli("run", "--cwd", str(project), "fix the tests")
    assert code == 0, err
    assert Path(os.getcwd()) == project.resolve()
    patches = [body for method, path, body in engine.requests if method == "PATCH"]
    assert patches == [{"code_folder": str(project.resolve())}]


def test_resume_continues_the_chat(engine):
    assert run_cli("ask", "--resume", "c-old-7", "and now?")[0] == 0
    assert engine.chats[0]["conversation_id"] == "c-old-7"
    assert not any(path == "/api/conversations" for _, path, _ in engine.requests)       # no new chat


def test_output_format_json_prints_one_result_object(engine):
    code, out, _ = run_cli("ask", "--output-format", "json", "hi")
    assert code == 0
    lines = out.strip().splitlines()
    assert len(lines) == 1
    result = json.loads(lines[0])
    assert result["type"] == "result" and result["result"] == "The answer is 42."
    assert result["conversation_id"] == "c-1" and result["exit_code"] == 0 and result["is_error"] is False
    assert result["stats"] == {"elapsed_s": 3, "output_tokens": 12}


def test_the_json_result_is_the_last_saved_answer_not_every_steps_tokens(engine):
    engine.script = [{"type": "token", "text": "First draft:"},
                     {"type": "message_end", "message": {"id": "m1", "content": "First draft:"}},
                     {"type": "tool_call", "name": "read_file", "arguments": {"path": "calc.py"}},
                     {"type": "token", "text": "## Review\nThe loop skips the first value."},
                     {"type": "message_end", "message": {"id": "m2",
                                                         "content": "## Review\nThe loop skips the first value."}}]
    code, out, _ = run_cli("ask", "--output-format", "json", "review")      # live 2026-12-09: "draft:## Review"
    assert code == 0 and json.loads(out)["result"] == "## Review\nThe loop skips the first value."


def test_output_format_stream_json_is_the_events_as_json_lines(engine):
    code, out, _ = run_cli("ask", "--output-format", "stream-json", "hi")
    assert code == 0
    events = [json.loads(line) for line in out.strip().splitlines()]
    assert [event["type"] for event in events] == ["conversation", "token", "message_end", "activity", "done"]


def test_exit_codes_denied_and_error(engine):
    engine.script = list(DENIED)
    code, out, _ = run_cli("ask", "--output-format", "json", "push it")
    assert code == 2 and json.loads(out)["denied"] is True and json.loads(out)["exit_code"] == 2
    engine.script = [{"type": "error", "text": "Ollama is not reachable"}]
    code, out, _ = run_cli("ask", "--output-format", "json", "hi")
    assert code == 1 and json.loads(out)["error"] == "Ollama is not reachable"
