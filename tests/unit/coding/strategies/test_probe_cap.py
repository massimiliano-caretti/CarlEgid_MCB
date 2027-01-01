"""
Probe nudge and cap in FULL coding turns (engine/coding/strategies/probe_scripts.py; agent.probe_nudge, agent.probe_cap):

  - defaults: the nudge is on and the cap is 3 for every coding turn (auto = lean turns only is still accepted; 0 = no cap);
  - the counter: a run of probes ends with an edit OR a run_tests; the nudge once per run at the 2nd probe, the refusal
    from the 4th on; after_call gives a step back the progress it had before a probe (a probe is never progress);
  - the agent loop with a scripted model (the real permission / refusal path, the tools' run() faked): the 4th probe is
    NOT RUN (the tool never runs, its result is the refusal, the trace has the event), the nudge reaches the model after
    the 2nd, a read_file ends the refusals; cap 0 runs every probe; nudge off + cap 0 = no note, no refusal, no counter;
  - the strategy override table accepts probe_cap per model (a count) and the reader follows it inside the turn.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.agents.strategy import strategy_overrides as O
from engine.coding.strategies import probe_scripts as S
from engine.llm.residency.memory_planner import GpuMemory, MemoryPlanner
from engine.llm.catalogue.model_registry import ModelInfo
from engine.llm.context.context_builder import ContextBuilder
from tests.unit.agents.loop.test_agent_robustness import NUM_CTX, FakeOllama

PROBE = "import calc\nprint(calc.average([1]))\nprint('a')\nprint('b')\n"
REAL_SCRIPT = "for path in files:\n    convert(path)\nprint('done')\n"


def settings(nudge="on", cap=3):
    return SimpleNamespace(agent=SimpleNamespace(probe_nudge=nudge, probe_cap=cap))


def probe_call(name="run_python", code=PROBE):
    return {"name": name, "arguments": {"code": code}}


# --------------------------------------------------------------------------- #
# Settings and the counter
# --------------------------------------------------------------------------- #

def test_counter_from_the_settings():
    counter = S.counter_for(settings())
    assert counter is not None and (counter.limit, counter.cap) == (S.PROBE_LIMIT, 3)
    assert S.counter_for(settings("auto", 3)).limit == 0                     # auto: no nudge in a full turn, the cap stays
    assert S.counter_for(settings("auto", 0), lean=True).limit == S.PROBE_LIMIT
    assert S.counter_for(settings("off", 0)) is None                         # both off: no counter at all
    assert S.counter_for(settings(False, None)) is None
    assert S.cap_of(settings(cap="many")) == S.PROBE_CAP and S.cap_of(settings(cap=-2)) == 0
    assert S.enabled(SimpleNamespace(agent=SimpleNamespace()))              # the default of the setting is on


def test_a_run_ends_with_an_edit_or_a_test_run_and_the_cap_refuses_the_fourth():
    counter = S.ProbeCounter(limit=2, cap=3)
    assert counter.observe("run_python", {"code": PROBE}, changed=False) == ""
    assert counter.observe("python_session", {"code": PROBE}, changed=False).startswith("[2 debugging scripts")
    assert counter.refusal("run_python", {"code": PROBE}) == ""             # the third still runs
    assert counter.observe("run_python", {"code": PROBE}, changed=False) == ""
    refusal = counter.refusal("run_python", {"code": PROBE})
    assert refusal.startswith("NOT RUN: 3 debugging scripts") and "run_tests" in refusal and counter.refusals == 1
    assert counter.refusal("run_python", {"code": REAL_SCRIPT}) == ""       # not a probe: runs
    assert counter.refusal("read_file", {"path": "a"}) == ""
    assert counter.observe("run_tests", {}, changed=False) == ""            # a test run ends the run of probes
    assert counter.run == 0 and counter.refusal("run_python", {"code": PROBE}) == ""
    counter.observe("run_python", {"code": PROBE}, changed=False)
    assert counter.observe("run_python", {"code": PROBE}, changed=False) and counter.nudges == 2   # nudged again
    counter.observe("edit_file", {"path": "a"}, changed=True)              # an edit too
    assert counter.run == 0 and not counter.nudged
    assert S.ProbeCounter(limit=2, cap=0).refusal("run_python", {"code": PROBE}) == ""   # 0 = no cap
    quiet = S.ProbeCounter(limit=0, cap=3)                                  # cap without the nudge
    assert all(quiet.observe("run_python", {"code": PROBE}, False) == "" for _ in range(3)) and quiet.nudges == 0
    assert quiet.refusal("run_python", {"code": PROBE})


def test_a_probe_is_never_progress_and_the_glue_notes_and_traces():
    events, notes = [], []
    loop = SimpleNamespace(_step_progress=True, add_note=notes.append,
                           _trace=SimpleNamespace(event=lambda kind, text, **extra: events.append(kind)))
    counter = S.ProbeCounter(limit=2, cap=3)
    counter.after_call(loop, probe_call(), edited=False, progress_before=False)
    assert loop._step_progress is False                                     # the credit of the probe is given back
    loop._step_progress = True
    counter.after_call(loop, {"name": "read_file", "arguments": {"path": "a"}}, edited=False, progress_before=False)
    assert loop._step_progress is True                                      # a read keeps its progress
    counter.after_call(loop, probe_call(), edited=False, progress_before=True)
    assert notes and notes[0].startswith("[2 debugging scripts") and events == ["probe_nudge"]
    counter.after_call(loop, probe_call(), edited=False, progress_before=True)
    assert counter.refuse(loop, probe_call()).startswith("NOT RUN") and events[-1] == "probe_cap"
    assert counter.refuse(loop, {"name": "read_file", "arguments": {}}) == ""


# --------------------------------------------------------------------------- #
# The agent loop with a scripted model
# --------------------------------------------------------------------------- #

def call(name, **arguments):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def make_h(services, monkeypatch):
    """The robustness harness without its tool-run fake: the real permission / refusal path, the tools' run() faked."""
    from engine.tools.framework.base import ToolResult

    fake = FakeOllama()
    services.ollama = fake
    services.context_builder = ContextBuilder(NUM_CTX)
    planner = MemoryPlanner(fake, NUM_CTX)

    async def no_gpu():
        return GpuMemory()

    planner.gpu = no_gpu
    services.memory_planner = planner
    ran: list[dict] = []

    def faked(name):
        tool = services.tools.get(name)

        async def run(self, arguments, context):
            ran.append({"name": name, **arguments})
            return ToolResult(f"{name} ok")

        monkeypatch.setattr(type(tool), "run", run)
        services.permissions.set_policy(name, "auto")
        return tool

    tools = [faked("run_python"), faked("read_file")]
    services.settings.agent.first_token_warning_s = 0
    services.settings.agent.trace = "always"
    conversation = services.conversations.create_conversation()
    return SimpleNamespace(services=services, fake=fake, conversation_id=conversation["id"], ran=ran, tools=tools)


