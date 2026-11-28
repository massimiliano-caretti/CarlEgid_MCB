"""P21: one compact example of a similar verified workflow for small models (engine/agents/tool_choice/workflow_examples.py)."""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

from engine.agents.loop import context_budget as cb
from engine.agents.loop.task_state_compactor import STATE_SECTIONS, TASK_STATE_LABEL
from engine.agents.tool_choice import workflow_examples as wf
from engine.llm.context.context_builder import estimate_text_tokens


def tool(name, arguments, ok=True, output=""):
    return {"kind": "tool", "name": name, "arguments": json.dumps(arguments), "ok": ok, "output_head": output}


def run_events(final_ok=True):
    return [
        {"kind": "decision", "type": "routing"},
        tool("update_todos", {"items": []}),
        tool("search_code", {"pattern": "parse_date"}, output="parsing.py:12: def parse_date(text):"),
        tool("read_file", {"path": "parsing.py"}),
        tool("read_file", {"path": "tests/test_parsing.py"}),
        tool("run_tests", {"path": "tests/test_parsing.py"}, ok=False),
        {"kind": "test", "source": "run_tests", "ok": False, "passed": 13, "failed": 1},
        tool("edit_file", {"path": "parsing.py", "old_text": "x", "new_text": "y"}, ok=False),     # failed: left out
        tool("replace_symbol", {"path": "parsing.py", "symbol": "parse_date", "content": "..."}),
        {"kind": "patch", "path": "parsing.py", "tool": "replace_symbol"},
        tool("run_tests", {}, ok=final_ok),
        {"kind": "test", "source": "run_tests", "ok": final_ok, "passed": 14, "failed": 0 if final_ok else 1},
        {"kind": "stop", "status": "finished"},
    ]


def test_steps_are_extracted_from_the_run_events():
    steps = wf.compact_steps(run_events())
    assert steps == [
        "localize: search_code 'parse_date' -> parsing.py:12",
        "read parsing.py, tests/test_parsing.py",
        "reproduce: run_tests tests/test_parsing.py -> 1 failing",
        "edit parsing.py (replace_symbol parse_date)",
        "verify: run_tests -> all passed (14)",
    ]
    long = [tool("read_file", {"path": f"f{i}.py"}) if i % 2 else tool("search_code", {"pattern": f"p{i}"})
            for i in range(30)]
    assert len(wf.compact_steps(long)) <= wf.MAX_STEPS
    # A run_tests call that failed as a call (no test result) is not a step; the automatic final check closes the list
    events = run_events(final_ok=False)[:-2] + [{"kind": "test", "source": "run_tests", "ok": False},
                                                {"kind": "test", "source": "final", "ok": True, "passed": 14}]
    assert wf.compact_steps(events)[-1] == "verify (automatic check): tests -> all passed (14)"
    assert not [s for s in wf.compact_steps(events) if s.startswith("verify: run_tests")]
    # Arguments cut by short_json still give their simple fields
    assert wf._arguments('{"path": "a.py", "content": "very long') == {"path": "a.py"}


def test_only_verified_successful_runs_qualify():
    run = {"status": "finished"}
    assert wf.rejection(run, {}, run_events()) is None
    assert wf.rejection(run, {}, run_events(final_ok=False)) == "not_verified"
    assert wf.rejection({"status": "step_limit"}, {}, run_events()) == "not_finished"
    assert wf.rejection(run, {}, [e for e in run_events() if e["kind"] != "patch"]) == "no_edit"
    assert wf.rejection(run, {"verification": {"summary": {"tests_status": "failed"}}}, run_events()) == "not_verified"
    blocking = {"verification": {"summary": {"tests_status": "passed"}, "findings": [{"blocking": True}]}}
    assert wf.rejection(run, blocking, run_events()) == "blocking_findings"
    assert wf.rejection(run, {"claims": {"contradicted": 1}}, run_events()) == "contradicted_claims"
    denied = run_events()[:-3] + [{**tool("run_shell", {"command": "rm x"}), "denied": True}] + run_events()[-3:]
    assert wf.rejection(run, {}, denied) == "permission_denied"


def test_note_is_compact_and_capped():
    steps = wf.compact_steps(run_events())
    note = wf.example_note("Fix parse_date in parsing.py: it crashes on ISO dates", steps)
    assert note.startswith(wf.NOTE_TITLE) and "1. localize: search_code" in note and "5. verify" in note
    assert estimate_text_tokens(note) <= wf.MAX_NOTE_TOKENS
    many = [f"edit module_{i}/very/long/path/name_{i}.py (replace_symbol function_number_{i})" for i in range(8)]
    capped = wf.example_note("x " * 300, many)
    assert estimate_text_tokens(capped) <= wf.MAX_NOTE_TOKENS
    assert wf.example_note("anything", []) == ""


