"""
CarlEgid's own work in a small-model coding turn, offline: whole coding turns through the real ChatRunner with a
scripted model (qwen3.5:9b's name and size, so the size class is "small"), a sample project with a few pytest tests
and a git history, on the test suite's isolated settings (no real data, no Ollama, no GPU, no network). Every model
call answers at once (or after --step-s / --side-s), so what is left of the turn's time is CarlEgid's own work: the
phases below are timed by wrapping the engine's functions for the run (nothing is changed in the engine).

  SCENARIOS  fix: read the module, edit it, run the tests, answer (the shape of the 2026-12-12 bench's fixes)
             test_first: read, write a regression test, run it (red), edit, run the tests, answer (the 9B's habit:
             the end of the turn then sees a new test file)
  WARM-UP    --warm-up fix turns first (imports, caches; the 9B's tool calls measured, so whether the small model's
             agentless safe mode runs no longer depends on the turn's position: an unmeasured 9B runs it, 5 side
             questions, on every bug fix until then)
  RECORD     per scenario: the turn's total, the time before the first step's model request, between the steps
             (tool runs included), after the last step's reply; every wrapped phase (inclusive seconds, calls, in
             which part of the turn it ran); test runs by phase; model calls beyond the scripted steps (extra steps of
             a fix round or a note, side questions) with the phase that asked them: with a real 9B each costs seconds
             to tens of seconds, the "model-equivalent" column prices them at --price-step-s / --price-side-s.

    python scripts/bench/coding_turn_overhead.py [--scenarios fix test_first] [--repeats 3]
        [--setting agent.coding_direct_start=off] [--json FILE]

Timings are noisy on a busy machine: compare runs on the same machine (an A/B of a switch: --setting).
"""

from __future__ import annotations

import argparse
import asyncio
import contextvars
import functools
import importlib
import inspect
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODEL = "qwen3.5:9b"
PARAMETERS = "9.0B"
CONTEXT = 32768
SCENARIOS = ("fix", "test_first")
REQUEST = ("Fix the bug in shop/pricing.py: apply_discount() applies the percentage twice, so a 10% code takes 19% "
           "off. The tests in tests/test_pricing.py must pass.")
FINAL = ("Fixed apply_discount() in shop/pricing.py: the percentage is applied once; the tests in "
         "tests/test_pricing.py pass.")
WARM_UP = 3              # fix turns before the measured ones (agent.tool_reliability_min_calls is reached by then)
PRICE_STEP_S = 8.0       # a 9B step with a short answer on the reference machine (2026-12-12 bench: 2-16 s)
PRICE_SIDE_S = 10.0      # a no-tool side question (analysis, review, claims: 10-15 s in the same bench)

# --------------------------------------------------------------------------- #
# The sample project
# --------------------------------------------------------------------------- #

