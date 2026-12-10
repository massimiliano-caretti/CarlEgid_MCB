"""
PC-8.13: the same delivery state reaches the three clients. The engine serves one "delivery" for a coding turn (the
Run view, coding/verification/delivery_state.py through proof.served_view) and for a project's patch (its view); the
JSON round-trips, then:

  - the web interface draws the lines of interface/js/utils/delivery_lines.js (components/delivery_rows.js, run in
    node with the fake DOM of the interface tests),
  - VS Code draws the same lines from a byte-identical copy (lib/delivery_lines.js through lib/delivery_view.js),
  - the terminal prints the same lines from carlegid_cli/delivery.py (delivery show, project show),

so a session resumed in another client shows the same state, the same checks to run again and the same undo.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from engine.agents.projects import actions, integration, views
from engine.coding.verification import proof
from tests.interface.test_artifacts_interface import needs_node, run_node
from tests.unit.agents.projects.test_patch_checks import FakeTests, Writer, folder, run_project  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "interface" / "js" / "utils" / "delivery_lines.js"
COPY = ROOT / "integrations" / "vscode-carlegid" / "lib" / "delivery_lines.js"
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli import delivery as cli_delivery, project as cli_project  # noqa: E402


def test_the_vscode_copy_is_byte_identical():
    assert COPY.read_bytes() == CANONICAL.read_bytes(), f"{COPY} differs from {CANONICAL}: copy it again"


def _turn_view(tmp_path) -> dict:
    """A served Run view whose proof was green on a tree edited since (by hand): stale, with what to run again."""
    root = tmp_path / "turn"
    root.mkdir()
    (root / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    delivered = {"tree": proof.tree_id(root), "state": "current", "red_green": {"proven": ["test_calc.py::test_add"]},
                 "commands": [{"command": "pytest -q", "kind": "test", "exit_code": 0, "passed": 3, "failed": 0}],
                 "environment": {"id": "env-1"}}
    (root / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    view = {"run": {"id": "run-1", "request": "fix add", "checkpoint": 4},
            "state": {"proof": delivered, "proof_root": str(root)}, "proof": delivered,
            "report": {"files": [{"path": "calc.py", "added": 1, "removed": 1}], "undo": {"checkpoint": 4},
                       "proof": delivered}}
    return json.loads(json.dumps(proof.served_view(view, "chat-1")))


def _project_view(services, folder) -> dict:  # noqa: F811
    store, finished = run_project(services, folder, Writer(), FakeTests())
    ids = [hunk["id"] for row in integration.hunks(services, finished) if row["path"] == "calc.py"
           for hunk in row["hunks"]]
    actions.apply(services, store, finished, unverified=True, hunk_ids={"calc.py": ids})
    return json.loads(json.dumps(views.project_view(store, store.load(finished.id))))


def _node_lines(deliveries: list[dict]) -> list:
    script = (f"const {{ deliveryLines }} = require({json.dumps(str(CANONICAL))});"
              f"console.log(JSON.stringify({json.dumps(deliveries)}.map((d) => deliveryLines(d))));")
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(done.stdout)


def _vscode_html(delivery: dict) -> str:
    module = json.dumps(str(ROOT / "integrations" / "vscode-carlegid" / "lib" / "delivery_view.js"))
    script = f"const {{ deliveryHtml }} = require({module}); process.stdout.write(deliveryHtml({json.dumps(delivery)}))"
    return subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60, check=True).stdout


def _web_texts(delivery: dict) -> list[str]:
    return run_node(f"""
const {{ deliveryRows }} = await import("__JS__/components/delivery_rows.js");
const rows = deliveryRows({json.dumps(delivery)});
console.log(JSON.stringify(rows.map((row) => row.textContent)));
""")


@needs_node
def test_the_same_delivery_json_reaches_the_web_vscode_and_the_terminal(services, folder, tmp_path):  # noqa: F811
    turn, project = _turn_view(tmp_path), _project_view(services, folder)
    deliveries = [turn["delivery"], project["delivery"]]
    assert turn["delivery"]["kind"] == "turn" and turn["delivery"]["state"] == "stale"
    assert turn["delivery"]["rerun"] == ["pytest -q", "red -> green: test_calc.py::test_add"]
    assert turn["delivery"]["recheck"] == {"kind": "environment", "id": "env-1"}
    assert turn["delivery"]["undo"]["checkpoint"] == 4 and turn["delivery"]["conversation_id"] == "chat-1"
    assert project["delivery"]["kind"] == "project" and project["delivery"]["state"] == "stale"
    assert project["delivery"]["partial"]["hunks"] == 1 and project["delivery"]["undo"]["checkpoint"]

    shared = _node_lines(deliveries)
    assert shared == [cli_delivery.delivery_lines(item) for item in deliveries], "the terminal says something else"
    for item, lines in zip(deliveries, shared):
        texts = [line["text"] for line in lines]
        items = [entry for line in lines for entry in line.get("items") or []]
        assert items == item["rerun"] and items
        html = _vscode_html(item)
        for text in texts + items:
            assert text.replace(">", "&gt;") in html, f"VS Code does not show {text!r}"
        web = _web_texts(item)
        assert [text for text in web if text in texts] == texts, "the web does not show the same lines"
        assert all(entry in "".join(web) for entry in items)
    cli_turn = cli_delivery.render(turn)
    assert all(line["text"] in cli_turn for line in shared[0]) and "delivery undo --chat chat-1" in cli_turn
    assert "delivery recheck --chat chat-1" in cli_turn
    cli_board = cli_project.render(project)
    assert all(entry in cli_board for entry in project["delivery"]["rerun"])
    assert "applied in part: 1 of 2 hunks (unverified)" in cli_board and "carlegid project undo" in cli_board