def test_secrets_are_masked_and_home_hidden(monkeypatch):
    token = "ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"
    monkeypatch.setenv("HOME", "/home/someone")
    text = wf.scrub(f"use token {token} in /home/someone/proj/app.py")
    assert token not in text and "secret masked" in text and "~/proj/app.py" in text


# --------------------------------------------------------------------------- #
# Store and similarity
# --------------------------------------------------------------------------- #

def test_store_threshold_newest_first_cap_and_user_scope(services):
    store = wf.WorkflowExampleStore(services.database)
    steps = ["edit a.py (edit_file)", "verify: run_tests -> all passed"]
    store.add("u1", None, "r1", "fix a", steps, "m", "emb", [1.0, 0.0, 0.0])
    store.add("u1", None, "r2", "fix b", steps, "m", "emb", [0.0, 1.0, 0.0])
    assert store.best("u1", "emb", [0.9, 0.1, 0.0])[1]["request"] == "fix a"          # cosine 0.99
    assert store.best("u1", "emb", [0.7, 0.7, 0.0]) is None                           # 0.71 < MIN_SIMILARITY
    assert store.best("u2", "emb", [1.0, 0.0, 0.0]) is None                           # another user's: never
    assert store.best("u1", "other-embedder", [1.0, 0.0, 0.0]) is None              # other vector space: never
    store.add("u1", None, "r3", "fix a again", steps, "m", "emb", [1.0, 0.0, 0.001])  # same request: replaces
    assert store.count("u1") == 2 and store.best("u1", "emb", [1.0, 0.0, 0.0])[1]["request"] == "fix a again"
    for i in range(5):
        store.add("u3", None, f"x{i}", f"task {i}", steps, "m", "emb", [float(i), 1.0, 2.0 * i], max_per_user=3)
    assert store.count("u3") == 3                                                     # newest kept


def test_small_models_only_and_off_by_default():
    from engine.core.settings import AgentSettings

    small = SimpleNamespace(name="qwen3:4b", parameter_size="4.0B", has_tools=True)
    big = SimpleNamespace(name="qwen3:32b", parameter_size="32B", has_tools=True)
    off = SimpleNamespace(agent=AgentSettings())
    assert AgentSettings().workflow_examples is False and not wf.enabled(off)
    assert not wf.wants_example(small, off, coding=True)
    on = SimpleNamespace(agent=SimpleNamespace(workflow_examples=True, assist_off=[]))
    assert wf.wants_example(small, on, coding=True)
    assert not wf.wants_example(small, on, coding=False)
    assert not wf.wants_example(big, on, coding=True)
    assert not wf.wants_example(small, SimpleNamespace(agent=SimpleNamespace(workflow_examples=True,
                                                                             assist_off=["workflow_example"])), True)


def test_budget_keeps_the_example_when_it_fits_and_drops_it_first_when_not():
    from tests.unit.agents.prompts.test_context_budget import fake_runner, memory

    model = SimpleNamespace(name="m")
    note = wf.example_note("Fix parse_date", wf.compact_steps(run_events()))
    fits = fake_runner()._budget_context(model, cb.CODING, [], [], [], "", protected=[], workflow_example=(note, 0.9))
    assert fits.workflow_example == note
    big = [memory(i, 0.5 + i / 100, "fact " * 300, kind="project") for i in range(5)]
    full = fake_runner(window=4096)._budget_context(model, cb.CODING, big, [], [], "", protected=[],
                                                    workflow_example=(note, 0.99))
    assert full.workflow_example == ""                                  # low priority: the first to go
    assert full.memories                                                # the best memory stays
    other = fake_runner()._budget_context(model, cb.CONVERSATION, [], [], [], "", protected=[],
                                          workflow_example=(note, 0.9))
    assert other.workflow_example == ""                                 # only coding turns
    none = fake_runner()._budget_context(model, cb.CODING, big[:1], [], [], "", protected=[])
    assert none.workflow_example == ""


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real ChatRunner
# --------------------------------------------------------------------------- #

MODEL = "m-small"
BUGGY = "def average(values):\n    return sum(values) / len(values)\n"
FIXED = "def average(values):\n    if not values:\n        return 0.0\n    return sum(values) / len(values)\n"
TESTS = ("from calc import average\n\n\ndef test_average():\n    assert average([1, 2, 3]) == 2\n\n\n"
         "def test_empty():\n    assert average([]) == 0.0\n")
FIRST = "Fix the bug in calc.py: average() crashes on an empty list, it should return 0.0 instead"
SECOND = "Fix the bug in calc.py: median() crashes on an empty list, it should return 0.0 instead"


COMPACTION_KEYS = [key for key, _ in STATE_SECTIONS]       # the structured compaction answer (a JSON object)