BUGGY = '''"""Prices of the shop."""

from __future__ import annotations


def apply_discount(cents: int, percent: int) -> int:
    """The price after a percentage discount, in cents."""
    once = cents - cents * percent // 100
    return once - once * percent // 100
'''
FIXED_OLD = "    once = cents - cents * percent // 100\n    return once - once * percent // 100\n"
FIXED_NEW = "    return cents - cents * percent // 100\n"
FILES = {
    "shop/__init__.py": '"""The shop."""\n',
    "shop/pricing.py": BUGGY,
    "shop/cart.py": ('"""A cart."""\n\nfrom __future__ import annotations\n\nfrom shop.pricing import apply_discount\n\n\n'
                     'class Cart:\n    def __init__(self) -> None:\n        self.lines: list[int] = []\n\n'
                     '    def add(self, cents: int) -> None:\n        self.lines.append(cents)\n\n'
                     '    def total(self, percent: int = 0) -> int:\n'
                     '        return apply_discount(sum(self.lines), percent)\n'),
    "shop/names.py": ('"""Names."""\n\n\ndef label(name: str) -> str:\n    return name.strip().title()\n'),
    "tests/__init__.py": "",
    "tests/test_pricing.py": ('from shop.pricing import apply_discount\n\n\ndef test_no_discount():\n'
                              '    assert apply_discount(1000, 0) == 1000\n\n\ndef test_ten_percent():\n'
                              '    assert apply_discount(1000, 10) == 900\n\n\ndef test_half():\n'
                              '    assert apply_discount(1000, 50) == 500\n'),
    "tests/test_cart.py": ('from shop.cart import Cart\n\n\ndef test_empty():\n    assert Cart().total() == 0\n\n\n'
                           'def test_sum():\n    cart = Cart()\n    cart.add(300)\n    cart.add(700)\n'
                           '    assert cart.total() == 1000\n'),
    "tests/test_names.py": ('from shop.names import label\n\n\ndef test_label():\n    assert label(" ada ") == "Ada"\n'),
    "README.md": "# Shop\n\nPrices and carts.\n",
}
REGRESSION_TEST = ('from shop.pricing import apply_discount\n\n\ndef test_discount_applied_once():\n'
                   '    assert apply_discount(2000, 10) == 1800\n')


def make_project(folder: Path) -> Path:
    """The sample project: a package, three test files (one fails before the fix), one git commit."""
    for relative, text in FILES.items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git = ["git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid", "-c", "commit.gpgsign=false"]
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "start"]):
        subprocess.run([*git, *command], cwd=folder, check=True, capture_output=True)
    return folder


# --------------------------------------------------------------------------- #
# The scripted model
# --------------------------------------------------------------------------- #

def call(name: str, **arguments) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
            "done": True, "done_reason": "stop", "prompt_eval_count": 100, "eval_count": 30}


def answer(content: str) -> dict:
    return {"message": {"content": content}, "done": True, "done_reason": "stop", "prompt_eval_count": 100,
            "eval_count": 40}


def script(name: str) -> list[dict]:
    """The model's steps of a scenario (then the final answer again for any extra step)."""
    edit = call("edit_file", path="shop/pricing.py", old_text=FIXED_OLD, new_text=FIXED_NEW)
    if name == "fix":
        return [call("read_file", path="shop/pricing.py"), edit, call("run_tests"), answer(FINAL)]
    if name == "test_first":
        return [call("read_file", path="shop/pricing.py"),
                call("write_file", path="tests/test_pricing_regression.py", content=REGRESSION_TEST),
                call("run_tests", target="tests/test_pricing_regression.py"), edit, call("run_tests"), answer(FINAL)]
    raise ValueError(name)


PHASE = contextvars.ContextVar("coding_overhead_phase", default=())


class ScriptedModel:
    """chat_stream (the steps), chat (side questions) and embed of a fake backend, each request recorded."""

    def __init__(self, step_s: float = 0.0, side_s: float = 0.0):
        self.step_s, self.side_s = step_s, side_s
        self.plan: list[dict] = []
        self.scripted = 0
        self.requests: list[dict] = []
        self.side: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        record = {"at": time.perf_counter(), "ended": None, "phase": PHASE.get(), "extra": not self.plan}
        self.requests.append(record)
        chunk = self.plan.pop(0) if self.plan else answer(FINAL)
        delay = self.step_s

        async def stream():
            try:
                if delay:
                    await asyncio.sleep(delay)
                yield chunk
            finally:
                record["ended"] = time.perf_counter()
        return stream()

    async def chat(self, model, messages, *args, **kwargs):
        from engine.core.perf.loop_lag import origin

        self.side.append({"at": time.perf_counter(), "phase": PHASE.get(), "origin": origin(sys._getframe(1))})
        if self.side_s:
            await asyncio.sleep(self.side_s)
        lines = str(messages[-1].get("content") or "").strip().splitlines() if messages else []
        return {"content": lines[-1][:200] if lines else "", "prompt_eval_count": 100, "eval_count": 20}

    async def embed(self, model, texts, *args, **kwargs):
        from bench.latency.engine_overhead import bag_of_words

        return await asyncio.to_thread(lambda: [bag_of_words(text) for text in texts])


