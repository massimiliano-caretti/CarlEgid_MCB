"""
Private-document QA benchmark (bench/rag_qa, scripts/bench/run_rag_bench.py): To-do list 2 items R1-R2.

  - generated fixtures (text PDF, scanned PDF, Word with a table, PowerPoint with speaker notes, Excel, email) load
    through the document loaders as the manifest expects; the Italian / English / mixed static documents exist;
  - offline run: ingestion report (needs_ocr and unsupported as expected, timing), headline retrieval metrics at
    1.0 on the scorable questions, nDCG, ambiguity coverage, grouping by kind and language, known gaps and
    OCR-only questions reported apart, dense-only baseline never better than the hybrid;
  - answers of any system: accuracy, citation precision / coverage, the document check's pass rate (not faithfulness);
    export of fixtures and questions for a comparison with other systems.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]


def load_bench():
    path = PROJECT_ROOT / "scripts" / "bench" / "run_rag_bench.py"
    spec = importlib.util.spec_from_file_location("run_rag_bench", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(coro):
    return asyncio.run(coro)


def test_generated_fixtures_load_through_the_document_loaders(tmp_path):
    from engine.knowledge.loaders.documents import load_document, load_pdf_document

    bench = load_bench()
    documents, generated = bench.prepare_documents(tmp_path)
    expected = {fixture.path: fixture.expected for fixture in generated}
    assert expected["home/boiler_certificate_scan.pdf"] == "needs_ocr" and expected["work/mail_offer_rossi.eml"] == "indexed"
    contract = load_pdf_document(documents / "work/contract_nordic_2025.pdf")
    assert "4.55 EUR" in contract.sections[0].text and "7 working days" in contract.sections[0].text
    assert not contract.pages_without_text and contract.title == "Supply contract Nordic Paper 2025"
    scan = load_pdf_document(documents / "home/boiler_certificate_scan.pdf")
    assert scan.pages_without_text == [1] and not scan.sections                     # a scanner's output: no text layer
    report = " ".join(section.text for section in load_document(documents / "work/quarterly_report_q1_2025.docx"))
    assert "Asia | 410 | -5%" in report and "212 employees" in report
    deck = load_document(documents / "work/kickoff_deck.pptx")
    assert any("Giulia Martini" in section.text for section in deck)
    assert any("Speaker notes: Fallback launch date" in section.text for section in deck)   # item D3
    bills = load_document(documents / "home/utility_bills_2025.xlsx")
    assert bills[0].location == "sheet 'Electricity'" and "| August | 262 | 91.2 |" in bills[0].text
    mail = load_document(documents / "work/mail_offer_rossi.eml")                      # item D2
    assert mail[0].location == "message" and "Subject: Offerta manutenzione caldaie uffici" in mail[0].text
    assert "1.850 euro" in mail[0].text and "Carlo Rossi" in mail[0].text
    assert (documents / "home/lease_addendum_2025.md").exists() and (documents / "papers/appunti_rag.md").exists()
    assert len(bench.fixture_files(documents)) == 19


def test_rag_benchmark_runs_offline_with_ingestion_and_retrieval_metrics():
    bench = load_bench()
    report = run(bench.run_bench(compare_dense=True))
    questions = bench.load_questions()
    hybrid, dense, ingestion = report["hybrid"], report["dense_only"], report["ingestion"]
    assert report["embedder"] == "hash-embedder" and hybrid["questions"] == len(questions["questions"]) == 35
    assert ingestion["by_status"]["needs_ocr"] == 1 and "unsupported" not in ingestion["by_status"] and ingestion["as_expected"]
    assert ingestion["files"] == 19 and ingestion["success_rate"] == round(ingestion["indexed"] / 19, 3)
    assert ingestion["seconds"] >= 0 and ingestion["details"]["work/mail_offer_rossi.eml"]["status"] == "indexed"
    assert hybrid["scored"] == 30                                                      # 35 - 4 negatives - 1 OCR-only
    assert hybrid["answer_recall_at_k"] == 1.0 and hybrid["source_hit_at_k"] == 1.0 and hybrid["scope_ok"] == 1.0
    assert 0.5 < hybrid["ndcg_at_k"] <= 1.0 and hybrid["ambiguity_covered"] == 1.0
    assert set(hybrid["by_lang"]) == {"en", "it", "mixed"}
    assert {"comparative", "temporal", "ambiguous", "table", "exact_id"} <= set(hybrid["by_kind"])
    assert hybrid["gaps"] == {}                                                        # D2 and D3 closed them
    assert set(hybrid["requires"]) == {"q25"} and hybrid["requires"]["q25"]["answer_recall"] is False
    assert hybrid["mrr"] >= dense["mrr"] and hybrid["answer_recall_at_k"] >= dense["answer_recall_at_k"]
    assert hybrid["retrieval_s"]["mean"] >= 0 and hybrid["retrieval_s"]["max"] >= hybrid["retrieval_s"]["mean"]
    rows = {row["id"]: row for row in report["rows"]}
    assert rows["q30"]["ambiguity_covered"] and rows["q17"]["ndcg"] > 0 and rows["q22"]["answer_recall"]
    assert rows["q01"]["kind"] == "temporal" and rows["q01"]["answer_recall"]


def test_answers_of_any_system_are_scored_with_citations_and_the_grounding_pass(tmp_path):
    bench = load_bench()
    questions = bench.load_questions()
    documents, _ = bench.prepare_documents(tmp_path)
    files = bench.fixture_files(documents)
    answers = {}
    for item in questions["questions"]:
        if item.get("negative"):
            answers[item["id"]] = "This is not found in your documents."
        elif item.get("alternatives"):
            answers[item["id"]] = " ".join(item["alternatives"][0]["must"])
        else:
            answers[item["id"]] = " ".join(item["must"])
    answers["q01"] = {"answer": "The rent is 900 euros, due by the 5th."}                                  # wrong figure
    answers["q08"] = {"answer": "INV-2025-0187 was 3,450.00 EUR, paid on 2025-04-28 (supplier_invoices.txt).",
                      "cited": ["work/supplier_invoices.txt"]}
    answers["q13"] = {"answer": "The constant k in Reciprocal Rank Fusion is usually 60 according to my notes. "
                                "The notes also say that the base Transformer model uses 999 attention heads."}
    scored = run(bench.score_answers(questions, answers, documents, None, files))
    rows = {row["id"]: row for row in scored["rows"]}
    assert not rows["q01"]["correct"] and rows["q08"]["correct"] and rows["q13"]["correct"]
    assert rows["q08"]["citation_precision"] == 1.0 and rows["q08"]["citation_coverage"] == 1.0
    assert rows["q08"]["grounding_pass"] == 1.0
    assert rows["q13"]["grounding_pass"] == 0.5                                         # the hallucinated figure
    assert "faithfulness" not in rows["q08"]           # CarlEgid's own check is no independent faithfulness measure
    counted = [item for item in questions["questions"] if not item.get("gap") and not item.get("requires")]
    assert scored["accuracy"] == round((len(counted) - 1) / len(counted), 3)
    assert scored["citation_precision"] == 1.0 and 0 < scored["grounding_pass"] <= 1.0 and scored["faithfulness"] is None
    assert scored["gaps"] == {} and scored["requires"]["q25"]["correct"]              # scored, kept apart
    assert "negative" not in scored["by_kind"] or scored["by_kind"]["negative"] == 1.0
    assert bench.contains("It cost 2,760 euros", "2760") and bench.contains("1.850 euro + IVA", "1850")
    assert bench.contains("3,450.00 EUR", "3450") and not bench.contains("The price is 4.20 EUR", "4.55")
    # A JSONL from another system, and the export for it
    jsonl = tmp_path / "theirs.jsonl"
    jsonl.write_text(json.dumps({"id": "q07", "answer": "Still unpaid: the VAT number must be corrected.", "cited": ["work/supplier_invoices.txt"]}) + "\n",
                     encoding="utf-8")
    theirs = bench.read_answers(jsonl)
    assert theirs["q07"]["cited"] == ["work/supplier_invoices.txt"]
    partial = run(bench.score_answers(questions, theirs, documents, None, files))
    assert partial["rows"][6]["correct"] and sum(row.get("missing", False) for row in partial["rows"]) == 34
    exported = bench.export_fixtures(tmp_path / "export")
    assert "work/contract_nordic_2025.pdf" in exported and (tmp_path / "export" / "home" / "lease_agreement.md").exists()
    lines = tmp_path / "questions.jsonl"
    assert bench.export_questions(lines, questions) == 35
    assert json.loads(lines.read_text(encoding="utf-8").splitlines()[0])["id"] == "q01"
