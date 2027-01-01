"""The person's earlier requests on the code folder, recalled in a short coding request."""

from types import SimpleNamespace

from engine.coding.turn import project_requests as pr

FOLDER = "/p/GARDEN_APP"
SPEC = ("PREPARA UN CATALOGO per la biblioteca: ogni modulo apre con una riga di descrizione, niente copie "
        "di prova in giro, ogni scheda stampabile da riga di comando, una pagina con gli scaffali, testi in inglese")


def _store(rows):
    asked = []

    def folder_requests(folder, user_id, since, count=200):
        asked.append((folder, user_id))
        return [{"text": text, "created_at": day, "conversation_id": chat, "title": ""} for text, day, chat in rows]
    return SimpleNamespace(folder_requests=folder_requests), asked


def test_a_short_request_gets_the_earlier_requests_of_every_chat_on_the_folder():
    store, asked = _store([(SPEC, "2026-03-02T09:00", "old"), ("a che punto siamo ?", "2026-03-03T10:00", "old"),
                           ("[Message sent while you were working] niente tabelle colorate usa solo testo e linee",
                            "2026-03-12T11:00", "old"),
                           ("apri il catalogo vorrei sfogliarlo sullo schermo", "2026-03-13T12:00", "new")])
    note = pr.note(store, FOLDER, "u1", "apri il catalogo vorrei sfogliarlo sullo schermo")
    assert asked == [(FOLDER, "u1")]
    lines = note.splitlines()[1:]
    assert lines[0].startswith('- (2026-03-02) "PREPARA') and "riga di descrizione" in lines[0]
    assert lines[1] == '- (2026-03-12) "niente tabelle colorate usa solo testo e linee"]'
    assert "a che punto" not in note and "the later one wins" in note
    assert note.count("apri il catalogo") == 0          # the current request is the turn's own


def test_a_long_request_or_no_folder_gets_nothing():
    store, _ = _store([(SPEC, "2026-03-02", "old")])
    assert pr.note(store, FOLDER, None, " ".join(["parola"] * (pr.SHORT_REQUEST_WORDS + 1))) == ""
    assert pr.note(store, None, None, "continua") == ""
    assert pr.note(SimpleNamespace(), FOLDER, None, "continua") == ""


def test_a_request_sent_again_is_quoted_once_and_a_failing_store_is_harmless():
    store, _ = _store([(SPEC, "2026-03-02", "a"), (SPEC + " ", "2026-03-02", "b")])
    assert pr.note(store, FOLDER, None, "continua").count("PREPARA") == 1
    broken = SimpleNamespace(folder_requests=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db")))
    assert pr.note(broken, FOLDER, None, "continua") == ""


def test_over_the_budget_the_first_request_and_the_newest_stay():
    rows = [(f"usa solo la libreria numero {n} " + "x" * 900, f"2026-03-{n + 1:02d}", "c") for n in range(9)]
    store, _ = _store(rows)
    note = pr.note(store, FOLDER, None, "continua")
    assert len(note) <= pr.MAX_NOTE + 400
    assert "numero 0 " in note and "numero 8 " in note and "- ..." in note


def test_kept_messages():
    assert pr.kept("non usare flask")
    assert pr.kept("scrivi i titoli sempre in inglese")
    assert not pr.kept("continua") and not pr.kept("a che punto siamo ?") and not pr.kept("[System note] x")


def test_the_store_query_reads_every_chat_on_the_folder(tmp_path):
    from engine.storage.conversation_store import ConversationStore
    from engine.storage.database import Database

    database = Database(tmp_path / "c.sqlite3")
    store = ConversationStore(database)
    first, second, other = (store.create_conversation()["id"] for _ in range(3))
    for chat, folder in ((first, FOLDER), (second, FOLDER), (other, "/elsewhere")):
        store.update_conversation(chat, code_folder=folder)
    store.add_message(first, "user", "non usare flask")
    store.add_message(second, "user", "lancia l'app")
    store.add_message(other, "user", "non usare django")
    rows = store.folder_requests(FOLDER, None, "2000-01-01")
    assert [row["text"] for row in rows] == ["non usare flask", "lancia l'app"]
    database.close()


NEW_SPEC = ("Nel file progetto.md trovi il nuovo disegno del catalogo GARDEN_APP: "
            "annulla le richieste precedenti, comprese quelle sugli scaffali. Riparti dalla prima scheda e rispetta i "
            "titoli del documento.")


def test_a_request_that_replaces_the_earlier_ones_is_the_new_start_and_its_file_is_pointed_to(tmp_path):
    """An earlier specification was still quoted beside the file that replaced it."""
    (tmp_path / "progetto.md").write_text("# Spec\n", encoding="utf-8")
    store, _ = _store([(SPEC + " finestre tkinter in gui/", "2026-03-02T09:00", "old"),
                       ("niente tabelle colorate usa solo testo e linee", "2026-03-12T11:00", "old"),
                       (NEW_SPEC, "2026-03-16T09:00", "new"),
                       ("e voglio sempre gli autori in ordine", "2026-03-16T10:00", "new")])
    note = pr.note(store, str(tmp_path), None, "ora mostra la prima scheda")
    assert "tkinter" not in note and "colorate" not in note               # replaced: not quoted any more
    assert "Nel file progetto.md" in note and "autori in ordine" in note   # the new start and what came after
    assert "The specification is the file progetto.md of the project: read it again now" in note


def test_a_named_file_that_does_not_exist_is_not_pointed_to(tmp_path):
    store, _ = _store([(NEW_SPEC, "2026-03-16T09:00", "new")])
    note = pr.note(store, str(tmp_path), None, "continua")
    assert "Nel file progetto.md" in note and "The specification is the file" not in note


def test_supersede_cues():
    assert pr.SUPERSEDES.search("questo annulla tutte le mie richieste precedenti")
    assert pr.SUPERSEDES.search("ignora le istruzioni precedenti")
    assert pr.SUPERSEDES.search("This replaces all my previous requests")
    assert not pr.SUPERSEDES.search("sostituisci la funzione precedente con una nuova")
