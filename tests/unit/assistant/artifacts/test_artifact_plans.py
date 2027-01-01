"""
The deterministic plan of an edit request (engine/assistant/artifacts/plans): Italian and English requests read
into the kinds' edit ops, sure steps applied together, guesses kept apart, anything not understood left to the model
in the user's words (never lost).
"""

from __future__ import annotations

import json

import pytest

from engine.assistant.artifacts.edits import board_ops
from engine.assistant.artifacts.kinds import board_text, sheet_model, slides_model, whiteboard
from engine.assistant.artifacts.plans import plan
from engine.assistant.artifacts.plans.words import clauses, position, stem_match, value_text

DECK = "# La bicicletta\nSottotitolo\n\n---\n\n# Salute\n- Movimento\n\n---\n\n# Risparmio\n- Soldi\n\n---\n\n# Ambiente\n- Aria\n"
SHEET = "Prodotto,Prezzo,Quantità\nPane,2,3\nLatte,1.5,2\nUova,3,1\n"
DOC = "# Guida\n\nIntro.\n\n## Luce\n\nPoca.\n\n## Acqua\n\nPoca.\n\n## Terriccio\n\nLeggero.\n"
DASH = {"data.csv": "mese,vendite,costi\ngennaio,1000,700\nfebbraio,1200,750\n",
        "dashboard.json": json.dumps({"charts": [{"type": "bar", "data": "data.csv", "x": "mese", "y": "vendite",
                                                  "title": "Vendite"}]})}
BOARD = "title: Trasloco\nnote: Scatoloni\nnote: Imballare\nnote: Trasporto\narrow: Scatoloni -> Imballare\n"


def _deck(found):
    return [slide.text("title") for slide in slides_model.read({"slides.md": DECK, **found.files}).slides]


def _sheet_files():
    return {"sheet.json": json.dumps(sheet_model.load_value(sheet_model.from_csv(SHEET)))}


def _rows(files):
    sheet = sheet_model.load(files["sheet.json"])["sheets"][0]
    return [[(cell or {}).get("f") or sheet_model.shown(cell) for cell in row] for row in sheet_model.grid(sheet)], sheet


def _board_files():
    board, _ = board_text.parse(BOARD)
    return {"board.json": json.dumps(board)}


def test_words_cut_requests_and_read_numbers():
    assert clauses("Sposta la slide 4 dopo la prima e cambia il tema in scuro.") == [
        "Sposta la slide 4 dopo la prima", "cambia il tema in scuro"]
    assert clauses("Mostra vendite e costi nello stesso grafico") == ["Mostra vendite e costi nello stesso grafico"]
    assert clauses('rename slide 2 to "Hello, world" then delete slide 3') == ['rename slide 2 to "Hello, world"',
                                                                               "delete slide 3"]
    assert (position("terza", 5), position("last", 5), position("penultima", 5), position("7", 5)) == (3, 5, 4, 7)
    assert value_text("1,80") == "1.8" and value_text("1.500") == "1500" and value_text("4") == "4"
    assert stem_match("prezzi", ["Prodotto", "Prezzo"]) == "Prezzo" and stem_match("latte", ["Latte"]) == "Latte"
    assert stem_match("pr", ["Prodotto", "Prezzo"]) is None


@pytest.mark.parametrize("message, titles", [
    ("Sposta la slide 4 subito dopo la prima.", ["La bicicletta", "Ambiente", "Salute", "Risparmio"]),
    ("Prendi la slide 4 e mettila dopo la prima", ["La bicicletta", "Ambiente", "Salute", "Risparmio"]),
    ("metti l'ultima slide prima della seconda", ["La bicicletta", "Ambiente", "Salute", "Risparmio"]),
    ("move the last slide to the start", ["Ambiente", "La bicicletta", "Salute", "Risparmio"]),
    ("sposta la slide Ambiente in seconda posizione", ["La bicicletta", "Ambiente", "Salute", "Risparmio"]),
    ("swap slides 2 and 4", ["La bicicletta", "Ambiente", "Risparmio", "Salute"]),
    ("Elimina le slide 2 e 3", ["La bicicletta", "Ambiente"]),
    ("Cambia il titolo della slide 3 in «Quanto si risparmia».", ["La bicicletta", "Salute", "Quanto si risparmia",
                                                                   "Ambiente"]),
    ("duplica la slide 2", ["La bicicletta", "Salute", "Salute", "Risparmio", "Ambiente"]),
])
def test_slide_moves_and_structure_are_sure(message, titles):
    found = plan("slides", message, {"slides.md": DECK})
    assert found.complete and _deck(found) == titles and not found.candidate


