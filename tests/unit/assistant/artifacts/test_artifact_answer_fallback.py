"""
The artifact CarlEgid makes itself (engine/assistant/artifacts/answer_fallback.py): only in a turn that named an
artifact and ended without artifact_publish, from exactly one fitting fenced block of the answer (or a file the turn
produced, imported), with the same chat card as the tool and one line added to the saved answer.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant.artifacts import answer_fallback as fb
from engine.assistant.artifacts.store import ArtifactStore
from engine.storage.conversation_store import ConversationStore
from engine.storage.database import Database


@pytest.mark.parametrize("answer, kind, expected", [
    ("Ecco:\n```markdown\n# Guida\n\n## Uno\ntesto\n```\nFatto.", "document", ("document", "index.md")),
    ("```md\n# Bici\n- uno\n# Due\n- due\n```", "slides", ("slides", "slides.md")),
    ("```csv\nvoce,prezzo\npane,2\n```", "spreadsheet", ("spreadsheet", "sheet.csv")),
    ("```markdown\n| a | b |\n|---|---|\n| 1 | 2 |\n```", "spreadsheet", ("spreadsheet", "sheet.csv")),
    ("| a | b |\n|---|---|\n| 1 | 2 |\n", "spreadsheet", ("spreadsheet", "sheet.csv")),         # no fence
    ("```csv\nmese,vendite\ngen,3\n```", "dashboard", ("dashboard", "data.csv")),
    ("```mermaid\nflowchart LR\nA-->B\n```", "mermaid", ("mermaid", "diagram.mmd")),
    ("```jsx\nexport default function App() { return <p/>; }\n```", "react", ("react", "App.jsx")),
    ("```javascript\nexport default function App() { return null; }\n```", "react", ("react", "App.jsx")),
    ("```svg\n<svg viewBox='0 0 1 1'></svg>\n```", "svg", ("svg", "image.svg")),
    ("```xml\n<svg viewBox='0 0 1 1'></svg>\n```", "svg", ("svg", "image.svg")),
    ("```html\n<!doctype html><p>hi</p>\n```", "page", ("page", "index.html")),
    ("```\nnote: a\nnote: b\narrow: a -> b\n```", "whiteboard", ("whiteboard", "board.txt")),
    ("title: Trasloco\nnote: scatole\nnote: furgone\narrow: scatole -> furgone", "whiteboard", ("whiteboard", "board.txt")),
    ("```python\nprint(1)\n```", "code", ("code", "snippet.py")),
    ("```rust\nfn main() {}\n```", "code", ("code", "snippet.rs")),
    ("```mermaid\nflowchart LR\nA-->B\n```", None, ("mermaid", "diagram.mmd")),             # no kind guessed
    ("Installa:\n```bash\nnpm i\n```\n```jsx\nexport default function A() { return null; }\n```", "react",
     ("react", "App.jsx")),                                                                 # one of two fits
])
def test_one_fitting_block_is_picked(answer, kind, expected):
    found = fb.pick(answer, kind)
    assert found is not None and (found[0], found[1]["path"]) == expected


@pytest.mark.parametrize("answer, kind", [
    ("```md\n# a\n```\n```md\n# b\n```", "document"),          # two blocks: never a guess
    ("```python\nprint(1)\n```", "document"),                    # a block of another kind
    ("```csv\na,b\n```", "slides"),
    ("Ecco la guida: annaffia poco.", "document"),               # no block at all
    ("```markdown\n\n```", "document"),                          # an empty block
    ("| a |\n|---|\n| 1 |\n\n| b |\n|---|\n| 2 |\n", "spreadsheet"),   # two tables
])
def test_no_pick_without_exactly_one_fitting_block(answer, kind):
    assert fb.pick(answer, kind) is None


def test_the_title_is_the_heading_or_the_request():
    assert fb.title_of("# Piano trasloco\n\ntesto", "x") == "Piano trasloco"
    assert fb.title_of("a,b\n1,2", "Crea un artefatto con la spesa") == "Crea un artefatto con la spesa"
    request = "Crea un artefatto foglio di calcolo con la spesa settimanale: 5 voci"
    assert fb.title_of("a,b", request, "", "spreadsheet") == "Spesa settimanale"
    assert fb.title_of("a,b", request, 'Ho creato "Spesa Settimanale".', "spreadsheet") == "Spesa Settimanale"
    assert fb.title_of("a,b", "Fammi un artefatto: una tabella con il budget mensile.", "", "spreadsheet") == \
        "Budget mensile"


# ----- after_loop: the whole fallback on a real store ------------------------------------------------------------

@pytest.fixture()
def services(tmp_path):
    database = Database(tmp_path / "main.db")
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path))
    yield SimpleNamespace(database=database, settings=settings, artifacts=ArtifactStore(database, tmp_path / "artifacts"),
                          conversations=ConversationStore(database))
    database.close()


def _turn(services, answer, intent, tool_log=(), produced=(), closed=False):
    chat = services.conversations.create_conversation(title="t", model="m")
    services.conversations.add_message(chat["id"], "user", "crea un artefatto")
    saved = services.conversations.add_message(chat["id"], "assistant", answer)
    events = []

    async def emit(event):
        events.append(event)

    loop = SimpleNamespace(tool_log=list(tool_log), produced_files=list(produced), closed_by_system=closed,
                           trace=SimpleNamespace(event=lambda *a, **k: None))
    turn = SimpleNamespace(loop=loop, request=SimpleNamespace(user_id=None, restricted=False, language="it"),
                           final_text=answer, artifact_intent=intent, tool_context=SimpleNamespace(language="it"),
                           conversation_id=chat["id"], user_text="Crea un artefatto documento sulle piante", emit=emit)
    return turn, saved["id"], events


def test_after_loop_publishes_the_block_with_the_card_and_the_line(services):
    answer = "Ecco la guida:\n```markdown\n# Piante\n\n## Acqua\npoca\n```"
    turn, message_id, events = _turn(services, answer, {"kind": "document", "compute": False})
    text = asyncio.run(fb.after_loop(services, turn))
    assert text.startswith(answer) and "Piante" in text.splitlines()[-1] and text != answer
    saved = services.conversations.get_message(message_id)
    assert saved["content"] == text
    card = next(item for item in saved["attachments"] if item.get("kind") == "artifact")
    assert card["artifact_kind"] == "document" and card["title"] == "Piante" and card["version"] == 1
    assert [e.type for e in events] == ["attachment"] and events[0].data["file"] == card
    record = services.artifacts.get(card["id"])
    assert record["conversation_id"] == turn.conversation_id


@pytest.mark.parametrize("change", [
    {"intent": None},                                            # the message did not name an artifact
    {"tool_log": [("artifact_publish", True)]},                  # the model published
    {"closed": True},                                            # a question / the system closed the turn
])
def test_after_loop_never_fires_outside_its_case(services, change):
    answer = "```markdown\n# Piante\n```"
    arguments = {"intent": {"kind": "document", "compute": False}, **change}
    turn, message_id, events = _turn(services, answer, arguments.pop("intent"), **arguments)
    assert asyncio.run(fb.after_loop(services, turn)) == answer
    assert services.conversations.get_message(message_id)["content"] == answer and not events
    assert services.database.query("SELECT COUNT(*) AS n FROM artifacts")[0]["n"] == 0


def test_a_failed_publish_still_lets_the_fallback_run(services):
    turn, _, events = _turn(services, "```markdown\n# Piante\n```", {"kind": "document", "compute": False},
                            tool_log=[("artifact_publish", False)])
    assert asyncio.run(fb.after_loop(services, turn)) != "```markdown\n# Piante\n```" and events


def test_an_xlsx_made_by_run_python_is_imported(services, tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.append(["voce", "prezzo"])
    book.active.append(["pane", 2])
    path = tmp_path / "outputs" / "spesa.xlsx"
    path.parent.mkdir()
    book.save(path)
    turn, message_id, events = _turn(services, "Ho creato il file spesa.xlsx.", {"kind": "spreadsheet", "compute": False},
                                     tool_log=[("run_python", True)], produced=[{"name": path.name, "path": str(path)}])
    asyncio.run(fb.after_loop(services, turn))
    card = next(item for item in services.conversations.get_message(message_id)["attachments"]
                if item.get("kind") == "artifact")
    assert card["artifact_kind"] == "spreadsheet" and events


def test_a_produced_file_never_becomes_a_board(services, tmp_path):
    path = tmp_path / "plan.xlsx"
    path.write_bytes(b"x")
    turn, _, events = _turn(services, "Fatto.", {"kind": "whiteboard", "compute": False},
                            produced=[{"name": path.name, "path": str(path)}])
    assert asyncio.run(fb.after_loop(services, turn)) == "Fatto." and not events


def test_the_reminder_only_when_nothing_can_be_published():
    def loop(**extra):
        return SimpleNamespace(artifact_intent={"kind": "dashboard", "compute": False}, tool_log=[], produced_files=[],
                               **extra)

    note = fb.reminder(loop(), "Creo subito il cruscotto con un grafico a linee.")
    assert 'artifact_publish(kind="dashboard"' in note and "chart:" in note
    assert fb.reminder(loop(), "Fatto! L'artefatto è pronto.")
    assert fb.reminder(loop(), "Che dati vuoi nel cruscotto?") == ""                      # a question to the user
    assert fb.reminder(loop(), "```csv\nmese,vendite\ngen,3\n```") == ""                   # CarlEgid publishes it
    published = loop()
    published.tool_log = [("artifact_publish", True)]
    assert fb.reminder(published, "Fatto!") == ""
    assert fb.reminder(SimpleNamespace(artifact_intent=None, tool_log=[], produced_files=[]), "Fatto!") == ""
