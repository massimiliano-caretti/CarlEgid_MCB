"""
Review leftovers of 2026-10-29 around the agent loop and the model residency:

  1. project_knowledge.observe_call_async: the file reads and the project walk (cutoff.symbol_known, folder
     instructions) run in a worker thread, the notes and the turn state stay on the loop thread;
  3. ollama_limits.max_loaded_models: the value Ollama really uses (systemd override, the tuning check's detected
     environment) before CarlEgid's own environment and Ollama's default;
  4. the compaction call and the initial analysis add their eval_duration with their eval_count (tokens/s honest);
  6. prepare_intent_async: the names / references resolution (file scans, difflib) runs in a worker thread with the
     same contract and notes as prepare_intent.
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

from engine.agents.review.coordinator import _tokens_per_s


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# 1. Project knowledge hook off the loop thread
# --------------------------------------------------------------------------- #

class _Loop:
    def __init__(self, root: Path):
        agent = SimpleNamespace(folder_instructions=True, api_cutoff_check=True)
        self._services = SimpleNamespace(settings=SimpleNamespace(agent=agent))
        self._ctx = SimpleNamespace(project_root=root, model_name="m")
        self.notes: list[tuple[str, int]] = []

    def add_note(self, text):
        self.notes.append((text, threading.get_ident()))


def test_observe_call_async_walks_in_a_thread_and_notes_on_the_loop(tmp_path, monkeypatch):
    from engine.coding.turn import project_knowledge as pk

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "CarlEgid.md").write_text("Pkg rule: no network calls in pkg.")
    (tmp_path / "pkg" / "mod.py").write_text("X = 1\n")
    computed_in = []
    real = pk._compute
    monkeypatch.setattr(pk, "_compute", lambda *args: computed_in.append(threading.get_ident()) or real(*args))
    loop = _Loop(tmp_path)

    async def turn():
        await pk.observe_call_async(loop, {"name": "read_file", "arguments": {"path": "pkg/mod.py"}},
                                    SimpleNamespace(ok=True))
        await pk.observe_call_async(loop, {"name": "read_file", "arguments": {"path": "pkg/mod.py"}},
                                    SimpleNamespace(ok=True))                          # same folder: nothing new
        return threading.get_ident()

    loop_thread = run(turn())
    assert len(computed_in) == 2 and loop_thread not in computed_in
    assert len(loop.notes) == 1 and "Pkg rule" in loop.notes[0][0] and loop.notes[0][1] == loop_thread
    # The synchronous hook (tests, DirectCall) is unchanged
    again = _Loop(tmp_path)
    pk.observe_call(again, {"name": "read_file", "arguments": {"path": "pkg/mod.py"}}, SimpleNamespace(ok=True))
    assert [text for text, _ in again.notes] == [loop.notes[0][0]]


# --------------------------------------------------------------------------- #
# 3. Ollama's limit of loaded models
# --------------------------------------------------------------------------- #

def test_max_loaded_models_reads_what_ollama_uses(tmp_path, monkeypatch):
    from engine.llm.residency import ollama_limits, ollama_tuning
    from engine.llm.residency.memory_planner import policy

    override = tmp_path / "carlegid.conf"
    monkeypatch.setattr(policy, "OLLAMA_OVERRIDE_FILE", override)
    monkeypatch.setattr(ollama_tuning, "_cache", None)
    monkeypatch.delenv("OLLAMA_MAX_LOADED_MODELS", raising=False)
    assert ollama_limits.max_loaded_models() == ollama_limits.DEFAULT_MAX_LOADED_MODELS == 3
    monkeypatch.setenv("OLLAMA_MAX_LOADED_MODELS", "5")                   # a server started from the same shell
    assert ollama_limits.max_loaded_models() == 5
    monkeypatch.setattr(ollama_tuning, "_cache", (0.0, {"environment": {"OLLAMA_MAX_LOADED_MODELS": "2"}}))
    assert ollama_limits.max_loaded_models() == 2                         # the server's environment wins
    override.write_text('[Service]\nEnvironment="OLLAMA_MAX_LOADED_MODELS=1"\n')
    assert ollama_limits.max_loaded_models() == 1                         # the service definition first
    override.write_text('[Service]\nEnvironment="OLLAMA_MAX_LOADED_MODELS=0"\n')
    assert ollama_limits.max_loaded_models() == 2                         # an invalid value is skipped
    from engine.llm.residency import residency
    assert residency._max_loaded_models is ollama_limits.max_loaded_models


# --------------------------------------------------------------------------- #
# 4. tokens/s: every output token counted with its writing time
# --------------------------------------------------------------------------- #

class _Trace:
    def record_call(self, **kwargs):
        pass

    def event(self, *args, **kwargs):
        pass


def _counting_loop(**extra):
    async def status(text):
        pass

    base = dict(prompt_tokens=0, output_tokens=0, eval_seconds=0.0, _trace=_Trace(),
                _ctx=SimpleNamespace(status=status, emit=status), _tool_schemas=lambda: [], _tools_tokens=lambda: 0)
    return SimpleNamespace(**{**base, **extra})


def test_compaction_adds_its_eval_seconds(monkeypatch):
    from engine.agents.loop import robustness

    class Compactor:
        def __init__(self, ollama, model):
            self.last_usage, self.last_request = {}, None

        async def summarize(self, request, options, tools, max_chars_tokens=None, structured=False):
            self.last_usage = {"prompt_eval_count": 900, "eval_count": 100, "eval_duration": 2_000_000_000}
            return "Goal: the task state."

    monkeypatch.setattr(robustness, "TaskStateCompactor", Compactor)
    monkeypatch.setattr(robustness, "compaction_request", lambda *args: [{"role": "user", "content": "x"}])
    loop = _counting_loop(_config=SimpleNamespace(model=SimpleNamespace(name="m")),
                          _services=SimpleNamespace(ollama=None))
    summary = run(robustness.RobustnessMixin._model_task_state(loop, [], [], {"num_ctx": 8192}, False, None))
    assert summary and loop.output_tokens == 100 and loop.eval_seconds == 2.0
    assert _tokens_per_s(loop) == 50.0


def test_initial_analysis_adds_its_eval_seconds():
    from engine.agents.loop.prompting import PromptMixin

    async def chat_stream(name, messages, **kwargs):
        yield {"message": {"content": "Plan: read, then edit."}, "done": False}
        yield {"message": {"content": ""}, "done": True, "prompt_eval_count": 500, "eval_count": 30,
               "eval_duration": 1_500_000_000}

    async def prompt_parts():
        return None

    async def step_messages(parts, note, extra_tokens=0):
        return {"num_ctx": 8192}, [{"role": "system", "content": "s"}]

    model = SimpleNamespace(name="m", has_thinking=False)
    services = SimpleNamespace(ollama=SimpleNamespace(chat_stream=chat_stream),
                               settings=SimpleNamespace(agent=SimpleNamespace(planner_model="")))
    notes = []
    loop = _counting_loop(_config=SimpleNamespace(model=model, stream_to_user=False), _services=services,
                          _one_plan=None, _prompt_parts=prompt_parts, _step_messages=step_messages,
                          _turn_note_for=lambda parts: "", _analysis_think=lambda: False, add_note=notes.append)
    run(PromptMixin._initial_analysis(loop))
    assert notes and loop.output_tokens == 30 and loop.eval_seconds == 1.5 and _tokens_per_s(loop) == 20.0


# --------------------------------------------------------------------------- #
# 6. Intent resolution off the loop thread
# --------------------------------------------------------------------------- #

def test_prepare_intent_async_resolves_in_a_thread_with_the_same_result(services, monkeypatch):
    from engine.agents.loop import prompting
    from tests.unit.agents.intent.test_intent_contract import make_loop

    request = "Tell me in two sentences, in Italian, why the sky is blue during the day and red at sunset please"
    resolved_in = []
    real = prompting._resolve_intent
    monkeypatch.setattr(prompting, "_resolve_intent",
                        lambda *args: resolved_in.append(threading.get_ident()) or real(*args))
    sync = make_loop(services, request, coding=False)
    sync.prepare_intent(request)
    asynchronous = make_loop(services, request, coding=False)

    async def turn():
        await asynchronous.prepare_intent_async(request)
        return threading.get_ident()

    loop_thread = run(turn())
    assert len(resolved_in) == 2 and resolved_in[1] != loop_thread
    assert asynchronous._pending_notes == sync._pending_notes and asynchronous._pending_notes
    assert asynchronous.intent.clarify == sync.intent.clarify