async def run_loop(h, script):
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import PersistentTranscript
    from engine.tools.framework.base import ToolContext

    services = h.services
    services.conversations.add_message(h.conversation_id, "user", "Fix the bug in calc.py")

    async def build_prompt():
        return PromptParts("You are a coding agent.", "[Context of the turn] time: 10:00")

    async def emit(event):
        return None

    model = ModelInfo(name="coder:30b", capabilities=["tools"], context_length=NUM_CTX)
    h.fake.script = [(message, {}) for message in script]
    h.fake.start_turn(len(script))
    context = ToolContext(conversation_id=h.conversation_id, model_name=model.name, services=services, emit=emit)
    loop = AgentLoop(services, AgentConfig(model=model, tools=h.tools, max_steps=len(script) + 3, coding=True,
                                           initial_analysis=False),
                     PersistentTranscript(services, h.conversation_id), context, build_prompt)
    return loop, await loop.run()


SCRIPT = [call("run_python", code=PROBE), call("run_python", code=PROBE + "print('c')\n"),
          call("run_python", code=PROBE + "print('d')\n"), call("run_python", code=PROBE + "print('e')\n"),
          call("read_file", path="calc.py"), call("run_python", code=PROBE + "print('f')\n"),
          {"content": "Done: the cause is in average()."}]