def offline_model(services, model: ScriptedModel) -> None:
    """The model calls answered by `model`; the 9B's registry entry; nothing else replaced."""
    from types import SimpleNamespace

    from engine.llm.catalogue.model_registry import ModelInfo

    info = ModelInfo(name=MODEL, capabilities=["tools", "thinking"], context_length=CONTEXT,
                     parameter_size=PARAMETERS)

    async def model_of(name):
        return info if name == MODEL else None

    async def installed(*args, **kwargs):
        return [info]

    async def num_ctx(*args, **kwargs):
        return {"num_ctx": CONTEXT}

    async def where():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True                                  # nobody answers a permission card in a bench turn

    services.permissions.request = allow
    services.models.get, services.models.list_models = model_of, installed
    services.memory_planner.options_for, services.location.current = num_ctx, where
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.ollama.chat_stream, services.ollama.chat, services.ollama.embed = model.chat_stream, model.chat, model.embed


# --------------------------------------------------------------------------- #
# The timed phases (wrapped for the run; inclusive times: a phase inside another counts in both)
# --------------------------------------------------------------------------- #

# label -> "module:attribute" or "module:Class.method"
PHASES = {
    # before the first step
    "pre: strategy budget": "engine.agents.strategy.strategy_budget:start_turn",
    "pre: requirements + code context": "engine.agents.loop.prompting:PromptMixin.prepare_requirements",
    "pre: failing-test pre-fetch": "engine.coding.analysis.failing_test_prefetch:prepare",
    "pre: localization": "engine.coding.analysis.localization.turn:prepare_turn",
    "pre: spec inference": "engine.coding.analysis.spec_inference:prepare",
    "pre: initial analysis call": "engine.agents.loop.prompting:PromptMixin._initial_analysis",
    "pre: agentless safe mode": "engine.coding.strategies.agentless:run_safe_mode",
    "pre: sequential parts": "engine.agents.strategy.sequential_parts:start",
    "pre: blueprint": "engine.agents.modes.blueprint_turn:prepare",
    "pre: architect/editor decision": "engine.agents.strategy.architect_editor:decide",
    "pre: agent gate (first move)": "engine.domains.framework.agent_gate:open_turn",
    # every step
    "step: prompt parts": "engine.agents.loop.prompting:PromptMixin._prompt_parts",
    "step: step messages": "engine.agents.loop.prompting:PromptMixin._step_messages",
    "step: tool calls (with hooks)": "engine.agents.loop.tools:ToolExecutionMixin._execute_tool_calls",
    "step: verification before edits": "engine.coding.verification.loop_hooks:before_tool_calls",
    "tests: baseline": "engine.coding.verification.session:VerificationSession.run_baseline",
    "tests: impact": "engine.coding.verification.session:VerificationSession.run_impact",
    # the end gates of the loop
    "end: final-answer rewrites": "engine.agents.loop.final_rewrites:review",
    "end: assist gate (format, probes, scope)": "engine.coding.assist.loop_hooks:turn_end_gate",
    "end: auto format": "engine.coding.assist.auto_format:format_turn_for_context",
    "end: runtime probes": "engine.coding.assist.probes:probe_changes",
    "end: before-finish hooks": "engine.agents.loop.progress:ProgressMixin._before_finish_hooks",
    "end: stop hooks": "engine.agents.loop.tool_hooks:ToolHooksMixin._stop_hooks",
    "end: verification gate (all)": "engine.agents.loop.progress:ProgressMixin._verification_gate",
    "end: final verification": "engine.coding.verification.session:VerificationSession.finalize",
    "end: final static": "engine.coding.verification.session:VerificationSession._final_static",
    "end: final security": "engine.coding.verification.session:VerificationSession._final_security",
    "end: test integrity": "engine.coding.verification.session:VerificationSession._final_test_integrity",
    "end: final impact": "engine.coding.verification.session:VerificationSession._final_impact",
    "end: red/green proof": "engine.coding.verification.session:VerificationSession._red_green",
    "end: original copy": "engine.coding.verification.session:VerificationSession._original_copy",
    "end: full suite": "engine.coding.verification.session:VerificationSession._final_full_suite",
    "end: mutation testing": "engine.coding.verification.session:VerificationSession._final_mutation",
    "end: app check": "engine.coding.verification.session:VerificationSession._final_app_check",
    "end: next baseline seed": "engine.coding.verification.session:VerificationSession._seed_next_baseline",
    "end: deterministic final gate": "engine.coding.verification.final_gate:end_gate",
    "end: delivery evidence gate": "engine.coding.verification.delivery_evidence:end_gate",
    # after the loop (finalize)
    "after: review + card (all)": "engine.agents.review.coordinator:finish_coding_turn",
    "after: review/fix rounds": "engine.agents.review.coordinator:review_coding_turn",
    "after: code verifier": "engine.coding.strategies.code_verifier:verify_code",
    "after: ripple report": "engine.agents.review.coordinator:_ripple_report",
    "after: command checks": "engine.agents.review.coordinator:_command_checks",
    "after: requirements check": "engine.agents.review.coordinator:check_turn_requirements",
    "after: proof on card": "engine.coding.verification.proof:attach_to_card",
    "after: environment record": "engine.coding.verification.environment_record:attach",
    "after: delivery evidence card": "engine.coding.verification.delivery_evidence:attach",
    "after: delivery report": "engine.agents.review.delivery:attach_delivery_report",
    "after: knowledge from turn": "engine.agents.chat.runner:ChatRunner._knowledge_from_turn",
    "after: learn skill": "engine.agents.chat.runner:ChatRunner._learn_skill",
    "after: after-turn (memory, title)": "engine.agents.chat.runner:ChatRunner._after_turn",
    "after: turn-stop hooks": "engine.agents.chat.turn_hooks:at_turn_stop",
    # the turn's phases (ChatRunner)
    "turn: prepare": "engine.agents.chat.turn_phases.prepare:prepare",
    "turn: select tools": "engine.agents.chat.turn_phases.tools:select_tools",
    "turn: gather context": "engine.agents.chat.turn_phases.context:gather_context",
    "turn: plan prompt": "engine.agents.chat.turn_phases.context:plan_prompt",
    "turn: loop run": "engine.agents.chat.turn_phases.loop_run:run_loop",
    "turn: finalize": "engine.agents.chat.turn_phases.finalize:finalize",
    "turn: cleanup": "engine.agents.chat.turn_phases.cleanup:cleanup",
}
TEST_RUN = "engine.coding.verification.session:VerificationSession._run"     # every automatic test run, by phase