def call(name, **arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


class ScriptedModel:
    def __init__(self):
        self.calls: list[list[dict]] = []
        self.scripts: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        last = str(messages[-1].get("content") or "") if messages else ""
        if last.startswith("[Before using the tools]"):
            chunk = {"message": {"content": "Analysis: fix calc.py."}, "done": True}
        elif last.startswith("[Internal context compaction request"):     # a side question, not a step of the script
            chunk = {"message": {"content": json.dumps(dict.fromkeys(COMPACTION_KEYS, "as above"))}, "done": True}
        elif self.scripts:
            chunk = self.scripts.pop(0)
        else:
            chunk = {"message": {"content": "Fixed average() in calc.py; the tests pass."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def bag_of_words(texts):
    vectors = []
    for text in texts:
        vector = [0.0] * 64
        for word in re.findall(r"\w+", text.lower()):
            vector[sum(map(ord, word)) % 64] += 1.0
        vectors.append(vector)
    return vectors


def runner_with_small_model(services, project, enabled=True, context_length=8192):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=context_length, parameter_size="4.0B")
    fake = ScriptedModel()
    embedded: list[list[str]] = []

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def embed(model_name, texts):
        embedded.append(list(texts))
        return bag_of_words(texts)

    async def options_for(*args, **kwargs):
        return {"num_ctx": context_length}

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "run_tests")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.settings.agent.workflow_examples = enabled
    services.settings.agent.few_shot_max_params_b = 0
    # The scripted steps are not a measurement of a real model: safe mode follows the size class in every turn
    # (agent.agentless_measured would turn it off once ten scripted steps "measured" a perfect tool-call reliability)
    services.settings.agent.agentless_measured = False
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
    services.knowledge = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = embed
    for name in ("write_file", "run_tests", "search_code", "read_file"):
        services.permissions.set_policy(name, "auto")
    return ChatRunner(services), fake, embedded


def fix_script(function="average"):
    return [call("search_code", pattern=f"def {function}"),
            call("read_file", path="calc.py"),
            call("write_file", path="calc.py", content=FIXED.replace("average", function)),
            call("run_tests"),
            {"message": {"content": f"Fixed {function}() in calc.py; the tests pass."}, "done": True}]


def make_project(tmp_path, function="average"):
    project = tmp_path / "proj"
    (project / "tests").mkdir(parents=True)
    (project / "calc.py").write_text(BUGGY.replace("average", function))
    (project / "tests" / "test_calc.py").write_text(TESTS.replace("average", function))
    return project


def system_text(messages):
    """Everything a request sends (system prompt, turn note, request, step notes), one message per paragraph."""
    return "\n".join(str(m.get("content")) for m in messages)


def test_two_turns_the_verified_fix_is_stored_and_the_similar_request_gets_it(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from engine.memory.learning_proposals import confirm_learning_proposal
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    runner, fake, embedded = runner_with_small_model(services, project)
    store = wf.WorkflowExampleStore(services.database)

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        events1 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        # The verified workflow is PROPOSED on a card (To-do list 2, C7): nothing stored until the user confirms
        assert store.count(None) == 0
        cards = [a for m in services.conversations.list_messages(conversation["id"]) for a in (m.get("attachments") or [])
                 if a.get("kind") == "proposal" and a.get("proposal_kind") == "workflow"]
        assert len(cards) == 1 and cards[0]["steps"], cards
        await confirm_learning_proposal(services, cards[0]["proposal_id"], None)
        calls1 = len(fake.calls)
        (project / "calc.py").write_text(BUGGY.replace("average", "median") + FIXED)
        (project / "tests" / "test_calc.py").write_text(TESTS + TESTS.replace("average", "median"))
        fake.scripts = [call("read_file", path="calc.py"),
                        call("write_file", path="calc.py", content=FIXED + FIXED.replace("average", "median")),
                        call("run_tests"),
                        {"message": {"content": "Fixed median() too; the tests pass."}, "done": True}]
        events2 = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=SECOND,
                                                                 model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, events1, events2, calls1

    conversation, events1, events2, calls1 = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"], [e for e in events if e["type"] == "error"]
    # Turn 1: no example yet (empty store); its verified workflow, once confirmed, is stored with the request
    assert wf.NOTE_TITLE not in system_text(fake.calls[0])
    rows = services.database.query("SELECT * FROM workflow_examples")
    assert len(rows) >= 1, "turn 1 not stored"
    first_row = [r for r in rows if r["request"] == FIRST][0]
    steps = json.loads(first_row["steps"])
    assert steps[0].startswith("localize: search_code") and any(s.startswith("edit calc.py") for s in steps)
    assert steps[-1].startswith("verify: run_tests") and "passed" in steps[-1]
    assert first_row["conversation_id"] == conversation["id"]
    # Turn 2: the similar request gets the example in the turn note, the same bytes in every request of the turn that
    # still holds the request (on an 8k model a mid-turn compaction may replace the request and its note with the
    # durable task state, which then names the goal: by design a new window, not a change of the note)
    turn2 = [c for c in fake.calls[calls1:] if any(SECOND in str(m.get("content")) and
                                                   not str(m.get("content")).startswith(TASK_STATE_LABEL)
                                                   for m in c if m["role"] == "user")]
    assert len(turn2) >= 2 and wf.NOTE_TITLE in system_text(turn2[0]) and FIRST in system_text(turn2[0])
    notes = [m["content"] for c in turn2 for m in c if wf.NOTE_TITLE in str(m["content"])]
    assert len(notes) == len(turn2) and len(set(notes)) == 1            # fixed for the whole turn (prompt cache)
    assert "if not values" in (project / "calc.py").read_text().split("def median")[1]   # turn 2 did its work
    assert [FIRST] in embedded or any(FIRST in batch for batch in embedded)
    # The decision is on the Run page of turn 2
    run2 = runner.task_store.latest_run(conversation["id"])
    decisions = [e for e in runner.task_store.events(run2["id"]) if e["kind"] == "decision"
                 and e.get("type") == "workflow_example"]
    assert decisions and decisions[0]["kept"] is True
    # Deleting the chat deletes its examples
    services.conversations.delete_conversation(conversation["id"])
    assert store.count(None) == 0


def test_off_by_default_the_prompt_is_byte_identical_and_nothing_is_stored(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    project = make_project(tmp_path)
    monkeypatch.setattr(services.settings.agent, "auto_carlegid_md", False)   # the same project across the turns

    async def one_turn(enabled):
        (project / "calc.py").write_text(BUGGY)
        runner, fake, _ = runner_with_small_model(services, project, enabled=enabled)
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        fake.scripts = fix_script()
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=FIRST,
                                                       model=MODEL, language="en", verification="light")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return system_text(fake.calls[0])

    def stable(text):                       # the clock and the chat's own workspace folder differ between two chats
        return re.sub(r"[0-9a-f]{32}", "<id>", re.sub(r"\d{1,2}:\d{2}(:\d{2})?", "<time>", text))

    store = wf.WorkflowExampleStore(services.database)
    steps = ["edit calc.py (write_file)", "verify: run_tests -> all passed"]
    store.add("someone-else", None, "r0", FIRST, steps, MODEL, services.settings.memory.embedding_model,
              bag_of_words([FIRST])[0])
    on_without_match = asyncio.run(one_turn(True))          # on, but nothing of this user: no section
    store.add(None, None, "r1", FIRST, steps, MODEL, services.settings.memory.embedding_model, bag_of_words([FIRST])[0])
    count = store.count(None)
    calls = []
    original_lookup = wf.lookup

    async def spy(*args, **kwargs):
        calls.append(args)
        return await original_lookup(*args, **kwargs)

    monkeypatch.setattr(wf, "lookup", spy)
    off = asyncio.run(one_turn(False))
    assert not calls and store.count(None) == count          # off: never looked up, nothing stored
    assert wf.NOTE_TITLE not in off
    assert stable(off) == stable(on_without_match)           # byte-identical to a turn without any example
    on = asyncio.run(one_turn(True))
    assert calls and wf.NOTE_TITLE in on
    assert stable(on.replace("\n\n" + wf.example_note(FIRST, steps), "")) == stable(off)


def test_frozen_autonomous_and_temporary_turns_never_store(services):
    task_store = SimpleNamespace(run=lambda run_id: {"status": "finished"}, state=lambda run_id: {},
                                 events=lambda run_id: run_events())
    settings = SimpleNamespace(agent=SimpleNamespace(workflow_examples=True), memory=SimpleNamespace(embedding_model="e"))

    async def embed(model, texts):
        return [[1.0, 0.0]]

    fake_services = SimpleNamespace(settings=settings, database=services.database, ollama=SimpleNamespace(embed=embed))
    recorder = SimpleNamespace(run_id="r")

    def request(**flags):
        return SimpleNamespace(**{"temporary": False, "freeze_memory": False, "autonomous": False,
                                  "restricted": False, "user_id": None, **flags})

    async def record(req):
        return await wf.record_turn(fake_services, task_store, recorder, req, {}, True, "m", "Fix parse_date")

    assert asyncio.run(record(request(freeze_memory=True))) == "frozen_memory"
    assert asyncio.run(record(request(autonomous=True))) == "autonomous"
    assert asyncio.run(record(request(temporary=True))) == "temporary_chat"
    assert asyncio.run(record(request(restricted=True))) == "restricted_user"
    assert wf.WorkflowExampleStore(services.database).count(None) == 0
    assert asyncio.run(record(request())) == ""
    assert wf.WorkflowExampleStore(services.database).count(None) == 1
    settings.agent.workflow_examples = False
    assert asyncio.run(record(request())) is None                      # off: nothing at all
