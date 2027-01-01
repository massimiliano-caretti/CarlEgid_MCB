"""
agent.kept_behaviour_check (OFF until a GPU run): record-shaped colliding inputs for the differential probe
(probes/records.py) and behaviour changes that block when the request keeps the results (probes/kept_behaviour.py).
The end-to-end case is the night trial's v2/15 shape: a dedup rewrite that emits a pair twice when both keys match.
"""

from __future__ import annotations

import ast
import asyncio
import textwrap
from types import SimpleNamespace

import pytest

from engine.coding.assist.probes import records
from engine.coding.assist.probes.inputs import signature_from_ast
from engine.coding.assist.probes.kept_behaviour import KEPT_NOTE, active, keeps_behaviour, probe_kwargs, split
from engine.coding.assist.probes.report import BEHAVIOUR_CHANGE, EDGE_CRASH, ProbeFinding, ProbeReport
from engine.coding.assist.probes.runner import ProbeOptions, local_executor, probe_changes

FAST = dict(budget_s=40, call_timeout_s=0.5, sizes=(128, 256, 512, 1024, 2048), repeats=3, complexity_cap_s=0.5)

NEW = textwrap.dedent('''\
    def find_duplicates(customers: list[dict]) -> list[tuple[int, int]]:
        """Pairs (i, j), i < j, of customers with the same e-mail or the same phone (empty never matches)."""
        pairs = []
        by_email: dict = {}
        by_phone: dict = {}
        for j, customer in enumerate(customers):
            email, phone = customer.get("email"), customer.get("phone")
            if email:
                pairs += [(i, j) for i in by_email.get(email, [])]
                by_email.setdefault(email, []).append(j)
            if phone:
                pairs += [(i, j) for i in by_phone.get(phone, [])]
                by_phone.setdefault(phone, []).append(j)
        return sorted(pairs)
    ''')
OLD = textwrap.dedent('''\
    def find_duplicates(customers: list[dict]) -> list[tuple[int, int]]:
        """Pairs (i, j), i < j, of customers with the same e-mail or the same phone (empty never matches)."""
        pairs = []
        for i in range(len(customers)):
            for j in range(i + 1, len(customers)):
                a, b = customers[i], customers[j]
                if (a.get("email") and a.get("email") == b.get("email")) or \\
                        (a.get("phone") and a.get("phone") == b.get("phone")):
                    pairs.append((i, j))
        return pairs
    ''')
KEEP = ("find_duplicates is too slow. Make it fast without changing its signature, its results or the order of "
        "the results.")


def test_record_keys_reads_constant_mapping_keys_in_order():
    source = 'def f(r):\n    return r.get("email"), r["phone"], r.pop("id"), r[0], r.get(name), r["bad key"]\n'
    assert records.record_keys(source, 'x = y["email"]\nz = w.get("city")\n') == ["email", "phone", "id", "city"]
    assert records.record_keys("def broken(:\n", None, "") == []
    many = "".join(f'v = r["k{n}"]\n' for n in range(9))
    assert len(records.record_keys(many)) == records.MAX_KEYS


def _rows(value):
    return [{k["v"]: v["v"] for k, v in row["items"]} for row in value.spec["items"]]


def test_population_collides_one_field_at_a_time_and_all_at_once():
    value = records.population(["email", "phone"])
    assert value.label == "[7 records: email, phone; colliding fields]"
    rows = _rows(value)
    assert rows[0] == rows[4] and rows[0] != rows[1]                          # every field collides / none
    assert rows[2]["email"] == rows[0]["email"] and rows[2]["phone"] == rows[1]["phone"]
    assert rows[3]["phone"] == rows[0]["phone"] and rows[3]["email"] == rows[1]["email"]
    assert rows[5]["email"] is None and rows[6]["email"] == "  USER0@EXAMPLE.ORG "
    assert len(_rows(records.population([f"k{n}" for n in range(4)]))) == records.MAX_RECORDS
    assert records.population([]) is None


