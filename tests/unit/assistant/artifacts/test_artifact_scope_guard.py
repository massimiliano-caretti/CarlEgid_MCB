"""
The scope of a change to the open artifact (engine/assistant/artifacts/scope_guard.py): a delete the message never
asked is refused, a document's sections the message does not name keep their text; and through artifact_publish on a
real store (the live failures of 2026-11-16: "accorcia la sezione Luce" deleted it, "riscrivi l'introduzione" rewrote
the rest too). Plus the parser's generalisations measured on held-out requests (infinitives, "che moltiplica").
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import scope_guard
from engine.assistant.artifacts.kinds import sheet_model, slides_model
from engine.assistant.artifacts.plans import plan
from engine.assistant.artifacts.service import Viewer, artifact_service
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.database import Database
from engine.tools.artifacts.artifact_publish import ArtifactPublishTool
from engine.tools.framework.base import ToolContext

DOC = "# Guida\n\nIntro informale.\n\n## Luce\n\nLuce indiretta, vicino alla finestra.\n\n## Acqua\n\nPoca acqua.\n"


def test_a_delete_the_message_never_asked_is_refused():
    ops = [{"op": "replace", "at": 2, "_n": 1}, {"op": "delete", "at": "Luce", "_n": 2}]
    assert "op 2 (delete) is refused" in scope_guard.refused_ops(ops, "Accorcia la sezione Luce.")
    assert scope_guard.refused_ops(ops, "Elimina la sezione Luce.") == ""
    assert scope_guard.refused_ops(ops, "") == ""                         # no open artifact: as before
    assert scope_guard.refused_ops([{"op": "replace"}], "Accorcia la sezione Luce.") == ""


def test_the_sections_the_message_does_not_name_keep_their_text():
    rewritten = DOC.replace("Intro informale.", "Introduzione formale.").replace("Poca acqua.", "Acqua abbondante.")
    files = [{"path": "index.md", "content": rewritten}]
    kept = scope_guard.kept_sections("document", {"index.md": DOC}, files, "Riscrivi l'introduzione in tono formale.")
    text = kept[0]["content"]
    assert "Introduzione formale." in text and "Poca acqua." in text and "Acqua abbondante." not in text
    short = DOC.replace("Luce indiretta, vicino alla finestra.", "Luce indiretta.").replace("Poca acqua.", "Niente.")
    text = scope_guard.kept_sections("document", {"index.md": DOC}, [{"path": "index.md", "content": short}],
                                     "Accorcia la sezione Luce")[0]["content"]
    assert "Luce indiretta.\n" in text and "Poca acqua." in text
    for message in ("Rendi tutto più formale", "Correggi i refusi", "Riscrivi anche il resto"):   # the whole: as written
        assert scope_guard.kept_sections("document", {"index.md": DOC}, files, message) == files
    assert scope_guard.kept_sections("slides", {"index.md": DOC}, files, "Accorcia la sezione Luce") == files


@pytest.fixture()
def svc(tmp_path):
    database = Database(tmp_path / "main.db")
    yield SimpleNamespace(database=database, settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)),
                          artifacts=ArtifactStore(database, tmp_path / "artifacts"))
    database.close()


def test_artifact_publish_applies_the_scope_of_the_open_artifacts_request(svc):
    viewer = Viewer(user_id=None, local=True)
    aid = artifact_service(svc).create(viewer, "Guida", [{"path": "index.md", "content": DOC}], "document")["id"]

    async def emit(event):
        return None

    context = ToolContext(conversation_id="c" * 32, model_name="m", services=svc, emit=emit)
    context.open_artifact_id, context.open_artifact_message = aid, "Accorcia la sezione Luce."
    tool = ArtifactPublishTool()
    refused = asyncio.run(tool.run({"artifact_id": aid, "ops": [{"op": "delete", "at": "Luce"}]}, context))
    assert not refused.ok and "refused" in refused.output
    done = asyncio.run(tool.run({"artifact_id": aid, "content": DOC.replace(
        "Luce indiretta, vicino alla finestra.", "Luce indiretta.").replace("Poca acqua.", "Tanta.")}, context))
    text = artifact_service(svc).read(aid, viewer, path="index.md")["content"]
    assert done.ok and "Luce indiretta.\n" in text and "Poca acqua." in text


def test_held_out_phrasings_after_the_generalisation():
    deck = {"slides.md": "# A\n\n---\n\n# B\n\n---\n\n# C\n\n---\n\n# D\n"}
    found = plan("slides", "Puoi mettere la quarta diapositiva subito dopo la prima?", deck)
    assert [s.text("title") for s in slides_model.read({**deck, **found.files}).slides] == ["A", "D", "B", "C"]
    sheet = {"sheet.json": json.dumps(sheet_model.load_value(sheet_model.from_csv("P,Prezzo,Quantità\nx,2,3\n")))}
    found = plan("spreadsheet", "Inserisci una colonna «Totale» che moltiplica prezzo e quantità.", sheet)
    cells = sheet_model.load(found.files["sheet.json"])["sheets"][0]["cells"]
    assert cells["D1"]["v"] == "Totale" and cells["D2"]["f"] == "=B2*C2"
