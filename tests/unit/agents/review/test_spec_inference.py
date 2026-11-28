"""
Specification inference before patching (engine/coding/analysis/spec_inference.py, SpecRover): material from docstrings,
tests, issue and callers; the bounded side question; skip rules (trivial, small models, off); the reviewer's
yardstick; and a MULTI-TURN bug fix through the chat runner (spec note appended, prefix contract kept, second
turn fine).
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.review.reviewer import ReviewInputs, review_task
from engine.coding.analysis import localization as L
from engine.coding import repo_index
from engine.coding.analysis import spec_inference as S
from tests.unit.coding.strategies.test_localization_reproduction import (BUG_REQUEST, MODEL, REPO, REPRO_TEST, FakeRunTests, ScriptedModel,
                                                  tool_call, write)

SPEC_ANSWER = ("Here is the spec:\n- apply_discount(amount, rate) returns amount reduced by rate (0.1 = 10%), rounded "
               "to 2 decimals\n- rate 0 returns amount unchanged\n* invoice_total applies the discount once to the sum\n"
               "```\nnot a bullet\n```")


@pytest.fixture(autouse=True)
def index_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_REPO_INDEX_DIR", str(tmp_path / "repo-index-db"))
    roots = []
    yield roots
    for root in roots:
        repo_index.wait_for_build(root, 30)
        repo_index.forget(root)


def symbol(path, name, start, end):
    return L.SymbolInfo(path, name, "function", start, end)


def test_clean_spec_keeps_only_bullets():
    spec = S.clean_spec(SPEC_ANSWER)
    assert spec.splitlines() == [
        "- apply_discount(amount, rate) returns amount reduced by rate (0.1 = 10%), rounded to 2 decimals",
        "- rate 0 returns amount unchanged", "- invoice_total applies the discount once to the sum"]
    assert S.clean_spec("<think>- hidden</think>No bullets here.") == ""
    assert len(S.clean_spec("\n".join(f"- point {n}" for n in range(20))).splitlines()) == 8


def test_material_has_docstrings_tests_and_callers(tmp_path, index_dir):
    root = write(tmp_path / "proj", REPO)
    index_dir.append(root)
    assert repo_index.get_index(root).refresh()["complete"]
    text = S.material(root, [symbol("app/money.py", "apply_discount", 1, 3), symbol("app/billing.py", "invoice_total", 5, 8)])
    assert "### app/money.py:1-3 (apply_discount)" in text and "Amount after a percentage discount." in text
    assert "## Tests that call them" in text and "tests/test_billing.py" in text and "invoice_total([100, 50]) == 150" in text
    assert "## Callers" in text and "app/report.py" in text
    assert len(text) <= S.MAX_MATERIAL_CHARS + 4
    assert S.material(root, []) == ""


def test_skip_rules():
    located = SimpleNamespace(symbols=[symbol("a.py", "f", 1, 2)], frames=[], failing_tests=[], sources=["model"],
                              elapsed_s=3.0)
    assert S.trivial("fix it", located)                                      # one-liner, no traceback
    assert not S.trivial(BUG_REQUEST, located)
    assert S.trivial(BUG_REQUEST, SimpleNamespace(symbols=[]))              # nothing localized
    small = SimpleNamespace(size_class="small")
    assert not S.too_costly(small, located, 30.0)                            # fast enough
    assert S.too_costly(small, SimpleNamespace(**{**located.__dict__, "elapsed_s": 20.0}), 30.0)
    assert S.too_costly(small, SimpleNamespace(**{**located.__dict__, "sources": ["index"]}), 30.0)
    assert not S.too_costly(SimpleNamespace(size_class="large"), SimpleNamespace(sources=[], elapsed_s=99), 30.0)
    assert S.is_bug_turn(BUG_REQUEST) and not S.is_bug_turn("Add a CSV export to the report")


def test_infer_spec_bounded_and_failure_tolerant(tmp_path):
    root = write(tmp_path / "proj", REPO)
    asked = []

    async def ask(request, tokens):
        asked.append((request, tokens))
        return SPEC_ANSWER

    spec = asyncio.run(S.infer_spec(root, BUG_REQUEST, [symbol("app/money.py", "apply_discount", 1, 3)], ask))
    assert spec.startswith("- apply_discount") and asked[0][1] == S.ANSWER_TOKENS
    assert "[Specification before the fix]" in asked[0][0] and "## Issue\ninvoice_total()" in asked[0][0]

    async def slow(request, tokens):
        await asyncio.sleep(5)
        return SPEC_ANSWER

    async def broken(request, tokens):
        raise RuntimeError("model gone")

    symbols = [symbol("app/money.py", "apply_discount", 1, 3)]
    assert asyncio.run(S.infer_spec(root, BUG_REQUEST, symbols, slow, max_s=1.0)) == ""
    assert asyncio.run(S.infer_spec(root, BUG_REQUEST, symbols, broken)) == ""


def test_reviewer_gets_the_spec_as_yardstick():
    task = review_task(ReviewInputs("Fix the discount", "-a\n+b", spec="- rate 0 returns amount unchanged"))
    assert "## Intended behaviour" in task and "- rate 0 returns amount unchanged" in task and "yardstick" in task
    assert task.index("## Intended behaviour") < task.index("## Changes of this turn")
    assert "## Intended behaviour" not in review_task(ReviewInputs("Fix", "-a\n+b"))


def test_coordinator_hands_the_spec_to_the_reviewer(tmp_path):
    from engine.agents.review.coordinator import review_coding_turn
    from tests.unit.agents.review.test_review_layer import GOOD_JSON, FakeLoop, FakeSession, collect_events, factory_for, fake_context

    async def clean_verify(*args, **kwargs):
        return []

    session = FakeSession([GOOD_JSON.replace("high", "low")])
    loop = FakeLoop()
    loop.behaviour_spec = "- div(a, 0) raises ZeroDivisionError"
    emit = asyncio.run(collect_events([]))
    asyncio.run(review_coding_turn(loop, fake_context(tmp_path), user_text="fix div", final_text="f", model_name="m",
                                   level="standard", emit=emit, verify=clean_verify, session_factory=factory_for(session),
                                   diff_fn=lambda ctx: "+x"))
    assert session.tasks and "- div(a, 0) raises ZeroDivisionError" in session.tasks[0]


def test_prepare_appends_the_note_and_respects_the_setting(tmp_path):
    root = write(tmp_path / "proj", REPO)
    asked = []

    async def early_query(request, tokens):
        asked.append(request)
        return SPEC_ANSWER

    async def status(text):
        pass

    def make_loop(enabled=True):
        services = SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(spec_inference=enabled)))
        loop = SimpleNamespace(_services=services, _ctx=SimpleNamespace(project_root=root, status=status),
                               _config=SimpleNamespace(model=SimpleNamespace(name="m:70b", has_tools=True,
                                                                            parameter_size="70B")),
                               notes=[], _early_query=early_query)
        loop.add_note = loop.notes.append
        return loop

    located = L.Localization(request=BUG_REQUEST, symbols=[symbol("app/money.py", "apply_discount", 1, 3)],
                             sources=["model"], elapsed_s=2.0)
    loop = make_loop()
    spec = asyncio.run(S.prepare(loop, BUG_REQUEST, located))
    assert spec and loop.behaviour_spec == spec and loop.notes == [f"{S.NOTE_TITLE}\n{spec}"]
    assert asyncio.run(S.prepare(loop, BUG_REQUEST, located)) == spec and len(asked) == 1     # once per turn
    off = make_loop(enabled=False)
    assert asyncio.run(S.prepare(off, BUG_REQUEST, located)) == "" and off.notes == []
    feature = make_loop()
    assert asyncio.run(S.prepare(feature, "Add a CSV export of the monthly report with one line per order", located)) == ""


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

class SpecModel(ScriptedModel):
    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        last = str(messages[-1]["content"]) if messages else ""
        if last.startswith("[Specification before the fix]"):
            self.side_questions.append(last)
            self.side_requests.append(json.loads(json.dumps(messages)))
            return {"content": SPEC_ANSWER}
        return await super().chat(model, messages, tools, think, options, **kwargs)


def test_multi_turn_bug_fix_with_spec_note(services, tmp_path, index_dir):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.llm.catalogue.model_registry import ModelInfo

    project = write(tmp_path / "billing_project", REPO)
    index_dir.append(project)
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    fake = SpecModel()
    run_tests = FakeRunTests(project)
    tools = [services.tools.get("read_file"), services.tools.get("write_file"), services.tools.get("edit_file"), run_tests]

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return list(tools)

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
    for name in ("write_file", "edit_file", "read_file"):
        services.permissions.set_policy(name, "auto")
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    services.conversations.update_conversation(conversation_id, code_folder=str(project))

    async def scenario():
        fake.scripts = [
            tool_call("write_file", {"path": "tests/test_repro_billing.py", "content": REPRO_TEST}),
            tool_call("run_tests", {"target": "tests/test_repro_billing.py"}),
            tool_call("read_file", {"path": "app/money.py"}),
            tool_call("edit_file", {"path": "app/money.py", "old_text": "(1 - 2 * rate)", "new_text": "(1 - rate)"}),
            tool_call("run_tests", {"target": "tests/test_repro_billing.py"}),
            {"message": {"content": "Fixed: the discount was applied twice."}, "done": True},
        ]
        events1 = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message=BUG_REQUEST, model=MODEL, language="en", verification="light"))]
        calls_before = len(fake.calls)
        fake.scripts = [{"message": {"content": "The rate was doubled."}, "done": True}]
        events2 = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message="Thanks, what was wrong?", model=MODEL, language="en",
            verification="light"))]
        await asyncio.gather(*runner._background, return_exceptions=True)
        return events1, events2, calls_before

    events1, events2, calls_before = asyncio.run(scenario())
    for events in (events1, events2):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    spec_questions = [q for q in fake.side_questions if q.startswith("[Specification before the fix]")]
    assert len(spec_questions) == 1 and "### app/money.py" in spec_questions[0]
    sent = [str(m.get("content")) for messages in fake.calls[:calls_before] for m in messages]
    spec_note = next(text for text in sent if S.NOTE_TITLE in text)
    assert "- rate 0 returns amount unchanged" in spec_note
    # Prefix contract: the spec side question extends the turn's prefix; the steps extend each other
    steps = [m for m in fake.calls[:calls_before] if str(m[0].get("content")).startswith("You are MainProfile")
             and not str(m[-1].get("content")).startswith("[Before using the tools]")]
    assert len(steps) >= 4 and all(steps[k][:len(steps[k - 1])] == steps[k - 1] for k in range(1, len(steps)))
    spec_request = next(r for r in fake.side_requests if str(r[-1]["content"]).startswith("[Specification before"))
    assert steps[0][:len(spec_request) - 1] == spec_request[:-1]
    # Second turn: a plain question, no new spec question, the chat continues
    assert len([q for q in fake.side_questions if q.startswith("[Specification before the fix]")]) == 1
    assert "(1 - rate)" in (project / "app/money.py").read_text()
