"""
The scope check never puts requested work in doubt (audit 2026-12-25: "Update the tests of both packages" ->
"packages/route_planner/tests/test_route.py looks outside the request ... restore the others", and in 5 of 7 recorded
rounds the model took the requested tests out again). Tests asked by the request or of a changed source are no finding,
a file importing a changed package by its installed name is its neighbour, a really unrelated file is still found, and
what is found is stated by the final gate without a round of its own.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.coding.assist.scope_check import asks_for_tests, unrelated_changes
from engine.coding.verification import final_gate
from tests.unit.coding.verification.test_final_gate import make_loop

MONOREPO = {
    "packages/geo_core/geo_core/distance.py": "def haversine(a, b):\n    return 1\n",
    "packages/geo_core/tests/test_distance.py": "from geo_core.distance import haversine\n",
    "packages/route_planner/route_planner/route.py": "from geo_core.distance import haversine\n",
    "packages/route_planner/tests/test_route.py": "from route_planner.route import eta\n",
    "services/billing/billing/tax.py": "RATE = 22\n",
}


def edited(root: Path, files: dict[str, str]) -> list[tuple[Path, str]]:
    changes = []
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "// edited\n" if name.endswith((".js", ".ts", ".go", ".rs", ".java")) else text + "# edited\n")
        changes.append((path, text))
    return changes


def found(root: Path, files: dict[str, str], named: list[str], request: str = "") -> list[str]:
    return [item.path for item in unrelated_changes(root, edited(root, files), named, request=request)]


# --------------------------------------------------------------------------- #
# Does the request ask for tests?
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("request_text", [
    "Return kilometres. Update the tests of both packages.",
    "Cambia haversine e aggiorna i test di tutti e due i pacchetti",
    "Add a --json flag, with tests",
    "Add retries to client.py and add a unit test",
    "Aggiungi il campo sconto e scrivi i test",
    "Aggiungi il campo sconto, con i relativi test.",
    "Implement the parser + tests",
    "I want a regression test for this too",
])
def test_requests_that_ask_for_tests(request_text):
    assert asks_for_tests(request_text)


@pytest.mark.parametrize("request_text", [
    "Fix the rounding in money.py; go test ./... must pass",
    "Correggi parser.py, i test devono passare",
    "Fix parser.py without changing the tests",
    "Correggi il codice, non toccare i test",
    "Do not add tests, just fix parser.py",
    "Correggi senza aggiungere test",
    "Rename latest to newest in feed.py",
    "",
])
def test_requests_that_do_not_ask_for_tests(request_text):
    assert not asks_for_tests(request_text)


# --------------------------------------------------------------------------- #
# Related files
# --------------------------------------------------------------------------- #

def test_the_caller_by_installed_name_and_its_tests_are_related(tmp_path):
    named = ["geo_core/distance.py"]
    assert found(tmp_path, MONOREPO, named) == ["services/billing/billing/tax.py"]
    # a source layout too, and the package imported by its own name (its __init__ re-exports the module)
    files = {"libs/geo-core/src/geo_core/distance.py": "X = 1\n", "apps/web/server.py": "from geo_core import X\n"}
    assert found(tmp_path / "src-layout", files, ["libs/geo-core/src/geo_core/distance.py"]) == []


def test_requested_tests_are_never_a_finding(tmp_path):
    files = {"shop/cart.py": "A = 1\n", "tests/e2e/test_checkout_flow.py": "def test_all(): pass\n"}
    assert found(tmp_path, files, ["shop/cart.py"], "Fix cart.py") == ["tests/e2e/test_checkout_flow.py"]
    assert found(tmp_path, files, ["shop/cart.py"], "Fix cart.py and add tests") == []
    # a test beside the package it tests needs no request for it
    own = {"pkgs/cart/cart/core.py": "A = 1\n", "pkgs/cart/tests/test_totals.py": "def test_a(): pass\n"}
    assert found(tmp_path / "own", own, ["cart/core.py"], "Fix core.py") == []


def test_other_languages_by_their_manifest_name(tmp_path):
    (tmp_path / "js/packages/money").mkdir(parents=True)
    (tmp_path / "js/packages/money/package.json").write_text('{"name": "@shop/money"}')
    js = {"js/packages/money/src/format.js": "export const f = 1;\n",
          "js/apps/store/receipt.js": "import { f } from '@shop/money';\n",
          "js/apps/blog/post.js": "import { g } from '@shop/moneybag';\n"}
    assert found(tmp_path, js, ["js/packages/money/src/format.js"]) == ["js/apps/blog/post.js"]
    go = {"money/parse.go": "package money\n", "cmd/till/main.go": "package main\n\nimport \"example.com/shop/money\"\n",
          "cmd/cat/main.go": "package main\n\nimport \"encoding/json\"\n"}
    assert found(tmp_path / "go", go, ["money/parse.go"]) == ["cmd/cat/main.go"]


def test_a_standard_library_name_is_not_the_projects_file(tmp_path):
    files = {"tools/json.py": "A = 1\n", "web/app/views.py": "import json\n"}
    assert found(tmp_path, files, ["tools/json.py"]) == ["web/app/views.py"]


# --------------------------------------------------------------------------- #
# The final gate states it, never asks to restore, never spends a round on it
# --------------------------------------------------------------------------- #

def test_an_unrelated_file_is_stated_without_a_round(tmp_path):
    changes = edited(tmp_path, {"crm/client.py": "A = 1\n", "other/unrelated.py": "B = 1\n"})
    loop = make_loop(tmp_path, "Change A in crm/client.py", changes=changes)
    assert not asyncio.run(final_gate.end_gate(loop))
    assert loop.notes == [] and loop.final_gate_open == []
    report = final_gate.report_lines(loop)
    assert len(report) == 1 and report[0].startswith("For information: ") and "other/unrelated.py" in report[0]


def test_beside_a_blocking_finding_it_is_only_information(tmp_path):
    failing = "Exit code: 1\n--- output ---\nTraceback (most recent call last):\nKeyError: 'a'\n"
    changes = edited(tmp_path, {"crm/client.py": "A = 1\n", "other/unrelated.py": "B = 1\n"})
    loop = make_loop(tmp_path, "Change A in crm/client.py", changes=changes, outputs=["ok", failing],
                     log=[("edit_file", True), ("run_python", False)], edits={0})
    assert asyncio.run(final_gate.end_gate(loop))
    note = loop.notes[0]
    assert "KeyError" in note and "nothing to undo" in note and "other/unrelated.py" in note
    assert "restore" not in note.lower()


def test_a_protected_path_still_blocks(tmp_path):
    changes = edited(tmp_path, {"crm/client.py": "A = 1\n", "tests/test_client.py": "def test_a(): pass\n"})
    loop = make_loop(tmp_path, "Change A in crm/client.py, do not touch the tests", changes=changes,
                     protected=("<tests>",))
    assert asyncio.run(final_gate.end_gate(loop))
    assert "the request says not to change these files" in loop.notes[0]


def test_an_identifier_folder_named_by_the_request_is_in_scope(tmp_path):
    changes = edited(tmp_path, {"geo_core/distance.py": "A = 1\n", "route_planner/eta.py": "B = 1\n",
                                "core/unrelated.py": "C = 1\n"})
    loop = make_loop(tmp_path, "distance must return km; route_planner keeps its ETAs, the core idea stays",
                     changes=changes)
    assert not asyncio.run(final_gate.end_gate(loop))
    assert "core/unrelated.py" in final_gate.report_lines(loop)[0]
    assert "route_planner" not in final_gate.report_lines(loop)[0]