class Timers:
    """Wraps the PHASES for the run: per label the calls and the inclusive seconds, with when each call started."""

    def __init__(self, trace: bool = False):
        self.trace = trace                          # every phase's start and end on stderr (a turn that hangs)
        self.calls: dict[str, list[tuple[float, float]]] = defaultdict(list)     # label -> [(start, seconds)]
        self.tests: list[dict] = []
        self.missing: list[str] = []
        self._undo: list[tuple[object, str, object]] = []

    def _wrap(self, label: str, original, on_done=None):
        timers = self

        if inspect.iscoroutinefunction(original):
            @functools.wraps(original)
            async def timed(*args, **kwargs):
                token = PHASE.set((*PHASE.get(), label))
                started = time.perf_counter()
                if timers.trace:
                    print(f"{started:.2f} > {label}", file=sys.stderr, flush=True)
                try:
                    result = await original(*args, **kwargs)
                    if on_done is not None:
                        on_done(args, kwargs, result, started)
                    return result
                finally:
                    timers.calls[label].append((started, time.perf_counter() - started))
                    PHASE.reset(token)
                    if timers.trace:
                        print(f"{time.perf_counter():.2f} < {label}", file=sys.stderr, flush=True)
            return timed

        @functools.wraps(original)
        def timed_sync(*args, **kwargs):
            started = time.perf_counter()
            try:
                return original(*args, **kwargs)
            finally:
                timers.calls[label].append((started, time.perf_counter() - started))
        return timed_sync

    def _resolve(self, target: str):
        module_name, _, path = target.partition(":")
        owner = importlib.import_module(module_name)
        parts = path.split(".")
        for part in parts[:-1]:
            owner = getattr(owner, part)
        return owner, parts[-1]

    def install(self) -> None:
        for label, target in PHASES.items():
            try:
                owner, name = self._resolve(target)
                original = inspect.getattr_static(owner, name)
            except (ImportError, AttributeError):
                self.missing.append(f"{label} ({target})")
                continue
            self._undo.append((owner, name, original))
            setattr(owner, name, self._wrap(label, getattr(owner, name)))
        owner, name = self._resolve(TEST_RUN)
        original = inspect.getattr_static(owner, name)
        self._undo.append((owner, name, original))

        def test_run(args, kwargs, record, started):
            phase = kwargs.get("phase", args[1] if len(args) > 1 else "")
            source = kwargs.get("source", args[2] if len(args) > 2 else "")
            self.tests.append({"at": started, "s": time.perf_counter() - started, "phase": str(phase),
                               "source": str(source)})
        setattr(owner, name, self._wrap("tests: every run", getattr(owner, name), test_run))

    def uninstall(self) -> None:
        for owner, name, original in reversed(self._undo):
            setattr(owner, name, original)
        self._undo.clear()