def test_values_follow_the_field_name():
    assert records._value("email", 0) == "user0@example.org"
    assert records._value("phone", 1).startswith("+39")
    assert records._value("customer_id", 2) == 3 and records._value("amount", 0) == 1
    assert records._value("created_at", 0) == "2024-03-01"
    assert records._value("name", 4) == "name4"


def signature_of(source, name):
    node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
    return signature_from_ast(node)


def test_record_cases_only_for_list_of_dict_parameters_and_never_typed():
    signature = signature_of(OLD, "find_duplicates")
    cases = records.record_cases(signature, "find_duplicates", ["email", "phone"])
    assert len(cases) == 1 and cases[0].source == records.SOURCE_RECORDS and "colliding fields" in cases[0].label
    plain = signature_of("def total(values: list[int]) -> int:\n    return sum(values)\n", "total")
    assert records.record_cases(plain, "total", ["email"]) == []
    assert records.record_cases(signature, "find_duplicates", []) == []


@pytest.mark.parametrize("text, expected", [
    (KEEP, True),
    ("Rendi veloce dedup mantenendo esattamente gli stessi risultati e lo stesso ordine.", True),
    ("Fix the bug in reserve(): the stock goes negative. Do it without changing the public API.", False),
    ("Add a CSV export to the report command.", False),
])
def test_keeps_behaviour(text, expected):
    assert keeps_behaviour(text) is expected


def _loop(mode="on", request=KEEP):
    events = []
    agent = SimpleNamespace(kept_behaviour_check=mode)
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=agent)),
                           _config=SimpleNamespace(model="qwen3.5:9b"), _request_text=request,
                           _trace=SimpleNamespace(event=lambda *a, **k: events.append(a)), events=events)


def _report(*kinds):
    findings = [ProbeFinding(kind, "info" if kind == BEHAVIOUR_CHANGE else "warning", "m.py:f", f"{kind} text",
                             typed=kind == EDGE_CRASH) for kind in kinds]
    return ProbeReport(probed=["m.py:f"], findings=findings)


def test_active_needs_the_setting_and_a_kept_behaviour_request():
    assert active(_loop()) and not active(_loop("off")) and not active(_loop(request="Add a CSV export."))
    assert not active(SimpleNamespace())                     # never raises
    options = ProbeOptions(budget_s=12)
    assert probe_kwargs(_loop(), {"options": options})["options"].record_inputs
    assert probe_kwargs(_loop(), {"options": options})["options"].budget_s == 12
    assert probe_kwargs(_loop("off"), {"options": options}) == {"options": options}


def test_split_blocks_behaviour_changes_only_when_active():
    assert split(_loop(), _report()) == ([], [])
    loop = _loop()
    blocking, info = split(loop, _report(BEHAVIOUR_CHANGE))
    assert blocking and blocking[0].startswith(KEPT_NOTE) and info == [] and loop.events
    blocking, info = split(_loop("off"), _report(BEHAVIOUR_CHANGE))
    assert blocking == [] and info                            # as before: information
    crash = _report(EDGE_CRASH)
    assert split(_loop(), crash) == ([crash.note()], [])      # typed crashes block, as before
    assert split(_loop("off"), crash) == ([crash.note()], [])


def _probe(tmp_path, record_inputs):
    root = tmp_path / ("on" if record_inputs else "off")
    root.mkdir()
    (root / "dedup.py").write_text(NEW, encoding="utf-8")
    options = ProbeOptions(**FAST, record_inputs=record_inputs)
    return asyncio.run(probe_changes(None, root, [(root / "dedup.py", OLD)], modes=("differential",),
                                     options=options, executor=local_executor, work_dir=root / "job"))


def test_v2_15_shape_is_found_only_with_record_inputs(tmp_path):
    before = _probe(tmp_path, False)
    assert before.probed == ["dedup.py:find_duplicates"]
    assert not [f for f in before.findings if f.kind == BEHAVIOUR_CHANGE]     # the night trial's "0 findings"
    after = _probe(tmp_path, True)
    change, = [f for f in after.findings if f.kind == BEHAVIOUR_CHANGE]
    assert "colliding fields" in change.text and change.severity == "info"
