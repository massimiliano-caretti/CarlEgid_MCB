"""
Regression tests of the agent-loop review fixes (docs/CODE_REVIEW_2026-10-06.md): one definition of the file-changing
tools (H14), honest shell test evidence (H12), tool-call parsing (M16, M17), instruction packs (M18), deep research
(M19), tool selection (M20), fix rounds after a question (M21), resume after a second crash (M22), attempts log (M23),
dirsteer worker start (M24), malformed arguments (M47), verification levels from YAML (M30) and the LOW items.
Multi-turn checks go through the real ChatRunner with a fake model (no Ollama, no GPU).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolResult

MODEL = "m-fixes"
PASS_OUTPUT = "Tests (pytest): ALL PASSED - 3 passed, 0 failed, 0 errors, 0 skipped"


def run(coro):
    return asyncio.run(coro)


def edit_result(path: Path, before: str, after: str) -> ToolResult:
    result = ToolResult(f"Replaced in {path.name}")
    result.edit_texts = (path, before, after)
    return result


# --------------------------------------------------------------------------- #
# H14: one shared definition of the file-changing tools
# --------------------------------------------------------------------------- #

def test_one_definition_of_file_changing_tools(tmp_path):
    from engine.agents.loop import agent_loop
    from engine.agents.strategy import attempts
    from engine.agents.modes import debug_mode
    from engine.agents.modes.edits import FILE_CHANGING_TOOLS, changed_paths, is_file_change
    from engine.agents.review import evidence_port
    from engine.coding.verification import loop_hooks

    for module in (agent_loop, attempts, debug_mode, evidence_port, loop_hooks):
        assert {"replace_symbol", "refactor"} <= set(module.EDITING_TOOLS), module.__name__
    assert {"edit_file", "multi_edit", "write_file"} <= FILE_CHANGING_TOOLS
    assert is_file_change("replace_symbol", ToolResult("ok"))
    assert not is_file_change("replace_symbol", ToolResult.failure("symbol not found"))
    preview = ToolResult("PREVIEW (nothing written)")
    preview.changed_files = []
    assert not is_file_change("refactor", preview)                       # a preview writes nothing
    applied = ToolResult("Renamed")
    applied.changed_files = [tmp_path / "a.py", tmp_path / "b.py"]
    assert is_file_change("refactor", applied)
    assert changed_paths("refactor", {}, applied) == [tmp_path / "a.py", tmp_path / "b.py"]
    assert is_file_change("some_new_tool", edit_result(tmp_path / "c.py", "a", "b"))   # any tool with edit_texts
    assert changed_paths("replace_symbol", {"path": "x.py"}, edit_result(tmp_path / "c.py", "a", "b")) == [tmp_path / "c.py"]
    assert changed_paths("write_file", {"path": "x.py"}, ToolResult("ok")) == [Path("x.py")]


def _session(root: Path, tmp_path: Path, level: str = "light"):
    from engine.coding.verification.session import VerificationSession

    return VerificationSession(root, level=level, python=sys.executable, store_dir=tmp_path / "store",
                               work_dir=tmp_path / "work")


def _project(root: Path) -> Path:
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "util.py").write_text("X = 1\n")
    (root / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    return root


def test_verification_counts_replace_symbol_and_refactor_as_edits(tmp_path):
    from engine.coding.verification.loop_hooks import observe

    root = _project(tmp_path / "proj")
    session = _session(root, tmp_path)
    loop = SimpleNamespace(verification=session, add_note=lambda text: None, _ctx=SimpleNamespace(code_root=root))
    observe(loop, {"name": "replace_symbol", "arguments": {"path": "calc.py", "symbol": "add"}},
            edit_result(root / "calc.py", "a", "b"))
    assert session.generation == 1 and "calc.py" in session.changed
    preview = ToolResult("PREVIEW")
    preview.changed_files = []
    observe(loop, {"name": "refactor", "arguments": {"path": "calc.py"}}, preview)
    assert session.generation == 1                                       # preview: nothing changed
    applied = ToolResult("Renamed")
    applied.changed_files = [root / "calc.py", root / "util.py"]
    observe(loop, {"name": "refactor", "arguments": {}}, applied)
    assert session.generation == 3 and "util.py" in session.changed
    session.cleanup()


def test_review_evidence_tests_before_a_replace_symbol_are_stale():
    from engine.agents.review.evidence_port import collect_evidence

    # The loop records which calls changed files (any tool with edit_texts / changed_files)
    loop = SimpleNamespace(tool_log=[("run_tests", True), ("replace_symbol", True)], tool_outputs=[PASS_OUTPUT, "ok"],
                           edit_log_indexes={1})
    evidence = collect_evidence(loop)
    assert evidence.edits == 1 and not evidence.tests_after_last_change
    # A refactor preview is not an edit: the run stays the last word
    loop = SimpleNamespace(tool_log=[("run_tests", True), ("refactor", True)], tool_outputs=[PASS_OUTPUT, "PREVIEW"],
                           edit_log_indexes=set())
    assert collect_evidence(loop).tests_after_last_change


def test_attempts_log_replace_symbol_and_passing_run_tests():
    from engine.agents.strategy.attempts import AttemptsLog

    log = AttemptsLog()
    log.observe({"name": "replace_symbol", "arguments": {"path": "calc.py", "symbol": "add", "new_code": "def add(): ..."}},
                edit_result(Path("calc.py"), "old", "new"))
    assert log._edits == 1 and log.attempts[-1].kind == "edit" and "(add)" in log.attempts[-1].target
    preview = ToolResult("PREVIEW")
    preview.changed_files = []
    log.observe({"name": "refactor", "arguments": {"path": "calc.py"}}, preview)
    assert log._edits == 1
    # M23: "12 passed, 0 failed" is a passing run, never logged as FAILED
    log.observe({"name": "run_tests", "arguments": {}},
                ToolResult("Tests (pytest): ALL PASSED - 12 passed, 0 failed, 0 errors, 0 skipped"))
    assert log.attempts[-1].ok and "FAILED" not in log.attempts_text()
    log.observe({"name": "run_tests", "arguments": {}},
                ToolResult("Tests (pytest): THERE ARE FAILURES - 11 passed, 1 failed, 0 errors, 0 skipped", ok=False))
    assert not log.attempts[-1].ok and "FAILED (1 failing)" in log.attempts_text()


def test_task_recorder_patch_event_for_replace_symbol(tmp_path):
    from engine.agents.runs.task_store import TaskRecorder

    recorder = TaskRecorder(None, "run-1", "chat-1")
    target = tmp_path / "calc.py"
    recorder.tool_started({"id": "c1", "name": "replace_symbol", "arguments": {}})
    recorder.tool_finished({"id": "c1", "name": "replace_symbol", "arguments": {"symbol": "add"}},
                           edit_result(target, "def add():\n    return 1\n", "def add():\n    return 2\n"))
    patches = [e for e in recorder._events if e["kind"] == "patch"]
    assert patches and "+    return 2" in patches[0]["data"]["diff"] and patches[0]["data"]["added"] == 1


# --------------------------------------------------------------------------- #
# H12: shell commands that only mention a test runner are not test runs
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("command, kind, reliable", [
    ("pytest -q", "test", True),
    ("grep -rn pytest .", "", True),
    ("pip install pytest", "", True),
    ("pytest --collect-only", "", True),
    ("python -m pytest --co -q", "", True),
    ("echo 'run pytest later'", "", True),
    ("git log --grep=pytest", "", True),
    ("cd app && FOO=1 uv run pytest -x", "test", True),
    ("timeout 60 nice -n 19 python3 -m pytest tests", "test", True),
    (".venv/bin/pytest tests/test_x.py", "test", True),
    ("python -m pytest -q | tail -5", "test", False),
    ("set -o pipefail; pytest | tail", "test", True),
    ("pytest; echo done", "test", False),
    ("pytest || true", "test", False),
    ("cargo test 2>&1 | head", "test", False),
    ("npm test", "test", True),
    ("npx jest", "test", True),
    ("ruff check . && pytest", "test", True),
    ("ruff check .", "lint", True),
    ("npm run build", "build", True),
])
def test_shell_command_classification(command, kind, reliable):
    from engine.coding.verification.loop_hooks import classify_shell_run

    found = classify_shell_run(command)
    assert found.kind == kind
    if kind:
        assert found.exit_code_reliable is reliable


def test_shell_records_need_counts_or_a_failing_exit_code():
    from engine.coding.verification.loop_hooks import run_counts, shell_record

    assert shell_record("grep -rn pytest .", 0, "tests/x.py: import pytest") is None
    assert shell_record("pytest -q", 0, "all good") is None                  # unknown: no counts, exit 0
    failing = shell_record("pytest -q", 1, "boom")
    assert failing is not None and not failing.ok                           # its own non-zero exit code
    piped = shell_record("pytest | tail -3", 0, "=== 1 failed, 2 passed in 0.1s ===")
    assert piped is not None and not piped.ok and piped.counts["failed"] == 1   # tail's 0 is not pytest's
    assert shell_record("pytest | tail -3", 1, "no summary") is None         # the code is tail's: unknown
    passed = shell_record("python -m pytest -q", 0, "......\n6 passed in 0.12s")
    assert passed is not None and passed.ok and passed.executed == 6
    assert run_counts("Ran 4 tests in 0.01s\n\nFAILED (failures=1)") == {"passed": 3, "failed": 1, "errors": 0, "skipped": 0}
    assert run_counts("Tests:       1 failed, 2 passed, 3 total")["failed"] == 1


def test_shell_runs_do_not_satisfy_the_impact_debounce(tmp_path):
    from engine.coding.verification.loop_hooks import observe

    root = _project(tmp_path / "proj")
    session = _session(root, tmp_path)
    loop = SimpleNamespace(verification=session, add_note=lambda text: None, _ctx=SimpleNamespace(code_root=root))
    observe(loop, {"name": "edit_file", "arguments": {"path": "calc.py"}}, ToolResult("ok"))
    assert session.impact_due
    observe(loop, {"name": "run_shell", "arguments": {"command": "grep -rn pytest ."}}, ToolResult("Exit code: 0\nx"))
    assert not session.evidence.records                                     # a mention is not a run
    observe(loop, {"name": "run_shell", "arguments": {"command": "pytest tests/test_calc.py"}},
            ToolResult("Exit code: 0\n1 passed in 0.01s"))
    assert [r.source for r in session.evidence.records] == ["shell"]
    assert session.impact_due                                               # still due: shell ran any subset
    session.cleanup()


# --------------------------------------------------------------------------- #
# M16 / M17: tool-call parsing
# --------------------------------------------------------------------------- #

def test_malformed_tool_calls_are_repaired_or_flagged_never_raised():
    from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY, parse_arguments, parse_text_tool_calls

    assert INVALID_ARGUMENTS_KEY in parse_arguments(["a", "b"])
    assert INVALID_ARGUMENTS_KEY in parse_arguments(42)
    assert parse_arguments(None) == {}
    assert INVALID_ARGUMENTS_KEY in parse_arguments("{[1]: 2}")             # literal_eval TypeError
    assert parse_text_tool_calls('<tool_call>{"name": ["read_file"], "arguments": {}}</tool_call>', {"read_file"})[0] == []
    assert parse_text_tool_calls('{"name": ["read_file"], "arguments": {}}', {"read_file"})[0] == []
    calls, _ = parse_text_tool_calls('<tool_call>{"name": "read_file", "arguments": [1, 2]}</tool_call>', {"read_file"})
    assert INVALID_ARGUMENTS_KEY in calls[0]["arguments"]


def test_xml_tool_call_values_follow_the_schema():
    from engine.agents.loop.tool_call_repair import parse_text_tool_calls

    schemas = {"write_file": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}},
               "read_file": {"type": "object", "properties": {"path": {"type": "string"},
                                                              "start_line": {"type": "integer"},
                                                              "verbose": {"type": "boolean"}}}}
    content = '{"a": 1, "b": [true, null]}\n'
    text = f"<function=write_file>\n<parameter=path>\ndata.json\n</parameter>\n<parameter=content>\n{content}\n</parameter>\n</function>"
    calls, _ = parse_text_tool_calls(text, set(schemas), schemas)
    assert calls[0]["arguments"] == {"path": "data.json", "content": content}   # JSON text and trailing newline kept
    text = ("<function=read_file><parameter=path>1e3</parameter><parameter=start_line>\n12\n</parameter>"
            "<parameter=verbose>true</parameter></function>")
    calls, _ = parse_text_tool_calls(text, set(schemas), schemas)
    assert calls[0]["arguments"] == {"path": "1e3", "start_line": 12, "verbose": True}
    calls, _ = parse_text_tool_calls("<function=read_file><parameter=start_line>12</parameter></function>", {"read_file"})
    assert calls[0]["arguments"] == {"start_line": "12"}                    # no schema: strings stay strings


# --------------------------------------------------------------------------- #
# M18 + LOW: instruction packs
# --------------------------------------------------------------------------- #

def test_bad_instruction_packs_are_skipped_and_crlf_packs_load(tmp_path):
    from engine.agents.prompts.instruction_packs import InstructionPackLibrary

    builtin, user = tmp_path / "builtin", tmp_path / "user"
    builtin.mkdir()
    user.mkdir()
    (builtin / "good.md").write_bytes(b"---\r\nname: good\r\ndescription: Good pack\r\ntriggers: slides\r\n---\r\nDo it well.\r\n")
    (user / "latin.md").write_bytes("---\nname: latin\ndescription: caf\xe9\n---\nbody\n".encode("latin-1"))
    (user / "list.md").write_text("---\n- a\n- b\n---\nbody\n")
    (user / "regex.md").write_text("---\nname: regex\ntriggers: '('\n---\nbody\n")
    library = InstructionPackLibrary(builtin, user)
    names = [pack.name for pack in library.list()]
    assert "good" in names and "list" not in names and "regex" not in names
    assert library.match("make slides")[0].content == "Do it well."


# --------------------------------------------------------------------------- #
# M19 + LOW: deep research
# --------------------------------------------------------------------------- #

def test_deep_research_odd_link_and_query_json():
    import httpx

    from engine.agents.specialists.deep_research import DeepResearcher

    class Client:
        async def get(self, url):
            raise httpx.InvalidURL("Invalid non-printable ASCII character in URL")

    assert run(DeepResearcher.fetch_page(Client(), "http://exa\x01mple.com")) == ("", "", [])
    text = 'Plan {"note": "x"} then {"queries": ["a", "b"]} and {"other": 1}'
    assert DeepResearcher._queries_of(text) == ["a", "b"]
    assert DeepResearcher._queries_of("no json here") == []


# --------------------------------------------------------------------------- #
# M20: tool selection
# --------------------------------------------------------------------------- #

def test_sticky_tool_list_relative_to_the_base_set_and_keyword_boundaries():
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, KEYWORD_TOOLS, ToolSelector

    selector = ToolSelector.__new__(ToolSelector)
    selector._sticky, selector._enabled = {}, {}
    base = list(CODING_TOOLS)
    first = selector._sticky_selection("c", base, essential=set(base), base_size=len(base))
    selector.remember_enabled("c", ["probe_function"])
    second = selector._sticky_selection("c", base + ["git_log"], essential=set(base) | {"git_log"}, base_size=len(base))
    assert second[:len(first)] == first and "git_log" in second and "probe_function" in second   # appended, not reset
    many = [f"extra_{i}" for i in range(20)]
    third = selector._sticky_selection("c", base + many, essential=set(base) | set(many), base_size=len(base))
    assert "probe_function" in third                                        # find_tools tools survive a reset

    def tools_for(text):
        return {tool for pattern, tools in KEYWORD_TOOLS if __import__("re").search(pattern, text.lower()) for tool in tools}

    for text, unwanted in (("start the tests", "extract_archive"), ("give me a risposta", "read_email"),
                           ("change my password", "create_document"), ("the pipeline is slow", "install_package"),
                           ("an animal picture", "generate_video")):
        assert unwanted not in tools_for(text), text
    assert "extract_archive" in tools_for("unpack this tar file") and "read_email" in tools_for("leggi la posta")
    assert "install_package" in tools_for("pip install requests") and "create_document" in tools_for("a word document")


# --------------------------------------------------------------------------- #
# M21: no fix round over a question to the user
# --------------------------------------------------------------------------- #

def test_no_fix_round_after_the_agent_asked_the_user(tmp_path):
    from engine.agents.review.coordinator import review_coding_turn

    class Loop:
        def __init__(self):
            self.tool_log, self.tool_outputs, self.notes = [], [], []
            self.runs, self.closed_by_system = 0, False
            self.output_tokens, self.eval_seconds = 0, 0.0
            self.modified_files, self.requirements, self.verification = [tmp_path / "calc.py"], None, None

        def add_note(self, text):
            self.notes.append(text)

        async def run(self):
            self.runs += 1
            self.closed_by_system = True                  # the fix round ended with ask_user
            return "Which behaviour do you want for zero?"

    async def failing_verify(*args, **kwargs):
        return ["test_calc.py::test_div fails"]

    async def emit(event):
        pass

    services = SimpleNamespace(conversations=SimpleNamespace(list_messages=lambda cid: []),
                               working_memory=SimpleNamespace(get=lambda cid: ""))
    context = SimpleNamespace(conversation_id="chat-1", services=services, project_root=tmp_path, code_root=tmp_path)
    loop = Loop()
    outcome = run(review_coding_turn(loop, context, user_text="x", final_text="f", model_name="m", level="standard",
                                     emit=emit, verify=failing_verify, diff_fn=lambda ctx: "",
                                     ripple_fn=lambda *a, **k: None))
    assert loop.runs == 1 and outcome.final_text == "Which behaviour do you want for zero?"


# --------------------------------------------------------------------------- #
# M22: resume after a second crash keeps the first run's side effects
# --------------------------------------------------------------------------- #

def test_resume_carries_side_effects_and_compactions_into_the_new_run():
    from engine.agents.runs.task_store import TaskRecorder, restore_into_loop

    effect = {"tool": "send_email", "arguments": "{}", "signature": "send_email:abc", "ok": True, "result": "sent"}
    pending = {"tool": "git_push", "arguments": "{}", "signature": "git_push:def", "started_at": "2026-10-06T10:00:00"}
    saved = {"state": {"side_effects": [effect], "pending_side_effects": [pending],
                       "compaction": {"summaries": ["Goal: send the report"], "count": 1}}}
    loop = SimpleNamespace(attempts=None, debug=None, requirements=None, _ctx=SimpleNamespace(conversation_id="c"))
    recorder = TaskRecorder(None, "run-2", "c")
    restore_into_loop(loop, saved, recorder)
    # What the second run writes durably still lists the first run's actions (a second crash must not forget them)
    assert recorder._extra["side_effects"] == [effect]
    assert [e["signature"] for e in recorder._extra["pending_side_effects"]] == ["git_push:def"]
    assert recorder._extra["compaction"]["summaries"] == ["Goal: send the report"]
    assert "send_email:abc" in loop.completed_actions and "git_push:def" in loop.unknown_outcome_actions


# --------------------------------------------------------------------------- #
# M24: a cancelled steering start never leaves an orphan worker
# --------------------------------------------------------------------------- #

def test_dirsteer_start_cancelled_stops_the_worker(tmp_path, monkeypatch):
    from engine.llm.activation_steering import backend as steer_backend

    stopped = []

    class Worker:
        def __init__(self, *args, **kwargs):
            self.started = False

        def start(self):
            self.started = True

        async def wait_ready(self, timeout):
            await asyncio.sleep(30)                       # the turn is stopped while the worker starts

        async def stop(self):
            stopped.append(self)

    monkeypatch.setattr(steer_backend, "WorkerProcess", Worker)
    backend = steer_backend.SteeringBackend.__new__(steer_backend.SteeringBackend)
    backend._lock = asyncio.Lock()
    backend._worker, backend._worker_model = None, None
    backend._settings = SimpleNamespace(port=0, startup_timeout_s=5)
    backend._data_dir = tmp_path

    async def probe():
        return {"ok": True, "python": sys.executable}

    async def plan_load(item):
        return "cpu", "off"                               # (device, steering.nf4_keep_bf16 mode)

    backend.probe, backend.plan_load = probe, plan_load
    item = SimpleNamespace(name="steered", worker_spec=lambda device: {})

    async def scenario():
        task = asyncio.create_task(backend._ensure_worker(item))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert len(stopped) == 1 and backend._worker is None


# --------------------------------------------------------------------------- #
# M30: unquoted `off` in YAML
# --------------------------------------------------------------------------- #

def test_yaml_off_means_off():
    from engine.agents.review.levels import OFF, resolve_level
    from engine.coding.verification.loop_hooks import verification_level

    settings = SimpleNamespace(agent=SimpleNamespace(verification=False))
    assert resolve_level(None, None, settings) == OFF
    assert verification_level(SimpleNamespace(verification=False)) == "off"
    assert resolve_level(None, None, SimpleNamespace(agent=SimpleNamespace(verification=None))) == "standard"


# --------------------------------------------------------------------------- #
# LOW items
# --------------------------------------------------------------------------- #

def test_result_verifier_verdicts():
    from engine.agents.review.verdict import parse_model_verdict

    verdict = parse_model_verdict('{"ok": "false", "problems": "the chart is missing"}')
    assert verdict.failed and verdict.problems == ("the chart is missing",)
    assert parse_model_verdict('{"ok": true, "problems": []}').passed
    assert not parse_model_verdict("no json").verified          # unreadable: could not verify, never ok (audit #4)


def test_steered_text_stream_never_stalls_on_a_re_decoding_change(monkeypatch):
    import importlib
    from unittest.mock import MagicMock

    if "engine.llm.activation_steering.steer_core" not in sys.modules:
        try:
            import torch  # noqa: F401
        except ImportError:                               # the worker environment is not needed for TextStream
            monkeypatch.setitem(sys.modules, "torch", MagicMock())
            monkeypatch.delitem(sys.modules, "engine.llm.activation_steering.steer_core", raising=False)
    TextStream = importlib.import_module("engine.llm.activation_steering.steer_core").TextStream
    if isinstance(sys.modules.get("torch"), MagicMock):
        monkeypatch.delitem(sys.modules, "engine.llm.activation_steering.steer_core", raising=False)

    class Tokenizer:
        """Token 1 alone renders " Hello"; with more tokens after it the leading space disappears."""
        pieces = {1: " Hello", 2: " world", 3: "!", 4: b"\xe2\x82".decode("utf-8", "replace"), 5: "€"}

        def decode(self, ids, skip_special_tokens=True):
            if ids == [4]:
                return "�"
            if ids == [4, 5] or ids == [3, 4, 5]:
                return ("!" if ids[0] == 3 else "") + "€"
            text = "".join(self.pieces[i] for i in ids if i != 4)
            return text.lstrip() if len(ids) > 1 and ids[0] == 1 else text

    stream = TextStream(Tokenizer())
    out = "".join(stream.push(token) for token in (1, 2, 3, 4, 5)) + stream.flush()
    assert out.startswith(" Hello") and "world" in out and out.endswith("€")


def test_mixed_embedding_dimensions_do_not_break_recall():
    from engine.agents.virtual_context.retrieval import hybrid_rank

    embedded = {1: np.ones(4, dtype=np.float32).tobytes(), 2: np.ones(8, dtype=np.float32).tobytes()}
    ranked = hybrid_rank([(1, 2.0), (2, 1.0)], embedded, [1.0, 1.0, 1.0, 1.0])
    assert [chunk for chunk, _ in ranked] == [1, 2]


def test_heavy_mode_closes_the_stream_on_stop():
    from engine.agents.strategy.heavy_mode import HeavyMode

    closed = []

    class Stream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.sleep(30)

        async def aclose(self):
            closed.append(True)

    async def emit(event):
        pass

    heavy = HeavyMode(lambda *a, **k: Stream(), "m", emit, None)

    async def scenario():
        task = asyncio.create_task(heavy._generate([], None, None, {}, stream_to_user=False))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    run(scenario())
    assert closed == [True]


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner: M47, Stop with several calls, ask_user, turn note, "Answer ready"
# --------------------------------------------------------------------------- #

class ChatModel:
    """Fake Ollama: steps follow a per-turn script, then a final text."""

    def __init__(self):
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []
        self.on_call = None

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(json.loads(json.dumps(messages, default=str)))
        chunk = self.scripts.pop(0) if self.scripts else {"message": {"content": "Done."}, "done": True}
        hook = self.on_call

        async def stream():
            if hook is not None:
                await hook(messages)
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def calls_of(*calls) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": n, "arguments": a}} for n, a in calls]},
            "done": True}


class StrictTool(Tool):
    """permission_summary / requires_confirmation assume a list of recipients (like send_email)."""
    name, group, read_only = "notify_people", "code", False
    description = "Notifies people."
    input_schema = {"type": "object", "properties": {"to": {"type": "array", "items": {"type": "string"}}}}

    def permission_summary(self, arguments):
        return "Notify " + ", ".join(arguments["to"])

    def requires_confirmation(self, arguments, context):
        return any(address.endswith("@external") for address in arguments["to"])

    async def run(self, arguments, context):
        return ToolResult(f"notified {len(arguments['to'])}")


class SlowTool(Tool):
    name, group, read_only = "slow_step", "code", False
    description = "A slow step."
    input_schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    started = None

    async def run(self, arguments, context):
        SlowTool.started.set()
        await asyncio.sleep(30)
        return ToolResult("done")


def offline_runner(services, tools):
    from engine.agents.chat.runner import ChatRunner

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=8192)
    fake = ChatModel()
    for tool in tools:
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def select(*args, **kwargs):
        return [services.tools.get(tool.name) for tool in tools]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    for tool in tools:
        services.permissions.set_policy(tool.name, "auto")
    return ChatRunner(services), fake


async def drain(stream):
    return [json.loads(sse[6:]) async for sse in stream]


def tool_messages(services, conversation_id):
    return [m for m in services.conversations.list_messages(conversation_id) if m["role"] == "tool"]


def test_malformed_argument_types_are_a_tool_error_not_a_crashed_turn(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services, [StrictTool()])

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        cid = conversation["id"]
        # (a number for the list would be converted by the central argument coercion: a boolean is a real mistake)
        fake.scripts = [calls_of(("notify_people", {"to": True})),calls_of(("notify_people", {"to": ["ann"]})),
                        {"message": {"content": "Ann was notified."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Notify Ann", model=MODEL,
                                                               language="en")))
        fake.scripts = [{"message": {"content": "Yes, Ann."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Who?", model=MODEL,
                                                                language="en")))
        return cid, first, second

    cid, first, second = run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    results = tool_messages(services, cid)
    assert not results[0]["tool_ok"] and "invalid arguments for notify_people" in results[0]["content"]
    assert results[1]["tool_ok"] and results[1]["content"] == "notified 1"
    assert any("Yes, Ann." in (m.get("content") or "") for m in services.conversations.list_messages(cid))


def test_stop_during_call_k_of_n_closes_every_call_and_no_answer_ready(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services, [SlowTool()])
    notified = []
    runner._notify_finished = lambda cid, user: notified.append(cid)

    async def scenario():
        SlowTool.started = asyncio.Event()
        conversation = services.conversations.create_conversation(model=MODEL)
        cid = conversation["id"]
        fake.scripts = [calls_of(("slow_step", {"n": 1}), ("slow_step", {"n": 2}), ("slow_step", {"n": 3}))]
        stream = runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Do three steps", model=MODEL,
                                                    language="en"))
        first_event = await stream.__anext__()                   # the turn is running; nobody keeps listening
        await stream.aclose()
        await asyncio.wait_for(SlowTool.started.wait(), 10)
        task = runner._active[cid]
        assert runner.stop(cid)
        await asyncio.wait({task}, timeout=10)
        await asyncio.sleep(0)
        fake.scripts = [{"message": {"content": "Second turn works."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Hi again", model=MODEL,
                                                                language="en")))
        return cid, first_event, second

    cid, _first_event, second = run(scenario())
    results = tool_messages(services, cid)
    assert len(results) == 3 and all(not m["tool_ok"] for m in results)      # every saved call has its result
    assert second[-1]["type"] == "done" and not [e for e in second if e["type"] == "error"]
    # The second turn's request sent a complete transcript (each assistant tool call followed by its result)
    last_request = fake.calls[-1]
    assistant = next(m for m in last_request if m["role"] == "assistant" and m.get("tool_calls"))
    position = last_request.index(assistant)
    assert [m["role"] for m in last_request[position + 1:position + 4]] == ["tool", "tool", "tool"]
    assert notified == []                                               # never "Answer ready" for a stopped turn


def test_early_interjection_does_not_carry_the_turn_note(services):
    from engine.agents.runs.transcripts import PersistentTranscript, load_turn_notes

    cid = services.conversations.create_conversation(model=MODEL)["id"]
    request = services.conversations.add_message(cid, "user", "Refactor calc.py")
    transcript = PersistentTranscript(services, cid)                    # turn start
    services.conversations.add_message(cid, "user", "also keep the old name")   # interjection before step 1
    transcript.set_turn_note("[Context of the turn] time: 10:00")
    notes = load_turn_notes(services.database, cid)
    assert list(notes) == [request["id"]]


def test_question_to_the_user_ends_the_coding_turn_and_reply_reserve_matches_the_loop(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.llm.context.context_builder import expected_reply_tokens

    project = tmp_path / "proj"
    project.mkdir()
    (project / "calc.py").write_text("def div(a, b):\n    return a / b\n")
    tools = [services.tools.get("read_file"), services.tools.get("write_file"), services.tools.get("ask_user")]
    runner, fake = offline_runner(services, tools)
    thinking_model = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=8192)

    async def get_model(name):
        return thinking_model if name == MODEL else None

    services.models.get = get_model
    question = "Should div(1, 0) return None or raise?"

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        cid = conversation["id"]
        services.conversations.update_conversation(cid, code_folder=str(project))
        services.permissions.set_full_access(cid, True)
        fake.scripts = [calls_of(("write_file", {"path": "calc.py", "content": "def div(a, b):\n    return a / b if b else None\n"})),
                        calls_of(("ask_user", {"question": question}))]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Fix div in calc.py",
                                                               model=MODEL, language="en", verification="light")))
        calls_first = len(fake.calls)
        reserve = runner._reply_tokens[cid]
        fake.scripts = [{"message": {"content": "OK, it returns None."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Return None",
                                                                model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return cid, first, second, calls_first, reserve

    cid, first, second, calls_first, reserve = run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    assistant = [m for m in services.conversations.list_messages(cid) if m["role"] == "assistant" and m.get("content")]
    turn_one = [m["content"] for m in assistant if "None" not in m["content"] or question in m["content"]]
    assert question in turn_one[-1]                                        # the question stays the last word
    first_texts = [str(m.get("content") or "") for request in fake.calls[:calls_first] for m in request]
    assert not any(text.startswith("[Automatic check") or "found something to fix" in text for text in first_texts)
    assert calls_first == 2                                                # no fix round after ask_user
    # Coding turn on a thinking model: adaptive thinking reserves room for the thinking, as the loop does
    assert reserve == expected_reply_tokens(coding=True, thinking=True, tool_names=tuple(t.name for t in tools))


def test_empty_final_answer_gets_one_reminder_then_the_answer(services):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.agents.loop.common import EMPTY_ANSWER_NUDGE

    runner, fake = offline_runner(services, [])
    empty = {"message": {"content": "", "thinking": "I need to ask which file."}, "done": True}

    async def scenario():
        cid = services.conversations.create_conversation(model=MODEL)["id"]
        fake.scripts = [empty, {"message": {"content": "Which file do you mean?"}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Convert the file",
                                                                model=MODEL, language="en")))
        return cid, events

    cid, events = run(scenario())
    assert events[-1]["type"] == "done" and len(fake.calls) == 2
    assert any(EMPTY_ANSWER_NUDGE in str(m.get("content")) for m in fake.calls[1])
    assert any("Which file do you mean?" in (m.get("content") or "") for m in services.conversations.list_messages(cid))


def test_empty_final_answer_is_reminded_only_once(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services, [])
    empty = {"message": {"content": "", "thinking": "..."}, "done": True}

    async def scenario():
        cid = services.conversations.create_conversation(model=MODEL)["id"]
        fake.scripts = [empty, dict(empty)]
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Hello", model=MODEL,
                                                              language="en")))

    events = run(scenario())
    assert events[-1]["type"] == "done" and len(fake.calls) == 2           # never a loop


@pytest.mark.parametrize("autonomous", [True, False])
def test_autonomous_turns_do_not_offer_ask_user(services, autonomous):
    from engine.agents.chat.runner import ChatTurnRequest

    tools = [services.tools.get("read_file"), services.tools.get("ask_user")]
    runner, fake = offline_runner(services, tools)
    offered = []
    original = fake.chat_stream

    def chat_stream(model, messages, tools=None, **kwargs):
        offered.append([t["function"]["name"] for t in tools or []])
        return original(model, messages, tools=tools, **kwargs)
    services.ollama.chat_stream = chat_stream

    async def scenario():
        cid = services.conversations.create_conversation(model=MODEL)["id"]
        fake.scripts = [{"message": {"content": "Done, assuming the defaults."}, "done": True}]
        return await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="Clean up utils.py",
                                                              model=MODEL, language="en", autonomous=autonomous)))

    events = run(scenario())
    assert events[-1]["type"] == "done" and offered
    assert ("ask_user" in offered[0]) is (not autonomous)