# --------------------------------------------------------------------------- #
# A turn
# --------------------------------------------------------------------------- #

PARTS = {"before": "b", "steps": "s", "end": "e"}


def part_of(at: float, first: float | None, answered: float | None) -> str:
    """
    Where in the turn a call started: before the first step's request, during the scripted steps, or at the end (after
    the reply that holds the script's final answer: the end gates, fix rounds, review, cards).
    """
    if first is None or at < first:
        return "before"
    if answered is not None and at >= answered:
        return "end"
    return "steps"


def decisions_of(runner, chat: str) -> list[str]:
    """The decisions recorded on the turn's Run page (what ran, what was skipped and why)."""
    run = runner.task_store.latest_run(chat)
    events = runner.task_store.events(run["id"]) if run else []
    return [f"{e.get('type', '')}: {(str(e.get('text') or '').splitlines() or [''])[0][:110]}"
            for e in events if e.get("kind") == "decision"]


async def one_turn(services, runner, model: ScriptedModel, timers: Timers, scenario: str, workspace: Path) -> dict:
    from engine.agents.chat.request import ChatTurnRequest

    project = make_project(workspace)
    chat = services.conversations.create_conversation(model=MODEL)["id"]
    services.conversations.update_conversation(chat, code_folder=str(project))
    services.permissions.set_full_access(chat, True)
    steps = script(scenario)
    model.plan, model.scripted = list(steps), len(steps)
    first_request, first_side = len(model.requests), len(model.side)
    for label in list(timers.calls):
        timers.calls[label] = []
    timers.tests = []
    started = time.perf_counter()
    async for _ in runner.stream_turn(ChatTurnRequest(conversation_id=chat, message=REQUEST, model=MODEL,
                                                      language="en", autonomous=True, time_budget_s=240.0)):
        pass
    ended = time.perf_counter()
    requests, side = model.requests[first_request:], model.side[first_side:]
    first = requests[0]["at"] if requests else None
    scripted = [r for r in requests if not r["extra"]]
    answered = scripted[-1]["ended"] if scripted else None       # the script's final answer was written
    gaps = [later["at"] - earlier["ended"] for earlier, later in zip(scripted, scripted[1:]) if earlier["ended"]]
    phases = {}
    for label, entries in timers.calls.items():
        if entries:
            phases[label] = {"calls": len(entries), "s": sum(s for _, s in entries),
                             "parts": dict(Counter(part_of(at, first, answered) for at, _ in entries))}
    return {
        "total_s": ended - started,
        "before_first_step_s": (first - started) if first is not None else None,
        "between_steps_s": sum(gaps),
        "after_final_answer_s": (ended - answered) if answered is not None else None,
        "decisions": decisions_of(runner, chat),
        "steps": len(requests), "extra_steps": sum(1 for r in requests if r["extra"]),
        "extra_step_phases": [" > ".join(r["phase"][-2:]) for r in requests if r["extra"]],
        "side_calls": len(side),
        "side_by_phase": dict(Counter(" > ".join(s["phase"][-2:]) or s["origin"] for s in side)),
        "test_runs": dict(Counter(f"{t['phase']}/{t['source']}" for t in timers.tests)),
        "test_run_s": sum(t["s"] for t in timers.tests),
        "phases": phases,
        "fixed": (project / "shop" / "pricing.py").read_text(encoding="utf-8").count("percent // 100") == 1,
    }


