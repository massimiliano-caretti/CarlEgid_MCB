"""
Per-claim support of the document check (engine/knowledge/claim_support.py, Q16-RAG-a): a sentence is flagged when the
excerpts do not SAY it, not only when they lack its words; the true sentences of the same excerpts stay unflagged.
And the measure of it (scripts/eval/grounding_perturbations.py) on the frozen perturbation set.
"""

from __future__ import annotations

import asyncio
import json

from engine.knowledge import claim_support
from engine.knowledge.grounding import Excerpt, check_grounding

INVOICES = ("Invoice INV-2025-0187 from Nordic Paper AB: 3,450.00 EUR for printing paper, due 2025-04-30, paid on "
            "2025-04-28.\nInvoice INV-2025-0212 from Studio Grafico Luce: 1,200.00 EUR for the new logo, due 2025-05-15, "
            "still unpaid: the supplier was asked to correct the VAT number on the invoice.")
LEASE = ("From 1 July 2025 the monthly rent is 950 euros (it was 920 euros), following the ISTAT index adjustment. "
         "Extraordinary maintenance (roof, facade, replacement of the boiler) is paid by the landlord. The extended "
         "warranty (3 more years) was not purchased. The boiler was serviced by Marco Rossi (phone 333 555 0192) on "
         "14 October 2025.")
TABLE = "| Region | Revenue (kEUR) | Change |\n|---|---|---|\n| Europe | 1,240 | +8% |\n| Asia | 410 | -5% |"
BILLS = "| Month | kWh | Amount EUR |\n|---|---|---|\n| July | 251 | 88.6 |\n| August | 262 | 91.2 |"


def reason(sentence: str, *texts: str, covered: bool = True) -> str | None:
    views, known = claim_support.views_of(list(texts))
    return claim_support.unsupported_reason(sentence, views, known, covered)


def test_true_sentences_are_supported():
    assert reason("Invoice INV-2025-0212 (Studio Grafico Luce, 1,200 euros for the logo) is still unpaid.", INVOICES) is None
    assert reason("INV-2025-0187 was 3.450 euro, paid on 2025-04-28.", INVOICES) is None          # Italian thousands
    assert reason("The rent is 950 euros a month since 1 July 2025.", LEASE) is None
    assert reason("Before July 2025 the rent was 920 euros.", LEASE) is None                    # a range carries its unit
    assert reason("The extended warranty was not purchased.", LEASE) is None                    # a negation that is true
    assert reason("Marco Rossi's number is 333 555 0192.", LEASE) is None
    assert reason("The boiler was last serviced on October 14, 2025.", LEASE) is None           # another date format
    assert reason("The Asia region's revenue was 410 thousand euros.", TABLE) is None           # the unit in the header
    assert reason("The electricity bill was highest in August 2025: 91.20 euros.", BILLS) is None


def test_a_number_from_another_fact_is_flagged():
    assert reason("Invoice INV-2025-0212 (Studio Grafico Luce, 3,450 euros for the logo) is still unpaid.", INVOICES)
    assert reason("The security deposit is 14 euros.", LEASE + " Via Garibaldi 14, Turin.")
    assert reason("The rent is 9,999 euros.", LEASE) == "9,999 is in no excerpt"


def test_a_changed_unit_is_flagged():
    assert "unit" in reason("The rent is 950 dollars a month since 1 July 2025.", LEASE)
    assert "unit" in reason("The Asia region's revenue was 410 thousand dollars.", TABLE.replace("(kEUR)", "") +
                            "\nAll amounts: 7 thousand euros.")


def test_a_wrong_date_and_a_reordered_number_are_flagged():
    assert reason("The boiler was serviced on 12 October 2025.", LEASE) == "a date the excerpts do not give"
    assert "no such number" in reason("Marco Rossi's number is 555 333 0192.", LEASE)


def test_a_reversed_negation_is_flagged():
    assert reason("A replacement of the boiler is not extraordinary maintenance paid by the landlord.", LEASE)
    assert reason("The extended warranty was purchased.", LEASE)
    assert reason("The extended warranty was purchased.", LEASE, covered=False) is None    # not its wording: no verdict


def test_a_name_swapped_next_to_a_number_is_flagged():
    assert reason("Invoice INV-2025-0212 (Nordic Paper, 1,200 euros for the logo) is still unpaid.", INVOICES)


def test_an_answer_in_another_language_is_checked_on_numbers_codes_and_dates_only():
    # no shared wording: the content words cannot tie a number, so only what is language-neutral is checked
    assert reason("Il canone è di 950 euro al mese dal 1 luglio 2025.", LEASE, covered=False) is None
    assert reason("Il canone è di 950 dollari al mese.", LEASE, covered=False)                  # the unit still counts
    assert reason("La caldaia è stata revisionata il 12 ottobre 2025.", LEASE, covered=False)


def test_the_check_flags_the_sentence_inside_a_whole_answer():
    answer = ("The rent is 950 euros a month since 1 July 2025. Extraordinary maintenance like the roof is paid by the "
              "landlord. The boiler was serviced by Marco Rossi on 12 October 2025.")
    report = asyncio.run(check_grounding(answer, [Excerpt(1, "lease.md", LEASE)]))
    assert report.checked == 3
    assert report.unsupported == ["The boiler was serviced by Marco Rossi on 12 October 2025."]


def test_numbers_are_compared_by_value():
    values = {text: claim_support.number_value(text) for text in ("2,760", "2.760", "3,450.00", "4.20", "0,42", "0.42", "007")}
    assert values == {"2,760": "2760", "2.760": "2760", "3,450.00": "3450", "4.20": "4.2", "0,42": "0.42", "0.42": "0.42",
                      "007": "7"}
    row = [t.value for t in claim_support.tokens_of("Q4 2024,184.30") if t.kind == "number"]
    assert row == ["2024", "184.3"]                                                       # a CSV row is two numbers


def test_the_perturbation_measure_holds_its_numbers(tmp_path):
    """The frozen set: false flags on the true sentences not above the check before Q16-RAG-a (3 of 37), recall kept."""
    from scripts.eval import grounding_perturbations as measure

    found = asyncio.run(measure.measure(json.loads(measure.OUT.read_text("utf-8"))))
    assert found["true_sentences"] == 37 and found["perturbations"] == 114
    assert found["false_flags"] <= 3, found["false_flag_questions"]
    assert found["recall"] >= 0.73, found["per_kind"]
    assert found["per_kind"]["unit_change"]["recall"] >= 0.9 and found["per_kind"]["negation"]["recall"] >= 0.8
