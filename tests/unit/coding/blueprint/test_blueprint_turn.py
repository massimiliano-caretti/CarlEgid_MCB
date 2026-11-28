"""Blueprints in a coding turn: sizing, drafting under schemas, questions, the brief, the proofs at the end."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

from engine.agents.modes import blueprint_turn
from engine.agents.strategy.difficulty import request_features
from engine.coding.blueprint import asking, brief, drafting, proofs, sizing, store, work
from engine.coding.blueprint.charter import Charter, Rule
from engine.coding.blueprint.model import Blueprint, Need, Question, Scenario, Step

NEEDS = {"title": "Export PDF", "intent": "the person sends reports",
         "needs": [{"id": "N-9", "text": "A report is exported as PDF", "priority": 1,
                    "scenarios": [{"given": "a report", "when": "exported", "then": "the file starts with %PDF"}],
                    "measures": [{"what": "export time", "target": "< 2 s"}]},
                   {"id": "N-9", "text": "The PDF has page numbers", "priority": 2,
                    "scenarios": [{"given": "3 pages", "when": "exported", "then": "pages 1, 2, 3 are numbered"}]}],
         "questions": [], "assumptions": ["A4 paper"]}
STEPS = {"steps": [{"id": "S-7", "does": "write the exporter", "serves": ["N-01", "N-99"], "after": [],
                    "files": ["./src/export.py"]},
                   {"id": "S-8", "does": "number the pages", "serves": ["N-02"], "after": ["S-7"],
                    "files": ["src/pages.py"]}]}


def _asker(*replies):
    calls = []

    async def ask(system, user, schema, tokens):
        calls.append({"system": system, "user": user, "schema": schema})
        return replies[min(len(calls) - 1, len(replies) - 1)]
    return ask, calls


# -- sizing -----------------------------------------------------------------------------------------------------------

def test_the_size_follows_measurable_thresholds():
    small = request_features("aggiungi un parametro timeout a fetch() in net.py")
    assert sizing.size_of(small).size == sizing.DIRECT
    assert sizing.size_of(request_features("x" * 10), effort="fast").size == sizing.DIRECT
    light = request_features("Implement the export of reports: the person picks a report, the app makes a PDF with "
                             "the title, the date and the table, and a CSV with the same rows for spreadsheets, "
                             "both downloadable from the report page and named after the report.")
    assert sizing.size_of(light).size == sizing.LIGHT
    full = request_features("Refactor the storage layer: 1. move sqlite code to db.py 2. add a cache 3. update the "
                            "api 4. update the tests and docs")
    assert sizing.size_of(full).size == sizing.FULL
    assert sizing.size_of(small, current=sizing.LIGHT).size == sizing.LIGHT        # an active one never shrinks
    assert sizing.size_of(full, current=sizing.LIGHT).size == sizing.FULL          # but it grows


# -- drafting ---------------------------------------------------------------------------------------------------------

def test_a_light_draft_is_one_constrained_call_and_code_mends_the_ids():
    ask, calls = _asker(json.dumps(NEEDS))
    blueprint, stats, findings = asyncio.run(drafting.draft(ask, "x", "export reports", sizing.LIGHT, "facts"))
    assert stats.calls == 1 and stats.repairs == 0 and calls[0]["schema"] is drafting.NEEDS_PART
    assert [need.id for need in blueprint.needs] == ["N-01", "N-02"] and blueprint.assumptions == ["A4 paper"]
    assert not [item for item in findings if item.severity in ("stop", "high")]
    assert calls[0]["system"] == drafting.NEEDS_SYSTEM                              # fixed: the cache keeps it


def test_a_full_draft_adds_the_steps_and_drops_unknown_references():
    ask, calls = _asker(json.dumps(NEEDS), json.dumps(STEPS))
    blueprint, stats, _ = asyncio.run(drafting.draft(ask, "x", "export reports", sizing.FULL))
    assert stats.calls == 2 and calls[1]["schema"] is drafting.STEPS_PART
    assert [(s.id, s.serves, s.after, s.files) for s in blueprint.steps] == [
        ("S-01", ["N-01"], [], ["src/export.py"]), ("S-02", ["N-02"], ["S-01"], ["src/pages.py"])]
    assert any("unknown" in line for line in stats.fixed)


def test_one_repair_at_most_and_only_for_what_a_model_can_mend():
    ask, calls = _asker("not json", "still not json")
    blueprint, stats, _ = asyncio.run(drafting.draft(ask, "x", "export", sizing.LIGHT))
    assert stats.calls == 2 and stats.repairs == 1 and stats.invalid == 2 and not blueprint.needs
    broken = {**NEEDS, "needs": [{"id": "N-01", "text": "A report is exported", "priority": 1, "scenarios": []}]}
    ask, calls = _asker(json.dumps(broken), json.dumps(NEEDS))
    blueprint, stats, _ = asyncio.run(drafting.draft(ask, "x", "export", sizing.LIGHT))
    assert stats.repairs == 1 and "need.no_scenario" in calls[1]["user"] and len(blueprint.needs) == 2


def test_questions_are_cut_to_three_with_a_suggested_answer():
    data = {**NEEDS, "questions": [{"ask": f"q{i}?", "choices": ["a", "b"], "suggested": ""} for i in range(5)]}
    ask, _ = _asker(json.dumps(data))
    blueprint, stats, _ = asyncio.run(drafting.draft(ask, "x", "export", sizing.LIGHT))
    assert len(blueprint.questions) == 3 and all(q.suggested == "a" for q in blueprint.questions)


# -- questions --------------------------------------------------------------------------------------------------------

def _questioned():
    return Blueprint("x", needs=[Need("N-01", "t", 1, [Scenario("g", "w", "t")])],
                     questions=[Question("Paper?", ["A4", "Letter"], "A4"), Question("Font?", ["serif", "sans"], "sans")])


def test_an_answer_by_number_name_or_agreement():
    blueprint = _questioned()
    assert asking.answer(blueprint, "2; serif") == ["Paper?", "Font?"]
    assert [q.answer for q in blueprint.questions] == ["Letter", "serif"]
    blueprint = _questioned()
    asking.answer(blueprint, "ok, va bene così")
    assert [q.answer for q in blueprint.questions] == ["A4", "sans"]
    single = Blueprint("x", questions=[Question("Which folder?", [], "out/")])
    asking.answer(single, "use exports/ please")
    assert single.questions[0].answer == "use exports/ please"


def test_nobody_to_ask_takes_the_suggested_answer_as_a_visible_assumption():
    blueprint = _questioned()
    assert asking.assume(blueprint) == ["assumed: Paper? -> A4", "assumed: Font? -> sans"]
    assert not asking.open_questions(blueprint) and "assumed: Paper? -> A4" in blueprint.assumptions


# -- the brief --------------------------------------------------------------------------------------------------------

def _graph():
    needs = [Need(f"N-0{i}", f"need {i}", 1, [Scenario("g", "w", "t")]) for i in (1, 2, 3)]
    steps = [Step("S-01", "base", ["N-01"], [], ["a.py"]), Step("S-02", "left", ["N-02"], ["S-01"], ["b.py"]),
             Step("S-03", "right", ["N-03"], ["S-01"], ["c.py"])]
    return Blueprint("g", needs=needs, steps=steps)


def test_only_the_affected_subgraph_is_replanned():
    blueprint = _graph()
    assert brief.affected(blueprint, ["N-02"]) == ["S-02"]
    assert brief.affected(blueprint, ["N-01"]) == ["S-01", "S-02", "S-03"]                # downstream too
    assert brief.current_wave(blueprint, ["S-02", "S-03"]) == ["S-02", "S-03"]


def test_the_note_is_the_slice_of_work_and_names_parallel_steps():
    blueprint = _graph()
    charter = Charter([Rule("sql", "no_import", "no raw SQL in views", {"where": "b.py"}),
                       Rule("names", "prose", "names say what a thing is")])
    text = brief.note(blueprint, {"N-01": "settled"}, "full", [], "tests/blueprints/test_bp_g.py", charter)
    assert "S-02" in text and "S-03" in text and "need 1" not in text                  # settled N-01 left out
    assert "delegate_parallel" in text and "no raw SQL" in text and "names say" in text
    assert "need: g/N-xx" in text
    tasks = brief.parallel_tasks(blueprint, ["S-02", "S-03"])
    assert [task["files"] for task in tasks] == [["b.py"], ["c.py"]]
    blocked = brief.note(blueprint, {}, "full", [drafting.Finding("stop", "steps.cycle", "S-01", "a ring")], "t.py")
    assert blocked.startswith("[Blueprint g]") and "Do not edit yet" in blocked and "S-02" not in blocked


# -- the turn ---------------------------------------------------------------------------------------------------------

def _loop(tmp_path, autonomous=False, verification=True):
    notes = []
    context = SimpleNamespace(project_root=str(tmp_path), conversation_id="c1", plan_mode=False)
    loop = SimpleNamespace(_ctx=context, _config=SimpleNamespace(model=SimpleNamespace(name="m")),
                           intent=SimpleNamespace(unknowns=[], clarify="", clarify_asked=False, follows_up=False),
                           intent_autonomous=autonomous, add_note=notes.append,
                           verification=SimpleNamespace(generation=1, python=sys.executable) if verification else None)
    return loop, notes


def _services(*replies, on=True):
    calls = []

    async def chat(model, messages, think=None, options=None, format=None):
        calls.append(format)
        return {"content": replies[min(len(calls) - 1, len(replies) - 1)]}
    settings = SimpleNamespace(agent=SimpleNamespace(blueprints=on, ask_clarification="auto"))
    return SimpleNamespace(settings=settings, ollama=SimpleNamespace(chat=chat)), calls


REQUEST = ("Implement the export of reports: the person picks a report, the app makes a PDF with the title, the "
           "date and the table, and a CSV with the same rows, both downloadable from the report page.")


def test_off_the_turn_is_untouched(tmp_path):
    loop, notes = _loop(tmp_path)
    services, calls = _services(json.dumps(NEEDS), on=False)
    assert asyncio.run(blueprint_turn.prepare(loop, services, REQUEST)) == "" and not calls and not notes
    assert not (tmp_path / ".carlegid").exists()


def test_a_turn_drafts_saves_writes_failing_proofs_and_briefs(tmp_path):
    loop, notes = _loop(tmp_path)
    services, calls = _services(json.dumps(NEEDS))
    assert asyncio.run(blueprint_turn.prepare(loop, services, REQUEST)) == sizing.LIGHT
    assert calls == [drafting.NEEDS_PART]
    slug = work.active(tmp_path, "c1")["slug"]
    assert slug == "export-pdf" and store.load(tmp_path, slug).needs[0].id == "N-01"
    assert (tmp_path / proofs.file_of(slug)).is_file() and "pytest.fail" in (tmp_path / proofs.file_of(slug)).read_text()
    assert notes and "[Blueprint export-pdf] 0/2 needs settled (light)" in notes[0]
    assert loop.blueprint_turn.drafted["calls"] == 1
    again, _ = _loop(tmp_path)
    services2, calls2 = _services("{}")
    asyncio.run(blueprint_turn.prepare(again, services2, "continua con la seconda parte"))
    assert calls2 == [] and again.blueprint_turn.slug == slug                          # kept, never drafted twice


def test_open_questions_go_through_the_clarification_path(tmp_path):
    asked = {**NEEDS, "questions": [{"ask": "Paper?", "choices": ["A4", "Letter"], "suggested": "A4"}]}
    loop, notes = _loop(tmp_path)
    services, _ = _services(json.dumps(asked))
    asyncio.run(blueprint_turn.prepare(loop, services, REQUEST))
    assert loop.intent.clarify == "ask" and "Paper?" in loop.intent.unknowns[0] and "stop there" in notes[0]
    reply, notes2 = _loop(tmp_path)
    reply.intent.follows_up = True
    asyncio.run(blueprint_turn.prepare(reply, services, "Letter"))
    blueprint = store.load(tmp_path, work.active(tmp_path, "c1")["slug"])
    assert blueprint.questions[0].answer == "Letter" and "0/2 needs settled" in notes2[0]


def test_an_autonomous_turn_assumes_the_suggested_answers(tmp_path):
    asked = {**NEEDS, "questions": [{"ask": "Paper?", "choices": ["A4", "Letter"], "suggested": "A4"}]}
    loop, notes = _loop(tmp_path, autonomous=True)
    services, _ = _services(json.dumps(asked))
    asyncio.run(blueprint_turn.prepare(loop, services, REQUEST))
    blueprint = store.load(tmp_path, work.active(tmp_path, "c1")["slug"])
    assert "assumed: Paper? -> A4" in blueprint.assumptions and loop.intent.clarify == ""


def test_at_the_end_the_proofs_decide_and_send_back_once(tmp_path):
    loop, notes = _loop(tmp_path)
    services, _ = _services(json.dumps(NEEDS))
    asyncio.run(blueprint_turn.prepare(loop, services, REQUEST))
    assert asyncio.run(work.at_end(loop)) is True and "Not finished" in notes[-1]       # skeletons fail
    assert asyncio.run(work.at_end(loop)) is False                                     # once per turn
    rows = work.findings(loop)
    assert any("N-01 not settled" in row["message"] for row in rows)
    path = tmp_path / proofs.file_of("export-pdf")
    path.write_text(path.read_text().replace("pytest.fail(", "print("))
    loop.blueprint_turn.proof_rounds = 0
    assert asyncio.run(work.at_end(loop)) is False
    assert work.status(loop) == {"slug": "export-pdf", "size": "light", "settled": 2, "total": 2}
    assert set(store.load(tmp_path, "export-pdf").settled) == {"N-01", "N-02"}


def test_the_review_evidence_carries_the_blueprint_rows():
    from engine.agents.review.evidence_port import collect_evidence

    state = work.TurnBlueprint("p", "x", "light", found=[{"severity": "medium", "message": "blueprint need N-01 not "
                                                                                        "settled", "evidence": "t",
                                                           "file": "f"}])
    loop = SimpleNamespace(tool_log=[], tool_outputs=[], blueprint_turn=state)
    assert any("N-01" in row["message"] for row in collect_evidence(loop).findings)