def median_turn(turns: list[dict]) -> dict:
    """The scenario's turns summarised: medians of the times and of every phase's seconds."""
    def med(values):
        values = [v for v in values if v is not None]
        return round(statistics.median(values), 3) if values else None

    labels = sorted({label for turn in turns for label in turn["phases"]})
    phases = {}
    for label in labels:
        present = [turn["phases"][label] for turn in turns if label in turn["phases"]]
        parts = Counter()
        for entry in present:
            parts.update(entry["parts"])
        phases[label] = {"s": med([entry["s"] for entry in present]),
                         "calls": med([entry["calls"] for entry in present]),
                         "parts": " ".join(f"{PARTS[k]}{v / len(present):g}" for k, v in sorted(parts.items()))}
    last = turns[-1]
    return {"turns": len(turns), "total_s": med([t["total_s"] for t in turns]),
            "before_first_step_s": med([t["before_first_step_s"] for t in turns]),
            "between_steps_s": med([t["between_steps_s"] for t in turns]),
            "after_final_answer_s": med([t["after_final_answer_s"] for t in turns]), "decisions": last["decisions"],
            "test_run_s": med([t["test_run_s"] for t in turns]),
            "steps": last["steps"], "extra_steps": last["extra_steps"], "extra_step_phases": last["extra_step_phases"],
            "side_calls": last["side_calls"], "side_by_phase": last["side_by_phase"], "test_runs": last["test_runs"],
            "fixed": all(t["fixed"] for t in turns), "phases": phases,
            "safe_mode_turns": sum(any(d.startswith("safe_mode") for d in t["decisions"]) for t in turns)}


def model_equivalent(summary: dict, price_step_s: float, price_side_s: float) -> float:
    """What the model calls beyond the scripted steps would cost with a real 9B (priced, not measured)."""
    return round(summary["extra_steps"] * price_step_s + summary["side_calls"] * price_side_s, 1)