def test_slides_compound_keeps_the_original_numbers_and_leaves_the_rest_annotated():
    found = plan("slides", "Sposta la slide 4 dopo la prima e cambia il titolo della slide 3 in «Soldi»",
                 {"slides.md": DECK})
    assert _deck(found) == ["La bicicletta", "Ambiente", "Salute", "Soldi"] and found.complete
    found = plan("slides", "Sposta la slide 4 dopo la prima e aggiungi le note alla slide 3", {"slides.md": DECK})
    assert found.done and found.rest == ["aggiungi le note alla slide 3 (now slide 4, «Risparmio»)"]
    themed = plan("slides", "Cambia il tema della presentazione in scuro.", {"slides.md": DECK})
    assert slides_model.read({"slides.md": DECK, **themed.files}).theme == "dark"


def test_a_pronoun_without_its_slide_is_only_a_guess_and_content_goes_to_the_model():
    found = plan("slides", "mettila dopo la prima", {"slides.md": DECK}, history="la slide 3 non mi piace")
    assert not found.files and found.rest == ["mettila dopo la prima"] and found.candidate
    assert [s.text("title") for s in slides_model.read({"slides.md": DECK, **found.candidate}).slides] == [
        "La bicicletta", "Risparmio", "Salute", "Ambiente"]
    for message in ("Aggiungi le note del relatore alla slide 2.", "Rendi la slide 2 un confronto a due colonne",
                    "sposta la slide 9 dopo la prima", "mettila dopo la prima"):
        found = plan("slides", message, {"slides.md": DECK})
        assert not found.files and found.rest and not found.candidate


@pytest.mark.parametrize("message, row1, check", [
    ("Aggiungi una colonna Totale con Prezzo per Quantità per ogni riga.", ["Prodotto", "Prezzo", "Quantità", "Totale"],
     lambda rows: [row[3] for row in rows[1:]] == ["=B2*C2", "=B3*C3", "=B4*C4"]),
    ("Aggiungi una colonna IVA 22% calcolata sul prezzo.", ["Prodotto", "Prezzo", "Quantità", "IVA 22%"],
     lambda rows: rows[1][3] == "=B2*0.22"),
    ("Aggiungi una riga: Caffè, prezzo 4, quantità 2.", None, lambda rows: rows[4] == ["Caffè", "4", "2"]),
    ("add a row Coffee, 4, 2", None, lambda rows: rows[4] == ["Coffee", "4", "2"]),
    ("Cambia il prezzo del latte a 1,80.", None, lambda rows: rows[2] == ["Latte", "1.8", "2"]),
    ("imposta B3 a 5", None, lambda rows: rows[2][1] == "5"),
    ("Elimina la riga delle uova.", None, lambda rows: [row[0] for row in rows] == ["Prodotto", "Pane", "Latte"]),
    ("elimina la colonna Quantità", ["Prodotto", "Prezzo"], lambda rows: True),
    ("Aggiungi in fondo una riga Totale con la somma delle quantità.", None,
     lambda rows: rows[4] == ["Totale", "", "=SUM(C2:C4)"]),
])
def test_sheet_requests(message, row1, check):
    found = plan("spreadsheet", message, _sheet_files())
    rows, _ = _rows({**_sheet_files(), **found.files})
    assert found.complete and (row1 is None or rows[0] == row1) and check(rows)


def test_sheet_charts_and_a_compound_request():
    found = plan("spreadsheet", "Crea un grafico a barre dei prezzi dei prodotti.", _sheet_files())
    assert found.complete and _rows(found.files)[1]["charts"][0]["range"] == "A1:B4"
    found = plan("spreadsheet", "fai un grafico a linee di B2:B4", _sheet_files())
    assert _rows(found.files)[1]["charts"][0] == {**_rows(found.files)[1]["charts"][0], "type": "line", "range": "A1:B4"}
    found = plan("spreadsheet", "aggiungi una colonna Totale con Prezzo per Quantità, poi elimina la riga del pane e "
                                "crea un grafico a linee delle quantità", _sheet_files())
    rows, sheet = _rows(found.files)
    assert [row[0] for row in rows] == ["Prodotto", "Latte", "Uova"] and rows[1][3] == "=B2*C2"
    assert found.complete and sheet["charts"][0]["range"] == "A1:C3"
    assert sheet["charts"][0]["series"] == ["C"] and sheet["charts"][0]["type"] == "line"    # not side by side: only C
    left = plan("spreadsheet", "ordina per prezzo", _sheet_files())
    assert not left.files and left.rest == ["ordina per prezzo"]


