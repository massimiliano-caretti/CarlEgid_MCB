"""
ART-R's live eval (scripts/eval/artifacts_live.py) without an engine: the fifteen fixed cases, the scorer (made /
edited, a question for details, an error), the summary, the refusal of the live ports, and one run through a fake
transport (a new chat per case, the open artifact created first and sent as artifact_id, the composer's kind, the
cleanup). No model, no network.
"""

from __future__ import annotations

import importlib
import json

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("eval")
harness = importlib.import_module("artifacts_live")


def by_id(case_id: str) -> dict:
    return next(case for case in harness.CASES if case["id"] == case_id)


def ok(**extra) -> dict:
    return {"status": 200, "errors": [], "done": True, "answer": "Fatto: l'artefatto è pronto.", "made": [],
            "seconds": 12.5, "tools": ["artifact_publish"], **extra}


def test_fifteen_fixed_cases():
    ids = [case["id"] for case in harness.CASES]
    assert len(ids) == 15 and len(set(ids)) == 15
    assert "cover_letter" in ids and "edit_title" in ids
    edits = [case for case in harness.CASES if case.get("setup")]
    assert {case["setup"]["kind"] for case in edits} == {"document", "slides", "spreadsheet"}
    assert "cambia il titolo" in by_id("edit_title")["message"].lower()
    assert by_id("composer_sheet")["artifact_kind"] == "spreadsheet"
    # every create case but the composer's names an artifact (turn_intent needs the word)
    from engine.agents.tool_choice.tool_selector.keywords import ARTIFACT_INTENT
    for case in harness.CASES:
        if not case.get("setup") and not case.get("artifact_kind"):
            assert ARTIFACT_INTENT.search(case["message"].lower()), case["id"]


@pytest.mark.parametrize("answer, asked", [
    ("Ecco la lettera con i segnaposto [Nome].", False),
    ("Ho creato l'artefatto. Vuoi che aggiunga una sezione sulle competenze?", False),
    ("Would you like me to add a chart?", False),
    ("Per scriverla mi servono alcune informazioni: qual è il tuo nome e l'azienda?", True),
    ("Could you tell me which company it is for?", True),
    ("Che tipo di grafico preferisci?", True),
    ("", False),
])
def test_asks_details(answer, asked):
    assert harness.asks_details(answer) is asked


def test_score_create_and_edit():
    letter = by_id("cover_letter")
    row = harness.score(letter, ok(made=["document"]))
    assert row["pass"] and row["kind_ok"] and row["reasons"] == []
    wrong = harness.score(letter, ok(made=["page"]))
    assert wrong["pass"] and not wrong["kind_ok"]                     # made, but another kind: reported apart
    none = harness.score(letter, ok(answer="Qual è il nome dell'azienda?"))
    assert not none["pass"] and none["reasons"] == ["nothing published", "asked for details"]
    error = harness.score(letter, ok(made=["document"], errors=["boom"]))
    assert not error["pass"] and error["reasons"] == ["error"]
    unfinished = harness.score(letter, ok(made=["document"], done=False))
    assert not unfinished["pass"] and unfinished["error"]
    title = by_id("edit_title")
    assert harness.score(title, ok(before=1, after=2))["pass"]
    same = harness.score(title, ok(before=1, after=1, made=["document"]))   # a new artifact instead of the edit
    assert not same["pass"] and same["reasons"] == ["not edited"]


def test_summary():
    rows = [harness.score(by_id("cover_letter"), ok(made=["document"], seconds=10)),
            harness.score(by_id("slides"), ok(made=["page"], seconds=30)),
            harness.score(by_id("svg"), ok(answer="Quale colore preferisci?", seconds=20))]
    result = harness.summary(rows)
    assert (result["passed"], result["total"], result["kind_ok"], result["asked"]) == (2, 3, 1, 1)
    assert result["median_s"] == 20 and result["max_s"] == 30 and result["target"] == 13
    assert result["failed"] == ["svg: nothing published, asked for details"]


