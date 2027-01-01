"""
A long list asked for in the chat becomes a tracker artifact (kinds/tracker.py) the way the other kinds are made:
the kind guessed from the words (turn_intent.py, with interface.artifact_list_guess on: only when no other kind is
named, so a page or a document with a list stays what it was; off, such a turn names no kind as before), the turn
note naming its Markdown format, artifact_publish with kind "lista" / "tracker" and the list as content (kept
as tracker.md, so later `edits` change the Markdown), and the fallback that publishes a list written in the answer.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts.answer_fallback import pick
from engine.assistant.artifacts.store import ArtifactStore
from engine.assistant.artifacts.turn_intent import for_turn, guess_kind, turn_note
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.artifacts.publish_args import kind_of
from engine.tools.framework.base import ToolContext

LIST = "\n".join(["# Cose da fare", "", "## Casa", "1. ⬜ Pagare la luce", "2. ✅ Comprare il pane", "## Lavoro"]
                 + [f"{n}. ⚠️ T-{n} — Controllare il punto {n}" for n in range(3, 40)])


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def run(svc, arguments):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit, user_id="u1")
    return asyncio.run(ArtifactPublishTool().run(arguments, context))


@pytest.mark.parametrize("text, kind", [
    ("fammi un artefatto con la lista delle cose da fare per il trasloco", "tracker"),
    ("make an artifact: a checklist for the trip", "tracker"),
    ("crea un artefatto elenco dei 100 film da vedere", "tracker"),
    ("un artefatto pagina html con una checklist", "page"),           # another kind named: it wins
    ("un artefatto documento con la lista dei capitoli", "document"),
    ("un artefatto foglio di calcolo con la lista della spesa", "spreadsheet"),
])
def test_the_kind_is_guessed_last(text, kind):
    assert guess_kind(text, lists=True) == kind
    assert guess_kind(text) == (None if kind == "tracker" else kind)           # the switch off: as before


def test_the_turn_note_names_the_markdown_format():
    assert for_turn("fammi un artefatto con la lista delle cose da fare", coding=False)["kind"] is None
    intent = for_turn("fammi un artefatto con la lista delle cose da fare", coding=False, lists=True)
    note = turn_note(intent)
    assert intent["kind"] == "tracker" and 'artifact_publish(kind="tracker"' in note and "'- [ ] text'" in note


@pytest.mark.parametrize("value", ["tracker", "lista", "elenco", "checklist", "to do", "Lista di controllo"])
def test_kind_synonyms(value):
    assert kind_of(value) == "tracker"


def test_a_long_list_made_from_the_chat_and_edited(svc):
    made = run(svc, {"kind": "lista", "title": "Cose da fare", "content": LIST})
    assert made.ok, made.output
    card = made.cards[0]
    assert card["artifact_kind"] == "tracker"
    record = svc.artifacts.get(card["id"])
    manifest = svc.artifacts.manifest(card["id"], record["current_version"])
    generated = ("_build/", "_vendor/")
    assert {f for f in manifest if not f.startswith(generated)} == {"index.html", "tracker.md"}   # the Markdown: the source
    assert all(f.startswith(("_vendor/carlegid-tracker", "_build/tracker-data.")) for f in manifest if f.startswith(generated))
    page, _ = svc.artifacts.read_file(card["id"], 1, "index.html")
    assert b'<span id="tr-total">39</span>' in page and b"T-39" in page
    changed = run(svc, {"artifact_id": card["id"], "edits": [{"old": "1. ⬜ Pagare la luce", "new": "1. ✅ Pagare la luce"}]})
    assert changed.ok, changed.output
    source, _ = svc.artifacts.read_file(card["id"], 2, "tracker.md")
    assert "1. ✅ Pagare la luce" in source.decode()


def test_the_fallback_publishes_a_list_written_in_the_answer():
    fenced = f"Ecco la lista:\n\n```markdown\n{LIST}\n```\n"
    assert pick(fenced, "tracker") == ("tracker", {"path": "tracker.md", "content": LIST + "\n"})
    assert pick(fenced, None)[0] == "document"                                 # no list asked for: as before
    bare = "Ecco:\n\n## Casa\n- pane\n- latte\n- uova\n\nBuona spesa!"
    assert pick(bare, "tracker") == ("tracker", {"path": "tracker.md", "content": "## Casa\n- pane\n- latte\n- uova"})
    assert pick("Solo due:\n- pane\n- latte", "tracker") is None
