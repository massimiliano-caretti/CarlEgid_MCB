"""F089: the scoring of the OCR error-rate bench (scripts/bench/ocr_error_rate.py), no model needed."""

from __future__ import annotations

from scripts.bench.ocr_error_rate import (TABLE, build_pages, error_rates, levenshtein, normalise, score_page,
                                          summary, table_row_match)
from engine.tools.files.ocr import UNREADABLE_MARK


def test_levenshtein_counts_edits_on_characters_and_words():
    assert levenshtein("kitten", "sitting") == 3
    assert levenshtein("", "abc") == 3
    assert levenshtein("a b c".split(), "a x c d".split()) == 2


def test_normalise_drops_markdown_but_keeps_accents_and_case():
    text = "# Titolo\n| A | B |\n|---|:---:|\n**Perché** è  così\n"
    assert normalise(text) == "Titolo A B Perché è così"
    assert normalise("è") == "è"                       # decomposed accents compare equal


def test_error_rates_are_zero_on_a_perfect_read_and_grow_with_mistakes():
    assert error_rates("Già, però è così.", "Già, però è così.")["cer"] == 0
    rates = error_rates("Già, però è così.", "Gia, pero e cosi.")
    assert rates["cer"] == round(4 / 17, 4) and rates["wer"] == 1.0


def test_table_rows_match_markdown_pipes_or_tabs_in_order_only():
    text = "| Articolo | Quantità | Prezzo |\n|---|---|---|\n| **Caffè macinato** | 2 | 7,40 |\nTè verde\t1\t3,15\n" \
           "Pane integrale | 4,50 | 3"
    assert table_row_match(TABLE, text) == round(3 / len(TABLE), 4)


def test_the_blank_page_must_come_back_marked_and_no_text_page_may():
    pages = {p["name"]: p for p in build_pages()}
    assert len(pages) == 8
    assert score_page(pages["blank"], UNREADABLE_MARK)["ok"] is True
    assert score_page(pages["blank"], "qualcosa")["ok"] is False
    wrong = score_page(pages["accents"], UNREADABLE_MARK)
    assert wrong["marked_unreadable"] and wrong["cer"] == 1.0
    table = score_page(pages["table"], pages["table"]["reference"])
    assert table["cer"] == 0 and table["table_rows"] == 1.0
    result = summary([wrong, table, score_page(pages["blank"], UNREADABLE_MARK)])
    assert result["false_unreadable"] == ["accents"] and result["blank_marked"] is True
