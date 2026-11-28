"""
Agentless "safe mode" for small models (engine/coding/strategies/agentless.py) and the strategy reset that branches from the best
observed state (engine/coding/workspace/checkpoints.py BestStateTracker, engine/agents/loop/progress.py):

  - SEARCH/REPLACE parsing and tolerant application, normalized diffs, majority vote and selection
  - when the safe mode runs (auto: smallest size class + bug fix; on; off)
  - the pipeline with a fake model: localize -> reproduction test confirmed failing -> 4 samples (one not applying,
    two identical correct ones, one syntax error, resampled once) -> validation in isolated copies -> majority ->
    applied with a note;
    no valid patch -> note, project unchanged; nothing localized -> fallback (None)
  - MULTI-TURN through the real ChatRunner with the safe mode on: the note reaches the model as an appended step note
    (the steps stay prefix extensions), the next turn works
  - best state: tracker / restore plan, and the agent loop restoring the best files at a strategy reset
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.strategies import agentless as A
from engine.coding.workspace.checkpoints import BEST_STATE_NOTE, BestStateTracker, restore_plan
from engine.tools.framework.base import Tool, ToolResult

BUG = "Bug: add in calc.py returns -1 for add(2, 3) instead of 5. Fix it."
REPRO = "```python\nfrom calc import add\n\n\ndef test_repro():\n    assert add(2, 3) == 5\n```"


def make_project(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n")
    (root / "test_calc.py").write_text("from calc import mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n")
    return root


def patch(search: str, replace: str, path: str = "calc.py") -> str:
    return f"{path}\n<<<<<<< SEARCH\n{search}\n=======\n{replace}\n>>>>>>> REPLACE\n"


class PatchModel:
    """Fake side model: the reproduction test, then the scripted patch samples."""

    def __init__(self, samples: list[str]):
        self.samples = list(samples)
        self.prompts: list[str] = []
        self.options: list[dict] = []

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        prompt = str(messages[-1]["content"])
        self.prompts.append(prompt)
        self.options.append(dict(options or {}))
        if "REPRODUCES this bug" in prompt:
            return {"content": REPRO}
        if prompt.startswith("You fix a bug"):
            return {"content": self.samples.pop(0) if self.samples else ""}
        return {"content": ""}


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #

def test_blocks_parsing_application_and_selection():
    contents = {"calc.py": "def add(a, b):\n    return a - b   \n"}
    answer = "Here is the fix:\n```\n" + patch("    return a - b", "    return a + b") + "```\n"
    blocks = A.parse_blocks(answer)
    assert blocks == [("calc.py", "    return a - b", "    return a + b")]
    changed, problem = A.apply_blocks(contents, blocks)
    assert problem == "" and changed["calc.py"] == "def add(a, b):\n    return a + b   \n"
    tolerant, problem = A.apply_blocks(contents, [("calc.py", "    return a - b  \n", "    return a + b")])
    assert problem == "" and tolerant["calc.py"] == "def add(a, b):\n    return a + b\n"   # trailing spaces ignored
    assert A.apply_blocks(contents, [("other.py", "x", "y")])[1].endswith("not one of the localized files")
    assert "not found exactly once" in A.apply_blocks(contents, [("calc.py", "return b", "x")])[1]
    assert A.apply_blocks(contents, [])[1] == "no SEARCH/REPLACE block"
    diff = A.unified_diff(contents, changed)
    spaced = A.unified_diff(contents, {"calc.py": "def add(a, b):\n    return  a+b\n"})
    assert A.normalize_diff(diff).splitlines()[-1] == "+returna+b"
    assert A.normalize_diff(diff) == A.normalize_diff(spaced)      # whitespace does not make a different patch
    candidates = [A.Candidate(1, 0.0, "", normalized="x", problem="syntax error"),
                  A.Candidate(2, 0.4, "", normalized="y", diff="+a\n+b\n+c"),
                  A.Candidate(3, 0.7, "", normalized="z", diff="+a"),
                  A.Candidate(4, 0.9, "", normalized="y", diff="+a\n+b\n+c")]
    A.vote(candidates)
    assert [c.votes for c in candidates[1:]] == [2, 1, 2]
    assert A.select(candidates, None).number == 2                  # majority beats the smaller diff
    candidates[2].repro_passed = True
    candidates[1].repro_passed = candidates[3].repro_passed = None
    assert A.select(candidates, None).number == 3                  # the reproduction test comes first
    candidates[2].tests_ran, candidates[2].failures = True, 4
    assert A.select(candidates, 1) is None                         # the tests ran before but not on 2 and 4: none
    candidates[1].tests_ran, candidates[1].failures = True, 1
    assert A.select(candidates, 1).number == 2                     # more failing tests than before: invalid
    assert A.first_code_block("x\n```py\nprint(1)\n```\n") == "print(1)\n"


def test_when_the_safe_mode_runs(services, tmp_path):
    from engine.llm.catalogue.model_registry import ModelInfo

    def loop_for(name, mode="auto", **context):
        services.settings.agent.agentless_mode = mode
        ctx = SimpleNamespace(project_root=tmp_path, restricted=False, computer_access=True, plan_mode=False,
                              effort="normal", **context)
        config = SimpleNamespace(coding=True, stream_to_user=True, model=ModelInfo(name=name, capabilities=["tools"]))
        return SimpleNamespace(_services=services, _ctx=ctx, _config=config)

    assert A.wanted(loop_for("qwen3:4b"), BUG)
    assert not A.wanted(loop_for("qwen3:4b"), "Add a docstring to add in calc.py")       # not a bug fix
    assert not A.wanted(loop_for("llama3.3:70b"), BUG)                                   # not the smallest class
    assert A.wanted(loop_for("llama3.3:70b", "on"), BUG)
    assert not A.wanted(loop_for("qwen3:4b", "off"), BUG)
    services.settings.agent.agentless_mode = "auto"
    assert not A.wanted(SimpleNamespace(**{**vars(loop_for("qwen3:4b")),
                                           "_ctx": SimpleNamespace(project_root=None, restricted=False)}), BUG)


# --------------------------------------------------------------------------- #
# The pipeline with a fake model
# --------------------------------------------------------------------------- #

def make_loop(services, project: Path, model_name: str = "qwen3:4b"):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    statuses = []

    async def emit(event):
        if event.type == "status":
            statuses.append(str(event.data.get("text")))

    conversation = services.conversations.create_conversation()
    services.checkpoints.begin(conversation["id"], "turn")
    context = ToolContext(conversation_id=conversation["id"], model_name=model_name, services=services, emit=emit,
                          project_root=project)
    model = ModelInfo(name=model_name, capabilities=["tools"], context_length=16384, parameter_size="4B")

    async def prompt():
        from engine.agents.prompts.prompts import PromptParts
        return PromptParts("You are a test agent.", "time: now")

    loop = AgentLoop(services, AgentConfig(model=model, tools=[], coding=True, initial_analysis=False),
                     EphemeralTranscript(BUG, 32768), context, prompt)
    return loop, statuses


def test_pipeline_applies_the_majority_validated_patch(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = PatchModel([
        patch("    return a - c", "    return a + b"),                     # SEARCH not in the file
        patch("    return a - b", "    return a + b"),                     # correct
        patch("    return a - b", "    return a + b"),                     # the same patch again (majority)
        patch("    return a - b", "    return a +"),                       # syntax error (edit guard)
    ])
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    loop, statuses = make_loop(services, project)
    result = asyncio.run(A.run_safe_mode(loop, BUG))
    assert result is not None and result.applied and result.repro == "test_repro_bug.py"
    problems = [c.problem for c in result.candidates]
    assert "not found exactly once" in problems[0] and problems[1] == problems[2] == ""
    assert problems[3].startswith("syntax error")
    # the invalid sample is resampled once (same approach, told what was wrong): the fake model has nothing left
    assert len(result.candidates) == 5 and result.candidates[4].resample_of == 4 and result.resampled == 1
    assert problems[4] == "no SEARCH/REPLACE block" and "previous attempt was rejected (syntax error" in fake.prompts[-1]
    assert result.chosen.number == 2 and result.chosen.votes == 2 and result.chosen.repro_passed is True
    assert "return a + b" in (project / "calc.py").read_text()
    assert not (project / "test_repro_bug.py").exists()               # the reproduction test stays out of the project
    assert [p.resolve() for p in loop.modified_files] == [(project / "calc.py").resolve()]
    note = loop._pending_notes[-1]
    assert note.startswith("[Safe mode: a validated fix was applied]") and "-    return a - b" in note
    assert "makes the reproduction test test_repro_bug.py pass" in note and "5 sampled patches" in note
    # the samples differ in temperature and hint; the prompts carry the localized code and the reproduction test
    patch_options = [o for o, p in zip(fake.options, fake.prompts) if p.startswith("You fix a bug")]
    assert len({o["temperature"] for o in patch_options}) == 5 and all(o["num_ctx"] <= 16384 for o in patch_options)
    patch_prompt = next(p for p in fake.prompts if p.startswith("You fix a bug"))
    assert "def add(a, b):" in patch_prompt and "REPRODUCTION TEST (test_repro_bug.py" in patch_prompt
    assert any("Safe mode" in s for s in statuses)
    assert services.worktrees.list() == []                             # the isolated copies are removed
    # undo: the turn's restore point has the original
    assert services.checkpoints.turn_changes(loop._ctx.conversation_id)[0][1].endswith("return a - b\n\n\ndef mul(a, b):\n    return a * b\n")


def test_one_copy_failing_does_not_drop_the_other_samples(services, tmp_path, monkeypatch):
    """A worktree that cannot be made / run for one sample marks that sample only; the pipeline goes on."""
    project = make_project(tmp_path / "proj")
    fake = PatchModel([patch("    return a - b", "    return b + a"),     # its copy fails
                       patch("    return a - b", "    return a + b")])
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    services.settings.agent.agentless_samples = 2
    real_run = A._Copies.run

    async def flaky_run(self, files, targets):
        if "b + a" in files.get("calc.py", ""):
            raise OSError("no space left on device")
        return await real_run(self, files, targets)

    monkeypatch.setattr(A._Copies, "run", flaky_run)
    loop, _ = make_loop(services, project)
    result = asyncio.run(A.run_safe_mode(loop, BUG))
    assert result is not None and result.applied and result.chosen.number == 2
    assert result.candidates[0].problem == "not validated (OSError)"
    assert "return a + b" in (project / "calc.py").read_text()


def test_pipeline_without_a_valid_patch_and_fallback(services, tmp_path):
    project = make_project(tmp_path / "proj")
    fake = PatchModel([patch("    return a - b", "    return a * b")] * 2)     # wrong: the reproduction test fails
    services.ollama.chat = fake.chat
    services.settings.agent.agentless_mode = "on"
    services.settings.agent.agentless_samples = 2
    loop, _ = make_loop(services, project)
    result = asyncio.run(A.run_safe_mode(loop, BUG))
    assert result is not None and not result.applied and result.chosen is None
    assert "a - b" in (project / "calc.py").read_text() and not loop.modified_files
    assert loop._pending_notes[-1].startswith("[Safe mode: no validated patch]")
    # nothing to localize: the normal agent loop runs, nothing is noted
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / "README.md").write_text("nothing here\n")
    loop, _ = make_loop(services, empty)
    notes = list(loop._pending_notes)
    assert asyncio.run(A.run_safe_mode(loop, "Bug: the frobnicator crashes. Fix it.")) is None
    assert loop._pending_notes == notes


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

MODEL = "qwen3:4b"


class ChatModel(PatchModel):
    def __init__(self, samples):
        super().__init__(samples)
        self.scripts: list[dict] = []
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis."}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()


def test_multi_turn_safe_mode_through_the_chat_runner(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo

    project = make_project(tmp_path / "proj")
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384, parameter_size="4B")
    fake = ChatModel([patch("    return a - b", "    return a + b")] * 2)

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [services.tools.get("read_file"), services.tools.get("write_file")]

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
    services.settings.agent.agentless_samples = 2
    services.settings.agent.best_of_n = "off"
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))

    async def scenario():
        fake.scripts = [{"message": {"content": "The safe-mode fix is in place: add now returns a + b."}, "done": True}]
        first = [json.loads(s[6:]) async for s in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message=BUG, model=MODEL, language="en", verification="light"))]
        calls_before = len(fake.calls)
        fake.scripts = [{"message": {"content": "It subtracted instead of adding."}, "done": True}]
        second = [json.loads(s[6:]) async for s in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message="What was wrong?", model=MODEL, language="en"))]
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, calls_before

    first, second, calls_before = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    assert "return a + b" in (project / "calc.py").read_text()
    sent = [str(m.get("content")) for messages in fake.calls[:calls_before] for m in messages]
    assert any(text.startswith("[Safe mode: a validated fix was applied]") for text in sent)
    steps = [m for m in fake.calls[:calls_before] if str(m[0].get("content")).startswith("You are MainProfile")
             and not str(m[-1].get("content")).startswith("[Before using the tools]")]
    assert steps and all(steps[k][:len(steps[k - 1])] == steps[k - 1] for k in range(1, len(steps)))
    stored = services.conversations.list_messages(conversation_id)
    assert stored[-1]["role"] == "assistant" and "subtracted" in stored[-1]["content"]
    assert sum(1 for p in fake.prompts if p.startswith("You fix a bug")) == 2       # only the first turn (a bug fix)


# --------------------------------------------------------------------------- #
# Best state: tracker, restore plan, agent loop
# --------------------------------------------------------------------------- #

def test_best_state_tracker_and_restore_plan(tmp_path):
    target = tmp_path / "calc.py"
    target.write_text("v1")
    tracker = BestStateTracker()
    tracker.record("run_tests:", 1, 4, [target], "run_tests")
    target.write_text("v2")
    other = tmp_path / "new.py"
    other.write_text("new")
    tracker.record("run_tests:", 3, 2, [target, other], "run_tests")
    best = tracker.candidate("run_tests:")
    assert best is not None and best.failures == 1 and best.order == 1
    plan = restore_plan(best, [target, other], lambda path: (True, None))           # new.py did not exist before
    assert sorted((p.name, data) for p, data in plan) == [("calc.py", b"v1"), ("new.py", None)]
    assert restore_plan(best, [target, other], lambda path: (False, None)) is None  # unknown original: no restore
    tracker.restored(best)
    assert tracker.candidate("run_tests:") is None and tracker.restores == 1
    tracker.record("run_tests:", 1, 4, [target], "run_tests")                      # ties: the latest is preferred
    assert tracker.best("run_tests:").order == 3
    huge = BestStateTracker(max_bytes=1)
    huge.record("k", 0, 1, [target], "k")
    assert huge.best("k") is None                                                  # too large to keep: not restorable


class LoopModel:
    """Writes calc.py three times (good, bad, bad) running the tests after each write, then answers."""

    def __init__(self):
        self.calls = []
        self.script = [("read_file", {"path": "calc.py"}),
                       ("write_file", {"path": "calc.py", "content": "def div(a, b):\n    return a // b  # v1\n"}),
                       ("run_tests", {}),
                       ("write_file", {"path": "calc.py", "content": "def div(a, b):\n    return 0  # v2\n"}),
                       ("run_tests", {}),
                       ("write_file", {"path": "calc.py", "content": "def div(a, b):\n    return 1  # v3\n"}),
                       ("run_tests", {})]

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        if self.script:
            name, arguments = self.script.pop(0)
            chunk = {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
                     "done": True}
        else:
            chunk = {"message": {"content": "Stopping here."}, "done": True}

        async def stream():
            yield chunk
        return stream()


class StateTests(Tool):
    """run_tests stand-in: 1 failing test with v1, 3 with anything else."""
    name = "run_tests"
    group = "code"
    input_schema = {"type": "object", "properties": {}, "required": []}

    def __init__(self, project: Path):
        self.project = project

    async def run(self, arguments, context):
        failed = 1 if "# v1" in (self.project / "calc.py").read_text() else 3
        lines = [f"Tests (pytest): THERE ARE FAILURES - {5 - failed} passed, {failed} failed, 0 errors, 0 skipped"]
        lines += [f"[{i}] test_calc.py::test_{i}\nE   AssertionError: expected 3 got 2" for i in range(1, failed + 1)]
        return ToolResult("\n".join(lines), ok=False)


def test_strategy_reset_restores_the_best_state(services, tmp_path, monkeypatch):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    project = tmp_path / "proj"
    project.mkdir()
    (project / "calc.py").write_text("def div(a, b):\n    return a / b\n")
    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)
    monkeypatch.setattr("engine.coding.assist.loop_hooks.create_session", lambda loop: None)
    fake = LoopModel()
    services.ollama.chat_stream = fake.chat_stream

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}
    services.memory_planner.options_for = options_for
    services.settings.agent.no_progress_limit = 50
    conversation_id = services.conversations.create_conversation()["id"]
    services.permissions.set_full_access(conversation_id, True)
    services.checkpoints.begin(conversation_id, "turn")
    statuses = []

    async def emit(event):
        if event.type == "status":
            statuses.append(str(event.data.get("text")))

    context = ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                          project_root=project)
    tools = [services.tools.get("read_file"), services.tools.get("write_file"), StateTests(project)]
    model = ModelInfo(name="m", capabilities=["tools"], context_length=16384)

    async def prompt():
        from engine.agents.prompts.prompts import PromptParts
        return PromptParts("You are a test agent.", "time: now")

    loop = AgentLoop(services, AgentConfig(model=model, tools=tools, max_steps=12, coding=True, initial_analysis=False),
                     EphemeralTranscript("Fix div in calc.py", 32768), context, prompt)
    asyncio.run(loop.run())
    assert loop.attempts.resets == 1 and loop.best_states.restores == 1
    assert "# v1" in (project / "calc.py").read_text()               # back to the state with 1 failing test
    sent = [str(m["content"]) for messages in fake.calls for m in messages if m["role"] == "user"]
    step_back = next(i for i, text in enumerate(sent) if text.startswith("[Step back"))
    restored = next(i for i, text in enumerate(sent) if text.startswith("[Restored the best state of this turn]"))
    assert restored > step_back                                       # appended after the step-back note
    assert "had 1 failing (the latest run had 3): calc.py" in sent[restored]
    assert any("best state" in s for s in statuses)
    # prefix-cache contract: every request extends the previous one
    assert all(fake.calls[k][:len(fake.calls[k - 1])] == fake.calls[k - 1] for k in range(1, len(fake.calls)))
    # undo still gives back the file as it was before the turn
    assert services.checkpoints.turn_original(conversation_id, project / "calc.py") == (
        True, b"def div(a, b):\n    return a / b\n")


def test_reset_restore_can_be_turned_off(services):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.tools.framework.base import ToolContext

    services.settings.agent.reset_restore_best = False
    context = ToolContext(conversation_id="c", model_name="m", services=services, emit=None)
    loop = AgentLoop(services, AgentConfig(model=ModelInfo(name="m"), tools=[], coding=True),
                     EphemeralTranscript("x", 4096), context, lambda: None)
    assert loop.best_states is None and BEST_STATE_NOTE.startswith("[Restored the best state")