def texts(requests):
    return "\n".join(str(m.get("content") or "") for r in requests for m in r["messages"])


def test_the_fourth_probe_is_not_run_until_a_read_or_edit(services, monkeypatch):
    h = make_h(services, monkeypatch)
    loop, final = asyncio.run(run_loop(h, SCRIPT))
    assert final.startswith("Done") and loop.probes is not None and loop.probes.refusals == 2
    # 3 probes ran, the 4th did not; the read_file is not a reset (only an edit is): the 6th is refused too
    assert [r["name"] for r in h.ran] == ["run_python", "run_python", "run_python", "read_file"]
    results = [m["content"] for m in h.fake.requests[-1]["messages"] if m.get("role") == "tool"]   # the whole history
    refused = [text for text in results if text.startswith("ERROR: NOT RUN: 3 debugging scripts")]
    assert len(refused) == 2 and "read_file" in refused[0]                 # a tool error the model can act on
    assert "[2 debugging scripts in a row" in texts(h.fake.requests)        # the nudge reached the model
    kinds = [json.loads(line).get("kind") for line in loop.trace.path.read_text().splitlines()]
    assert "probe_cap" in kinds and "probe_nudge" in kinds


def test_cap_zero_runs_every_probe_and_both_off_is_silent(services, monkeypatch):
    h = make_h(services, monkeypatch)
    services.settings.agent.probe_cap = 0
    loop, _ = asyncio.run(run_loop(h, SCRIPT))
    assert loop.probes is not None and loop.probes.cap == 0 and loop.probes.refusals == 0
    assert [r["name"] for r in h.ran].count("run_python") == 5             # every probe ran
    assert "NOT RUN" not in texts(h.fake.requests) and "[2 debugging scripts in a row" in texts(h.fake.requests)

    quiet = make_h(services, monkeypatch)
    services.settings.agent.probe_nudge = "off"
    loop, _ = asyncio.run(run_loop(quiet, SCRIPT))
    assert loop.probes is None and [r["name"] for r in quiet.ran].count("run_python") == 5
    assert "NOT RUN" not in texts(quiet.fake.requests) and "debugging scripts" not in texts(quiet.fake.requests)


# --------------------------------------------------------------------------- #
# Per-model override
# --------------------------------------------------------------------------- #

def test_override_table_accepts_the_cap_as_a_count():
    def settings_with(table):
        return SimpleNamespace(agent=SimpleNamespace(strategy_overrides=table, probe_nudge="on", probe_cap=3))

    model = SimpleNamespace(name="m", prompt_family="")
    applied = O.resolve(settings_with({"m": {"probe_cap": 0, "probe_nudge": "off"}}), model, "bug")
    assert applied == {"probe_cap": (0, "m"), "probe_nudge": ("off", "m")}
    for bad in (-1, True, "3", 2.5):
        assert "probe_cap" not in O.resolve(settings_with({"m": {"probe_cap": bad}}), model, "bug")
    table = settings_with({"m": {"probe_cap": 5}})
    services = SimpleNamespace(settings=table)

    async def scenario():
        state = await O.begin_turn(services, model, True, "Fix the bug in x.py", None)
        inside = (S.cap_of(table), S.counter_for(table).cap)
        O.end_turn(state)
        return inside, S.cap_of(table)

    assert asyncio.run(scenario()) == ((5, 5), 3)


def test_inline_shell_scripts_count_as_probes():
    """G32: v2 task 02 ran `python -c` through run_shell, past the cap; a command that runs a file is no probe."""
    counter = S.ProbeCounter(limit=0, cap=2)
    for command in ('python -c "print(1)"', 'cd src && python3 -c "print(2)"', "node -e 'console.log(3)'",
                    '/usr/bin/python3.12 -c "print(4)"'):
        assert counter.is_probe("run_shell", {"command": command}), command
    for command in ("python script.py", "git log -c", "pytest -c ci.ini"):
        assert not counter.is_probe("run_shell", {"command": command}), command
    counter.observe("run_shell", {"command": 'python -c "print(1)"'}, False)
    counter.observe("run_shell", {"command": 'python -c "print(2)"'}, False)
    assert counter.refusal("run_shell", {"command": 'python -c "print(3)"'})