def test_live_ports_refused():
    for url in ("http://127.0.0.1:8780", "https://127.0.0.1:8781", "http://127.0.0.1:8775", "http://127.0.0.1"):
        with pytest.raises(SystemExit):
            harness.check_engine_url(url)
    harness.check_engine_url("http://127.0.0.1:8783")


def test_unknown_case_refused():
    with pytest.raises(SystemExit):
        harness.pick("nope")
    assert [case["id"] for case in harness.pick("svg, edit_title")] == ["svg", "edit_title"]


class FakeEngine:
    """Answers like the engine: a new chat, artifacts made by the 'model', the stream of a turn."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.artifacts: dict[str, dict] = {}
        self.bodies: list[dict] = []
        self.count = 0

    def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "POST" and path == "/api/conversations":
            self.count += 1
            return 200, {"id": f"c{self.count}"}
        if method == "POST" and path == "/api/artifacts":
            artifact = {"id": f"a{len(self.artifacts) + 1}", "kind": body["kind"], "current_version": 1,
                        "conversation_id": None}
            self.artifacts[artifact["id"]] = artifact
            return 200, artifact
        if method == "GET" and path.startswith("/api/artifacts?conversation_id="):
            chat = path.split("=", 1)[1]
            return 200, {"artifacts": [a for a in self.artifacts.values() if a["conversation_id"] == chat]}
        if method == "GET" and path.startswith("/api/artifacts/"):
            return 200, self.artifacts[path.rsplit("/", 1)[1]]
        if method in ("DELETE", "POST"):
            return 200, {}
        return 404, {}

    def stream(self, method, path, body, on_event=None):
        self.bodies.append(body)
        events = [{"type": "permission_request", "request_id": "p1", "tool": "read_file"},
                  {"type": "artifact_writing", "kind": "document", "chosen": False},
                  {"type": "tool_call", "name": "artifact_publish"}]
        if body.get("artifact_id"):
            self.artifacts[body["artifact_id"]]["current_version"] += 1
        else:
            made = {"id": f"a{len(self.artifacts) + 1}", "kind": body.get("artifact_kind") or "document",
                    "current_version": 1, "conversation_id": body["conversation_id"]}
            self.artifacts[made["id"]] = made
        events += [{"type": "message_end", "message": {"content": "Fatto."}}, {"type": "done"}]
        for event in events:
            if on_event:
                on_event(event)
        return 200, events, ""


def test_run_through_a_fake_engine(tmp_path, capsys):
    engine = FakeEngine()
    out = tmp_path / "out.json"
    code = harness.main(["--case", "cover_letter,composer_sheet,edit_sheet", "--json", str(out)], transport=engine,
                        busy=lambda: [])
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["summary"]["passed"] == 3 and data["summary"]["kind_ok"] == 3
    assert [row["tools"] for row in data["rows"]] == [["artifact_publish"]] * 3
    assert data["summary"]["writing_seen"] == 3 and all(row["writing_s"] >= 0 for row in data["rows"])
    composer, edit = engine.bodies[1], engine.bodies[2]
    assert composer["artifact_kind"] == "spreadsheet" and "artifact_id" not in composer
    assert edit["artifact_id"] == "a3" and engine.bodies[0]["freeze_memory"] is True
    sheet = next(body for method, path, body in engine.calls if method == "POST" and path == "/api/artifacts")
    assert sheet["kind"] == "spreadsheet" and sheet["files"][0]["path"] == "sheet.json"
    assert json.loads(sheet["files"][0]["content"])["sheets"][0]["cells"]
    denied = [body for method, path, body in engine.calls if path == "/api/permissions/p1"]
    assert denied and all(body == {"decision": "deny"} for body in denied)
    deleted = {path for method, path, _ in engine.calls if method == "DELETE"}
    assert {"/api/conversations/c1", "/api/conversations/c3", "/api/artifacts/a1", "/api/artifacts/a2",
            "/api/artifacts/a3"} <= deleted
    assert "3/3 passed" in capsys.readouterr().out
