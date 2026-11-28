"""
UNS-5: recipes run with a fake model (no server, no GPU). Rows are deterministic (the same values in a preview, a full
run and with more rows in flight); the block cache makes a re-run free and an edited block recomputes only itself and
the blocks after it; a full run streams its journal, stops, resumes from its last row, keeps to its budget and ends in
a NEW folder in exactly the importer's layout, each example with its provenance and judge scores.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.data_builder import jobs, run_files, validate, wiring
from engine.domains.science.mlresearch.data_builder.cache import BlockCache
from engine.domains.science.mlresearch.data_builder.executor import Ports, Runtime
from engine.domains.science.mlresearch.data_builder.pipeline import Budget, Pipeline, Progress
from tests.support.data_builder_fakes import FakeModels, InProcessChecks, recipe

BLOCKS = [
    {"id": "topic", "kind": "category", "values": {"rain": 2, "sun": 1}},
    {"id": "size", "kind": "number", "min": 3, "max": 9},
    {"id": "q", "kind": "llm_text", "prompt": "Ask about {{ topic }} in {{ size }} words"},
    {"id": "unique", "kind": "dedupe", "of": "q"},
    {"id": "a", "kind": "llm_json", "prompt": "Answer: {{ q }}",
     "schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"id": "grade", "kind": "llm_judge", "prompt": "{{ q }} / {{ a.text }}", "rubric": "5 = right"},
    {"id": "good", "kind": "filter", "when": "grade.score >= 4"},
]
OUTPUT = {"format": "messages", "user": "{{ q }}", "assistant": "{{ a.text }}"}


def checked_of(data: dict) -> validate.Checked:
    checked = validate.check(data)
    assert checked.ok, [p.to_dict() for p in checked.problems]
    return checked


async def make(checked, models, cache, rows=None, start=0):
    runtime = Runtime(checked, Ports(models=models, checks=InProcessChecks(), cache=cache), {}, run_id="t")
    made, progress = [], Progress(runtime.total_rows())
    status = await Pipeline(runtime, made.append, progress).run(start, rows or runtime.total_rows())
    return status, made, progress


def test_rows_are_deterministic_cached_and_an_edit_recomputes_only_downstream(tmp_path):
    cache = BlockCache(tmp_path)
    checked = checked_of(recipe(BLOCKS, OUTPUT, rows=8))
    first = FakeModels()
    status, made, progress = asyncio.run(make(checked, first, cache))
    assert status == ("finished", "") and len(first.calls) == 24 and progress.kept == 8
    meta = made[0].record["meta"]
    assert meta["blocks"] == ["topic", "size", "q", "unique", "a", "grade", "good"]
    assert meta["scores"]["grade"]["score"] == 5 and meta["models"] == {"q": "fake-model", "a": "fake-model",
                                                                       "grade": "fake-model"}
    again = FakeModels()                                   # the same recipe: every model result from the cache
    _, remade, progress = asyncio.run(make(checked, again, cache))
    assert again.calls == [] and progress.hits == 24
    assert [r.record for r in remade] == [r.record for r in made]
    edited = [dict(b) for b in BLOCKS]
    edited[4] = {**edited[4], "prompt": "Answer briefly: {{ q }}"}     # a is made again; its value is the same
    third = FakeModels()                                               # (this fake), so grade's key is too
    asyncio.run(make(checked_of(recipe(edited, OUTPUT, rows=8)), third, cache))
    assert [call["messages"][-1]["content"][:15] for call in third.calls] == ["Answer briefly:"] * 8
    edited[2] = {**edited[2], "prompt": "Ask kindly about {{ topic }}"}  # q changes: q, a and grade are made again
    fourth = FakeModels()
    asyncio.run(make(checked_of(recipe(edited, OUTPUT, rows=8)), fourth, cache))
    assert len(fourth.calls) == 24


def test_more_rows_in_flight_give_the_same_rows_and_respect_the_slots(tmp_path):
    checked = checked_of(recipe(BLOCKS, OUTPUT, rows=24))
    one = FakeModels(slots=1, delay_s=0.001)
    three = FakeModels(slots=3, delay_s=0.001)
    _, alone, _ = asyncio.run(make(checked, one, BlockCache(tmp_path / "a")))
    _, together, _ = asyncio.run(make(checked, three, BlockCache(tmp_path / "b")))
    assert one.most_in_flight == 1 and 1 < three.most_in_flight <= 3
    assert [(r.index, r.kept, r.reason, r.record) for r in alone] == [(r.index, r.kept, r.reason, r.record)
                                                                      for r in together]


def test_drops_say_which_block_and_why(tmp_path):
    def answer(messages, schema, options):
        if schema and "score" in (schema.get("properties") or {}):
            return json.dumps({"score": 2 if options["seed"] % 2 else 5, "reason": "r"})
        if schema:
            return "not json at all"
        return "same question"

    checked = checked_of(recipe(BLOCKS, OUTPUT, rows=4))
    _, made, progress = asyncio.run(make(checked, FakeModels(answer), BlockCache(tmp_path)))
    reasons = [r.reason for r in made]
    assert reasons[0].startswith("a: the answer did not follow the schema after 2 call(s)")
    assert all(reason.startswith("unique: exact duplicate") for reason in reasons[1:])
    assert progress.dropped == {"a": 1, "unique": 3}


def test_checks_sql_schema_and_python(tmp_path):
    blocks = [{"id": "q", "kind": "pick", "values": ["SELECT 1", "SELECT * FROM missing", "ATTACH 'x' AS y"]},
              {"id": "runs", "kind": "check_sql", "of": "q", "drop_failed": False},
              {"id": "py", "kind": "check_python", "of": "q", "code": "def check(value, row):\n    return 'SELECT' in value"},
              {"id": "a", "kind": "template", "text": "{{ runs.ok }} {{ runs.reason }}"}]
    checked = checked_of(recipe(blocks, rows=12))
    _, made, _ = asyncio.run(make(checked, FakeModels(), BlockCache(tmp_path)))
    by_query = {r.values["q"]: r for r in made}
    assert by_query["SELECT 1"].kept and by_query["SELECT 1"].values["runs"]["ok"]
    assert "no such table" in by_query["SELECT * FROM missing"].values["runs"]["reason"]
    assert by_query["ATTACH 'x' AS y"].reason == "py: the check failed"


def test_a_failing_server_stops_the_run_and_keeps_the_rows_before_it(tmp_path):
    calls = {"n": 0}

    def answer(messages, schema, options):
        calls["n"] += 1
        if calls["n"] > 7:
            raise ConnectionError("server gone")
        return json.dumps({"text": "t", "score": 5, "reason": "r"}) if schema else f"q {options['seed']}"

    checked = checked_of(recipe(BLOCKS, OUTPUT, rows=6))
    status, made, _ = asyncio.run(make(checked, FakeModels(answer), BlockCache(tmp_path)))
    assert status[0] == "failed" and "the model server failed" in status[1] and "server gone" in status[1]
    assert [r.index for r in made] == [0, 1]                 # rows 0-1 done (3 calls each), row 2 stopped


def test_the_budget_stops_new_rows(tmp_path):
    checked = checked_of(recipe(BLOCKS, OUTPUT, rows=20))
    runtime = Runtime(checked, Ports(models=FakeModels(), cache=BlockCache(tmp_path)), {}, run_id="t")
    made, progress = [], Progress(20)
    status = asyncio.run(Pipeline(runtime, made.append, progress, Budget(tokens=100)).run(0, 20))
    assert status[0] == "budget" and 2 <= len(made) < 20 and progress.tokens >= 100


# --------------------------------------------------------------------------- #
# A full run as a background job
# --------------------------------------------------------------------------- #

@pytest.fixture
def builder(isolated_settings, monkeypatch):
    models = FakeModels()
    monkeypatch.setattr("engine.domains.science.mlresearch.data_builder.model_port.LocalModels", lambda services: models)
    monkeypatch.setattr("engine.domains.science.mlresearch.data_builder.sandbox_checks.CheckBatcher",
                        lambda runner: InProcessChecks())
    services = SimpleNamespace(settings=isolated_settings, scheduler=None, tools=None, path_rules=None)
    yield SimpleNamespace(services=services, models=models)
    jobs._live.clear()


def test_a_run_stops_resumes_and_ends_in_a_new_importer_folder(builder, tmp_path):
    seed = tmp_path / "cases.jsonl"
    seed.write_text("".join(json.dumps({"right": f"Sentence number {i} is fine.", "kind": "tense"}) + "\n"
                            for i in range(10)), encoding="utf-8")
    blocks = [{"id": "cases", "kind": "seed", "path": str(seed)},
              {"id": "q", "kind": "llm_text", "prompt": "Break: {{ cases.right }}"},
              {"id": "grade", "kind": "llm_judge", "prompt": "{{ q }}", "rubric": "r"}]
    data = recipe(blocks, {"format": "messages", "user": "{{ q }}", "assistant": "{{ cases.right }}"}, rows=0,
                  name="casebook")
    services = builder.services
    checked = wiring.check(services, None, data, None)
    assert checked.ok
    preview = asyncio.run(jobs.preview(services, None, data, None, rows=3))
    assert preview["status"] == "finished" and len(preview["rows"]) == 3 and preview["estimate"]["rows"] == 10
    previewed = len(builder.models.calls)
    state = jobs.create_run(services, None, checked)
    folder = run_files.runs_root(services.settings) / state["id"]

    async def stopped_after_four():
        execution = jobs._live.setdefault(state["id"], jobs.Execution(state["id"]))
        original = builder.models.chat

        async def chat(*args, **kwargs):
            if len(builder.models.calls) >= previewed + 2:
                execution.stop.set()
            return await original(*args, **kwargs)

        builder.models.chat = chat
        try:
            return await jobs.execute(services, state["id"], None)
        finally:
            builder.models.chat = original

    assert asyncio.run(stopped_after_four()) == run_files.STOPPED
    written = list(run_files.journal_rows(folder))
    assert 3 <= len(written) < 10 and [row["i"] for row in written] == list(range(len(written)))
    with (folder / run_files.JOURNAL).open("a", encoding="utf-8") as handle:
        handle.write('{"i": 99, "kept": tr')                  # a crash in the middle of a line
    assert jobs.status(services.settings, state["id"])["status"] == run_files.STOPPED
    assert asyncio.run(jobs.execute(services, state["id"], None)) == run_files.FINISHED
    rows = list(run_files.journal_rows(folder))
    assert [row["i"] for row in rows] == list(range(10))
    done = jobs.status(services.settings, state["id"])
    dataset = done["dataset"]
    names = sorted(p.name for p in (folder.parent.parent.parent / "datasets").glob("*/*"))
    assert {"train.jsonl", "validation.jsonl", "sample.md", "DATASET_CARD.md", "manifest.json",
            "import_report.json", "recipe.yaml"} <= set(names)
    examples = [json.loads(line) for name in ("train.jsonl", "validation.jsonl")
                for line in open(f"{dataset['folder']}/{name}", encoding="utf-8")]
    assert len(examples) == 10 and all(e["meta"]["recipe"] == "casebook" and "grade" in e["meta"]["scores"]
                                       for e in examples)
    assert done["progress"]["done"] == 10
    model_calls = len(builder.models.calls)
    assert model_calls <= previewed + 20                      # the preview's 3 rows were not made again
