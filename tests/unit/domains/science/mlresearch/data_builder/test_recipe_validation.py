"""
UNS-5: a recipe is validated before anything runs. Every problem comes back at once with its block, field, code and a
reason: unknown kinds and fields (with the closest name), missing inputs, cycles (the path), type mismatches (a field
read from text, a field the JSON schema or the seed's columns lack, a dedupe over a number), the output mapping; the
run order keeps the author's order where the dependencies allow it. The shipped examples validate, the correction
casebook included, and hold no person's name.
"""

from __future__ import annotations

import json
import re

from engine.domains.science.mlresearch.data_builder import graph, recipe as recipes, store, templates, validate
from tests.support.data_builder_fakes import recipe


def codes(checked) -> set[tuple[str, str]]:
    return {(p.block, p.code) for p in checked.problems}


def test_the_shipped_examples_validate_and_the_casebook_is_expressible(isolated_settings):
    for row in store.listing(isolated_settings):
        assert row["example"] and "problem" not in row
        data, base = store.read(None, row["name"], example=True)
        checked = validate.check(data, base)
        assert checked.ok, [p.to_dict() for p in checked.problems]
    data, base = store.read(None, "correction_casebook", example=True)
    checked = validate.check(data, base)
    kinds = {b["kind"] for b in checked.recipe["blocks"]}
    assert {"seed", "category", "pick", "llm_text", "llm_json", "llm_judge", "filter", "dedupe", "check_python"} <= kinds
    assert checked.order.index("unique") < checked.order.index("faithful")     # no judge call on a duplicate
    assert checked.columns["cases"] == ["wrong", "right", "kind"]


def test_the_examples_name_no_person():
    """Persons' names never go in the repository: the example sentences are neutral (no capitalised name inside)."""
    folder = store.EXAMPLES
    for path in folder.iterdir():
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if path.suffix == ".jsonl":
                for sentence in json.loads(line).values():
                    inner = re.findall(r"(?<=\s)[A-Z][a-z]+", sentence)
                    assert not inner, (path.name, sentence)


def test_every_problem_at_once_with_its_reason():
    checked = validate.check(recipe([
        {"id": "a", "kind": "llm_text", "prompt": "{{ q.foo }} {{ zed }}"},
        {"id": "q", "kind": "category", "values": ["x", "y"]},
        {"id": "d", "kind": "llm_txt"},
        {"id": "e", "kind": "dedupe", "of": "n", "thresold": 0.5},
        {"id": "n", "kind": "number", "min": 3, "max": 1},
        {"id": "a", "kind": "template", "text": "x"},
        {"id": "1x", "kind": "template", "text": "x"},
    ], {"format": "messages", "user": "{{ q }}"}))
    found = codes(checked)
    assert ("a", "type_mismatch") in found and ("a", "missing_input") in found
    assert ("d", "unknown_kind") in found and ("e", "unknown_field") in found and ("n", "bad_value") in found
    assert ("e", "type_mismatch") in found and ("a", "duplicate_id") in found and ("1x", "bad_id") in found
    assert ("output", "output") in found
    messages = " | ".join(p.message for p in checked.problems)
    assert "did you mean 'threshold'" in messages and "q is text: it has no fields" in messages
    assert "'zed', which no block makes" in messages and "needs 'assistant'" in messages


def test_a_cycle_is_named_with_its_path_and_a_self_read_too():
    checked = validate.check(recipe([
        {"id": "q", "kind": "template", "text": "{{ a }}"},
        {"id": "a", "kind": "template", "text": "{{ q }}"},
        {"id": "s", "kind": "template", "text": "{{ s }}"},
    ]))
    messages = [p.message for p in checked.problems if p.code == "cycle"]
    assert any("q -> a -> q" in m or "a -> q -> a" in m for m in messages)
    assert any("own value 's'" in m for m in messages)
    assert checked.order == []


def test_fields_of_json_judge_and_seed_values_are_checked(tmp_path):
    seed = tmp_path / "rows.jsonl"
    seed.write_text('{"wrong": "x", "right": "y"}\n', encoding="utf-8")
    checked = validate.check(recipe([
        {"id": "s", "kind": "seed", "path": str(seed)},
        {"id": "j", "kind": "llm_json", "prompt": "{{ s.rihgt }}",
         "schema": {"type": "object", "properties": {"fixed": {"type": "string"}}}},
        {"id": "v", "kind": "llm_judge", "prompt": "{{ j.fixd }}", "rubric": "r"},
        {"id": "q", "kind": "filter", "when": "v.scor > 3"},
        {"id": "a", "kind": "template", "text": "{{ v.score }} {{ j.fixed }} {{ s.right }} {{ row }}"},
    ], {"format": "messages", "user": "{{ s.wrong }}", "assistant": "{{ a }}"}, rows=0))
    messages = " | ".join(p.message for p in checked.problems)
    assert "s has the fields wrong, right (did you mean 'right'?)" in messages
    assert "j has the fields fixed (did you mean 'fixed'?)" in messages
    assert "v has the fields score, reason" in messages
    assert not any(p.block == "a" for p in checked.problems)
    assert ("q", "missing_input") not in codes(checked)


def test_a_filter_cannot_be_read_and_rows_zero_needs_a_seed():
    checked = validate.check(recipe([
        {"id": "f", "kind": "filter", "when": "true"},
        {"id": "a", "kind": "template", "text": "{{ f }}"},
    ], rows=0))
    messages = " | ".join(p.message for p in checked.problems)
    assert "gives no value" in messages and "rows 0 makes one row per seed row" in messages


def test_templates_are_sandboxed_and_their_reads_found():
    names, fields = templates.references("{% for x in s.items %}{{ x }}{% endfor %}{{ j['k'] }}{% set y = 1 %}{{ y }}")
    assert names == {"s", "j"} and fields == {("s", "items"), ("j", "k")}
    try:
        templates.render("{{ ''.__class__.__mro__ }}", {})
        raised = False
    except Exception:                                         # the sandbox refuses dunder access
        raised = True
    assert raised


def test_the_run_order_keeps_the_authors_order_where_it_can():
    needs = {"late": {"base"}, "base": set(), "check": {"base"}, "cost": {"base"}}
    assert graph.order(["base", "check", "cost", "late"], needs) == ["base", "check", "cost", "late"]
    assert graph.order(["late", "base"], {"late": {"base"}, "base": set()}) == ["base", "late"]
    assert graph.cycle(["a", "b"], {"a": {"b"}, "b": {"a"}}) == ["a", "b", "a"]


def test_yaml_and_json_are_read_and_a_bad_text_says_where():
    data = recipes.parse("name: x\nblocks: []\n")
    assert data == {"name": "x", "blocks": []}
    assert recipes.parse('{"name": "y"}') == {"name": "y"}
    try:
        recipes.parse("name: [unclosed\n")
        message = ""
    except recipes.RecipeError as exc:
        message = str(exc)
    assert "line" in message
    assert recipes.fingerprint({"a": 1, "b": 2}) == recipes.fingerprint({"b": 2, "a": 1})