@pytest.mark.parametrize("message, check", [
    ("Aggiungi un grafico a linee dei costi.", lambda c, d: c[1] == {"type": "line", "data": "data.csv", "x": "mese",
                                                                    "y": "costi"}),
    ("Trasforma il grafico in un grafico a linee.", lambda c, d: len(c) == 1 and c[0]["type"] == "line"),
    ("Aggiungi un indicatore KPI con il totale delle vendite.", lambda c, d: c[1]["type"] == "kpi" and
     c[1]["y"] == "vendite" and c[1]["agg"] == "sum"),
    ("Aggiungi il mese di luglio con vendite 1500 e costi 900.", lambda c, d: d.splitlines()[-1] == "luglio,1500,900"),
    ("Mostra vendite e costi nello stesso grafico a barre.", lambda c, d: c[0]["y"] == ["vendite", "costi"]),
    ("Aggiungi una tabella con tutti i dati.", lambda c, d: c[1]["type"] == "table"),
    ("cambia le vendite di febbraio a 1150", lambda c, d: d.splitlines()[-1] == "febbraio,1150,750"),
])
def test_dashboard_requests(message, check):
    found = plan("dashboard", message, DASH)
    out = {**DASH, **found.files}
    assert found.complete and check(json.loads(out["dashboard.json"])["charts"], out["data.csv"])


@pytest.mark.parametrize("message, seen", [
    ("Aggiungi una nota «Pulizie» dopo Trasporto, con una freccia da Trasporto.", ["#5 note yellow: Pulizie",
                                                                                   "arrow: #4 -> #5"]),
    ("Aggiungi un riquadro «Budget» collegato con una freccia a Scatoloni.", ["#5 box: Budget", "arrow: #5 -> #2"]),
    ("Elimina la nota Imballare.", ["3 things"]),
    ("Rendi rosa la nota Trasporto.", ["#4 note pink: Trasporto"]),
    ("Cambia il titolo in «Trasloco a marzo».", ["#1 title: Trasloco a marzo"]),
    ("Rinomina la nota Scatoloni in «Comprare scatoloni».", ["#2 note yellow: Comprare scatoloni"]),
])
def test_whiteboard_requests(message, seen):
    found = plan("whiteboard", message, _board_files())
    view = board_ops.view(whiteboard.load({"board.json": found.files["board.json"]}))
    assert found.complete and all(line in view for line in seen)


def test_document_structure_is_planned_and_the_writing_left_to_the_model():
    files = {"index.md": DOC}
    toc = plan("document", "Aggiungi un indice delle sezioni subito sotto il titolo.", files)
    assert toc.complete and toc.files["index.md"].startswith("# Guida\n\n**Indice**\n\n- Luce\n- Acqua\n- Terriccio\n\nIntro.")
    assert plan("document", "Elimina la sezione Terriccio.", files).files["index.md"].rstrip().endswith("Poca.")
    title = plan("document", "Cambia il titolo del documento in «Curare le piante».", files)
    assert title.files["index.md"].startswith("# Curare le piante\n")
    moved = plan("document", "sposta la sezione Acqua dopo Terriccio", files).files["index.md"]
    assert moved.index("## Terriccio") < moved.index("## Acqua")
    mixed = plan("document", "rinomina la sezione Luce in «Esposizione» e accorcia la sezione Acqua", files)
    assert "## Esposizione" in mixed.files["index.md"] and mixed.rest == ["accorcia la sezione Acqua"]
    for message in ("Riscrivi l'introduzione in tono più formale.", "Aggiungi una sezione «Concime» dopo Acqua."):
        found = plan("document", message, files)
        assert not found.files and found.rest


def test_a_kind_without_a_parser_or_an_empty_message_plans_nothing():
    assert plan("page", "sposta la slide 2", {"index.html": "<p>x</p>"}).rest == []
    assert not plan("slides", "", {"slides.md": DECK}).files
