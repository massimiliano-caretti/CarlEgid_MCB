"""
UNS-5: the checks and the dedupe on their own. Python and JavaScript checks run in CarlEgid's code sandbox (the
agents' plan and runner), many rows per process, a timeout per row, never in the engine; SQL runs in an in-memory
SQLite that cannot attach a file; the streaming dedupe drops what the importer's near-duplicate index calls a pair;
the importer keeps a record field when asked, and its import keys stay those of before when not.
"""

from __future__ import annotations

import asyncio
from dataclasses import fields

import pytest

from engine.domains.science.mlresearch.data_builder import checks
from engine.domains.science.mlresearch.data_builder.dedupe import StreamingDedupe
from engine.domains.science.mlresearch.data_builder.sandbox_checks import (CheckBatcher, SandboxRunner, node_program,
                                                                           unavailable)
from engine.domains.science.mlresearch.dataset_import import ImportOptions, import_dataset

PYTHON_CHECK = """
import time

def check(value, row):
    if value == "slow":
        time.sleep(5)
    if value == "boom":
        raise ValueError("bad row")
    return value.startswith("ok"), f"{row['n']} checked"
"""
JS_CHECK = "function check(value, row) { if (value === 'loop') { while (true) {} } return [value.startsWith('ok'), String(row.n)]; }"


def tool_context(services):
    from engine.tools.framework.base import ToolContext

    async def ignore(event):
        return None

    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       restricted=False, computer_access=True)


async def _context_of(services):
    context = tool_context(services)

    async def factory():
        return context

    return factory


def _batch(services, tmp_path, language: str, code: str, values: list[str]) -> tuple[list[dict], int]:
    async def go():
        runner = SandboxRunner(await _context_of(services), tmp_path / "scratch")
        batcher = CheckBatcher(runner)
        results = await asyncio.gather(*(batcher.check(language, code, 1.0, value, {"n": index})
                                         for index, value in enumerate(values)))
        return results, runner.processes

    return asyncio.run(go())


def test_python_checks_run_sandboxed_in_one_process_per_batch(services, tmp_path):
    results, processes = _batch(services, tmp_path, "python", PYTHON_CHECK, ["ok 1", "no", "boom", "slow", "ok 2"])
    assert processes == 1
    assert [r["ok"] for r in results] == [True, False, False, False, True]
    assert results[0]["reason"] == "0 checked" and "ValueError: bad row" in results[2]["reason"]
    assert "TimeoutError" in results[3]["reason"]
    assert not list((tmp_path / "scratch").glob("check-*.json"))        # the request file is the run's own


def test_a_python_check_that_does_not_load_fails_every_row(services, tmp_path):
    results, _ = _batch(services, tmp_path, "python", "def check(value, row):\n    return undefined_name", ["a", "b"])
    assert [r["ok"] for r in results] == [False, False] and "NameError" in results[0]["reason"]


@pytest.mark.skipif(node_program() is None, reason="node not available")
def test_js_checks_run_sandboxed_with_a_timeout(services, tmp_path):
    results, processes = _batch(services, tmp_path, "javascript", JS_CHECK, ["ok", "no", "loop"])
    assert processes == 1 and [r["ok"] for r in results] == [True, False, False]
    assert results[1]["reason"] == "1" and "timed out" in results[2]["reason"].lower()


def test_without_node_a_js_check_is_refused_with_the_reason(monkeypatch):
    monkeypatch.setattr("engine.domains.science.mlresearch.data_builder.sandbox_checks.shutil.which", lambda name: None)
    assert "needs Node.js" in unavailable("javascript") and unavailable("python") == ""


def test_sql_runs_in_memory_and_cannot_reach_a_file(tmp_path):
    target = tmp_path / "escape.sqlite"
    setup = "CREATE TABLE t(a); INSERT INTO t VALUES (1), (2);"
    assert asyncio.run(checks.sql_check("SELECT a FROM t", setup, True)) == {"ok": True, "reason": "2 row(s)"}
    assert not asyncio.run(checks.sql_check(f"ATTACH '{target}' AS x", "", False))["ok"]
    assert not asyncio.run(checks.sql_check(f"VACUUM INTO '{target}'", "", False))["ok"]
    assert not target.exists()
    looping = "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c"
    assert "longer than" in asyncio.run(checks.sql_check(looping, "", False))["reason"]
    assert checks.sql_setup_problem("CREATE TABLE broken(") != ""


def test_schema_check_reads_text_as_json():
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
    assert checks.schema_check('{"n": 3}', schema)["ok"]
    assert "required" in checks.schema_check({"m": 1}, schema)["reason"]
    assert checks.schema_check("{oops", schema)["reason"].startswith("not JSON")


def test_the_streaming_dedupe_drops_the_importers_near_pairs():
    from engine.domains.science.mlresearch.dataset_import import dedupe as exact
    from engine.domains.science.mlresearch.dataset_import.near_index import NearIndex

    base = "the quick brown fox jumps over the lazy dog near the river bank at dawn"
    texts = [base, base + " today", "A completely different sentence about sailing boats.", base.upper(),
             "Another unrelated line on gardening and soil.", base.replace("quick", "quiet")]
    deduper = StreamingDedupe("near", 0.8)
    kept = [index for index, text in enumerate(texts) if not deduper.offer(text)]
    index = NearIndex(0.8)
    for text in texts:
        index.add(exact.normalised(text))
    pairs = index.pairs()
    index.close()
    assert kept == [0, 2, 4]
    assert {y for _, y, _ in pairs} >= {1, 5}                 # what the importer would call near duplicates
    exact_only = StreamingDedupe("exact", 0.8)
    assert [bool(exact_only.offer(t)) for t in texts] == [False, False, False, True, False, False]


def test_the_importer_keeps_a_field_only_when_asked_and_its_keys_of_before(tmp_path):
    source = tmp_path / "src" / "rows.jsonl"
    source.parent.mkdir()
    source.write_text('{"prompt": "p", "response": "r", "meta": {"row": 1}}\n'
                      '{"prompt": "q", "response": "s", "meta": {"row": 2}}\n', encoding="utf-8")
    plain = ImportOptions()                        # unused, the fields are not in the options hashed into the key
    assert set(plain.to_dict()) == {f.name for f in fields(ImportOptions)} - {"keep_fields", "tags"}
    assert ImportOptions.from_dict(plain.to_dict()) == plain
    kept = import_dataset(source, ImportOptions(keep_fields=("meta",), validation_ratio=0), out=tmp_path / "with")
    dropped = import_dataset(source, ImportOptions(validation_ratio=0), out=tmp_path / "without")
    with_meta = (kept.folder / "train.jsonl").read_text(encoding="utf-8")
    assert '"meta": {"row": 1}' in with_meta and '"meta"' not in (dropped.folder / "train.jsonl").read_text()
    with pytest.raises(ValueError):
        ImportOptions(keep_fields=("messages",)).check()