def report(results: dict) -> str:
    lines = [f"model {MODEL} ({PARAMETERS}, size class small), {results['repeats']} turns per scenario, "
             f"settings: {', '.join(results['settings']) or 'as shipped'}"]
    for name, summary in results["scenarios"].items():
        priced = model_equivalent(summary, results["price_step_s"], results["price_side_s"])
        lines += ["", f"== {name}: total {summary['total_s']} s (fixed: {summary['fixed']}); before step 1 "
                      f"{summary['before_first_step_s']} s, between the steps {summary['between_steps_s']} s, after "
                      f"the final answer {summary['after_final_answer_s']} s; automatic test runs "
                      f"{summary['test_run_s']} s",
                  f"   model calls: {summary['steps']} steps ({summary['extra_steps']} beyond the script: "
                  f"{summary['extra_step_phases']}), {summary['side_calls']} side questions "
                  f"{summary['side_by_phase']}; with a real 9B about +{priced} s",
                  f"   test runs: {summary['test_runs']}; safe mode (agentless) ran in {summary['safe_mode_turns']} "
                  f"of {summary['turns']} turns",
                  *(f"   decision {line}" for line in summary["decisions"]),
                  f"   {'phase':42s} {'s':>8s} {'calls':>6s}  calls per part (b before step 1, s steps, e end)"]
        for label, phase in sorted(summary["phases"].items(), key=lambda item: item[0]):
            lines.append(f"   {label:42s} {phase['s']:8.3f} {phase['calls']:6.0f}  {phase['parts']}")
    if results["missing"]:
        lines += ["", "not found (renamed?): " + "; ".join(results["missing"])]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The run (in this process, on isolated settings)
# --------------------------------------------------------------------------- #

async def measure(services, args, folder: Path) -> dict:
    from bench.latency.engine_overhead import apply_settings
    from engine.agents.chat.runner import ChatRunner

    apply_settings(services.settings, args.setting)
    model = ScriptedModel(args.step_s, args.side_s)
    offline_model(services, model)
    runner = ChatRunner(services)
    timers = Timers(args.trace)
    timers.install()
    results = {"repeats": args.repeats, "settings": list(args.setting), "missing": timers.missing,
               "price_step_s": args.price_step_s, "price_side_s": args.price_side_s, "scenarios": {}, "turns": {}}
    try:
        for index in range(args.warm_up):          # imports, first-use caches, the model's measured tool calls
            await one_turn(services, runner, model, timers, "fix", folder / f"warm-up-{index}")
        for name in args.scenarios:
            turns = []
            for repeat in range(args.repeats):
                turns.append(await one_turn(services, runner, model, timers, name, folder / f"{name}-{repeat}"))
                print(f"{name} {repeat + 1}: {turns[-1]['total_s']:.2f} s", file=sys.stderr, flush=True)
            results["scenarios"][name] = median_turn(turns)
            results["turns"][name] = turns
        await asyncio.gather(*runner._background, return_exceptions=True)
    finally:
        timers.uninstall()
    return results


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--scenarios", nargs="+", choices=SCENARIOS, default=list(SCENARIOS))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--warm-up", type=int, default=WARM_UP,
                        help="unmeasured turns first: imports, caches, and enough measured tool calls that the "
                             "small model's safe mode (agentless_mode auto) stops depending on the turn's position")
    parser.add_argument("--step-s", type=float, default=0.0, help="seconds each step's model call takes")
    parser.add_argument("--side-s", type=float, default=0.0, help="seconds each side question takes")
    parser.add_argument("--price-step-s", type=float, default=PRICE_STEP_S)
    parser.add_argument("--price-side-s", type=float, default=PRICE_SIDE_S)
    parser.add_argument("--setting", action="append", default=[], metavar="SECTION.KEY=VALUE",
                        help="a setting changed for the run (an A/B), e.g. agent.coding_direct_start=off")
    parser.add_argument("--work-dir", default="", help="the run's scratch folder (default: a new temporary one)")
    parser.add_argument("--trace", action="store_true", help="every phase's start and end on stderr")
    parser.add_argument("--json", default="")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    from bench.latency.engine_overhead import isolated_services

    args = arguments(argv)
    folder = Path(tempfile.mkdtemp(prefix="carlegid_coding_overhead_", dir=args.work_dir or None))
    try:
        services = isolated_services(folder / "engine")
        results = asyncio.run(measure(services, args, folder))
        services.database.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    print(report(results))
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1, default=str) + "\n", encoding="utf-8")
    sys.stdout.flush()
    os._exit(0)                # the engine's daemon threads and executors are not waited for: the numbers are out


if __name__ == "__main__":
    sys.exit(main())
