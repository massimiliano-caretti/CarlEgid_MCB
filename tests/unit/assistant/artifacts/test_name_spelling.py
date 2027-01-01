"""
The project's own names keep their exact capitals in an AppliCE's title and description (limits.spelled), whoever
wrote them: a model, or a blank AppliCE named from a lower-cased kind label ("Codicebook senza titolo", 2026-12-15).
Paths and metadata keys (data/codicebook/, metadata.codicebook) are left alone.
"""
import pytest

from engine.assistant.artifacts.limits import spelled
from engine.assistant.artifacts.store import ArtifactStore, FileChange
from engine.storage.database import Database


@pytest.mark.parametrize("text, expected", [
    ("Codicebook senza titolo", "CodiCEBook senza titolo"),
    ("my CODICEBOOK", "my CodiCEBook"),
    ("two codicebooks", "two CodiCEBooks"),
    ("Codice Book di prova", "CodiCEBook di prova"),
    ("Una applice nuova", "Una AppliCE nuova"),
    ("CodiCEBook and AppliCE", "CodiCEBook and AppliCE"),
    ("data/codicebook/abc", "data/codicebook/abc"),
    ("metadata.codicebook.kernel", "metadata.codicebook.kernel"),
    ("Il codice è bello", "Il codice è bello"),
    ("applicare le regole", "applicare le regole"),
])
def test_the_names_are_spelled_exactly_and_nothing_else_changes(text, expected):
    assert spelled(text) == expected


def test_non_text_is_returned_as_it_is():
    assert spelled(None) is None and spelled(3) == 3


def test_a_title_is_saved_and_read_with_the_exact_spelling(tmp_path):
    store = ArtifactStore(Database(tmp_path / "main.db"), tmp_path / "artifacts")
    record = store.create("owner", "Codicebook senza titolo", [FileChange("index.html", b"<p>x</p>")])
    assert store.get(record["id"])["title"] == "CodiCEBook senza titolo"
