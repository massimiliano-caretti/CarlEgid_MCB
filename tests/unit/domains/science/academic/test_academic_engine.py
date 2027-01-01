"""
The logic of the academic agent (engine/domains/science/academic), on small real fixtures with the expected values worked out by
hand: bibliographies (BibTeX with @string / concatenation, RIS, CSL-JSON, EndNote XML), cleaning and duplicates; the
parsers of the scholarly APIs and their deduplication; the verification of a reference (a fake citation is NOT
FOUND, a DOI of another paper is a MISMATCH, a retraction is flagged); LaTeX sources, logs and PDFs; the venue rules on
a CEUR-ART sample; deadlines in AoE; the review matrix (only quotes that exist), the claim check, the overlap; the
reviewers' points; tables and figure scripts; the Zotero database read-only.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import date

import httpx
import pytest

from engine.domains.science.academic import bibliography, evidence, figures, latex, review, scholarly, venues, zotero
from tests.support.samples import academic_samples as samples


# --------------------------------------------------------------------------- #
# Bibliographies
# --------------------------------------------------------------------------- #

BIB = r"""@string{nips = "NeurIPS"}
@comment{ignored @article{x, title={no}} }
@inproceedings{vaswani2017,
  author = {Vaswani, Ashish and Noam Shazeer and {Google Brain}},
  title = {Attention Is All You Need},
  booktitle = nips # " 2017",
  year = 2017, pages = {5998-6008}, month = dec,
  doi = {https://doi.org/10.48550/arXiv.1706.03762}
}
@article{dup,
  title = "Attention is all you need", year = {2017}, author = {X, Y}, journal = {J},
  eprint = {1706.03762}, archivePrefix = {arXiv}
}
@article{incomplete, title = {ONLY A TITLE WRITTEN IN CAPITALS}, doi = {not-a-doi}, year = {17}}
@book{incomplete, title = {Same key twice}, publisher = {P}, year = {2001}, author = {A, B}}
"""


def test_bibtex_parse_strings_concatenation_months():
    entries = bibliography.parse_bibtex(BIB)
    assert [e["key"] for e in entries] == ["vaswani2017", "dup", "incomplete", "incomplete"]
    first = entries[0]["fields"]
    assert first["booktitle"] == "NeurIPS 2017" and first["month"] == "Dec" and first["year"] == "2017"
    assert bibliography.split_authors(first["author"]) == [("Vaswani", "Ashish"), ("Shazeer", "Noam"),
                                                         ("Google Brain", "")]
    assert entries[0]["line"] == 3


def test_bibtex_errors_say_where():
    with pytest.raises(bibliography.BibliographyError, match="not closed|unexpected end"):
        bibliography.parse_bibtex("@article{a, title = {x}")
    with pytest.raises(bibliography.BibliographyError, match="without a key"):
        bibliography.parse_bibtex("@article{title = {x}}")


def test_clean_reports_and_merges_without_inventing():
    result = bibliography.clean(bibliography.parse_bibtex(BIB), merge=True)
    keys = [e["key"] for e in result["entries"]]
    assert keys == ["vaswani2017", "incomplete", "incomplete"]
    merged = result["entries"][0]["fields"]
    assert merged["doi"] == "10.48550/arXiv.1706.03762" and merged["pages"] == "5998--6008"
    assert merged["eprint"] == "1706.03762" and "journal" not in merged          # the other's container not added
    assert result["duplicates"] == [["vaswani2017", "dup"]] and result["merged_keys"] == {"dup": "vaswani2017"}
    assert result["missing"]["incomplete"] == ["author", "journal|journaltitle"]
    problems = " ".join(result["problems"])
    assert "malformed DOI 'not-a-doi'" in problems and "year '17'" in problems and "all in capitals" in problems
    assert "same key is used twice" in problems
    again = bibliography.parse_bibtex(bibliography.write_bibtex(result["entries"]))
    assert [e["fields"] for e in again] == [e["fields"] for e in result["entries"]]   # round trip


def test_ris_csl_endnote_round_trips():
    entries = bibliography.clean(bibliography.parse_bibtex(BIB))["entries"][:1]
    ris = bibliography.write_ris(entries)
    assert "TY  - CONF" in ris and "SP  - 5998" in ris and "EP  - 6008" in ris and "ID  - vaswani2017" in ris
    back = bibliography.parse_ris(ris)[0]
    assert back["key"] == "vaswani2017" and back["fields"]["pages"] == "5998--6008"
    assert back["fields"]["doi"] == "10.48550/arXiv.1706.03762"
    csl = json.loads(bibliography.write_csl_json(entries))
    assert csl[0]["type"] == "paper-conference" and csl[0]["issued"] == {"date-parts": [[2017]]}
    assert csl[0]["author"][2] == {"literal": "Google Brain"} and csl[0]["page"] == "5998-6008"
    assert bibliography.parse_csl_json(json.dumps(csl))[0]["fields"]["author"].startswith("Vaswani, Ashish and")
    with pytest.raises(bibliography.BibliographyError, match="before TY"):
        bibliography.parse_ris("AU  - X\nER  - \n")
    xml = ("<xml><records><record><ref-type name=\"Journal Article\">17</ref-type><contributors><authors><author>"
           "<style>Lee, Ann</style></author></authors></contributors><titles><title>On tests</title>"
           "<secondary-title>J. Tests</secondary-title></titles><dates><year>2015</year></dates>"
           "<electronic-resource-num>10.1000/x</electronic-resource-num></record></records></xml>")
    endnote = bibliography.parse_endnote_xml(xml)[0]
    assert endnote["type"] == "article" and endnote["fields"]["journal"] == "J. Tests"
    assert endnote["key"] == "lee2015tests"
    with pytest.raises(bibliography.BibliographyError, match="DTD"):
        bibliography.parse_endnote_xml('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><xml/>')


def test_format_detection():
    assert bibliography.detect_format("refs.bib", "") == "bibtex"
    assert bibliography.detect_format("export.txt", "TY  - JOUR\n") == "ris"
    assert bibliography.detect_format("items.json", "[]") == "csljson"
    assert bibliography.detect_format("lib.xml", "<xml/>") == "endnote"


# --------------------------------------------------------------------------- #
# Scholarly APIs
# --------------------------------------------------------------------------- #

def test_parsers_and_merge():
    arxiv = scholarly.parse_arxiv(samples.ARXIV_ATOM)[0]
    assert arxiv["title"] == "Attention Is All You Need" and arxiv["arxiv"] == "1706.03762"
    assert arxiv["doi"] == "10.48550/arxiv.1706.03762" and arxiv["year"] == "2017"
    openalex = scholarly.parse_openalex(samples.OPENALEX_WORK)
    assert openalex["citations"] == 100000 and openalex["openalex"] == "W2626778328"
    retracted = scholarly.parse_crossref(samples.CROSSREF_RETRACTED)
    assert retracted["retracted"] and retracted["year"] == "2015"
    assert scholarly.crossref_retraction(samples.CROSSREF_RETRACTED) == "10.1000/notice.1"
    s2 = scholarly.parse_s2({"paperId": "abc", "title": "Attention is all you need", "year": 2017,
                             "externalIds": {"ArXiv": "1706.03762"}, "citationCount": 120000,
                             "authors": [{"name": "Ashish Vaswani"}]})
    dblp = scholarly.parse_dblp({"info": {"title": "Attention is All you Need.", "year": "2017",
                                          "authors": {"author": {"text": "Ashish Vaswani 0001"}}}})
    assert dblp["authors"] == ["Ashish Vaswani"] and dblp["title"] == "Attention is All you Need"
    pubmed = scholarly.parse_pubmed({"result": {"uids": ["123"], "123": {
        "title": "A trial.", "pubdate": "2020 Jan", "fulljournalname": "Lancet", "authors": [{"name": "Rossi A"}],
        "articleids": [{"idtype": "doi", "value": "10.1000/abc"}]}}})[0]
    assert pubmed["pmid"] == "123" and pubmed["doi"] == "10.1000/abc" and pubmed["year"] == "2020"
    merged = scholarly.merge([arxiv, openalex, s2, dblp, pubmed])
    assert len(merged) == 2
    assert merged[0]["citations"] == 120000 and merged[0]["sources"] == ["arxiv", "openalex", "semantic_scholar",
                                                                          "dblp"]
    line = scholarly.format_record(merged[0], 1)
    assert line.startswith("1. Attention Is All You Need") and "cited 120000" in line


def test_openalex_ids():
    assert scholarly.openalex_id("W123") == "W123"
    assert scholarly.openalex_id("https://doi.org/10.1000/ABC") == "doi:10.1000/abc"
    assert scholarly.openalex_id("1706.03762") == "doi:10.48550/arxiv.1706.03762"
    assert scholarly.openalex_id("pmid:12345678") == "pmid:12345678"
    with pytest.raises(scholarly.ScholarlyError):
        scholarly.openalex_id("hello")


def _session(monkeypatch, handler):
    from engine.core.settings import ScienceDbSettings
    from engine.integrations.science_databases import client

    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(handler))
    client.LIMITER.reset()
    context = type("C", (), {"restricted": False, "interactive": False, "services": None,
                             "workspace": None, "conversation_id": "c"})()
    return client.Session(context, "academic_references", ScienceDbSettings(rate_limits={
        "crossref": 1000, "openalex": 1000, "arxiv": 1000}))


def test_verify_statuses(monkeypatch):
    def handler(request):
        url = str(request.url)
        if "/works/10.1000/retracted.1" in url:
            return httpx.Response(200, json={"message": samples.CROSSREF_RETRACTED})
        if "/works/10.1000/kipf" in url:
            return httpx.Response(200, json={"message": samples.CROSSREF_KIPF})
        if "api.crossref.org/works?" in url:
            if "graph+convolutional" in url.lower() or "graph%20convolutional" in url.lower():
                return httpx.Response(200, json={"message": {"items": [samples.CROSSREF_KIPF]}})
            return httpx.Response(200, json={"message": {"items": [samples.CROSSREF_RETRACTED]}})
        if "api.openalex.org/works?" in url:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404, json={})

    session = _session(monkeypatch, handler)

    def check(reference):
        with _no_network_patch():
            return asyncio.run(scholarly.verify(session, reference))

    fake = check({"key": "ghost", "title": "Quantum sheaves cure all known diseases", "authors": ["Nobody"]})
    assert fake["status"] == "NOT FOUND" and "closest" in fake["detail"]
    missing_doi = check({"key": "bad", "doi": "10.9999/does.not.exist", "title": "x"})
    assert missing_doi["status"] == "NOT FOUND" and "neither on Crossref nor on OpenAlex" in missing_doi["detail"]
    mismatch = check({"key": "mm", "doi": "10.1000/kipf", "title": "A completely different title about cats"})
    assert mismatch["status"] == "MISMATCH"
    retracted = check({"key": "r", "doi": "10.1000/retracted.1", "title": "A study that was retracted"})
    assert retracted["status"] == "RETRACTED" and "10.1000/notice.1" in retracted["detail"]
    found = check({"key": "kipf2017", "title": "Semi-supervised classification with graph convolutional networks",
                   "year": "2016", "authors": ["Kipf"]})
    assert found["status"] == "VERIFIED" and "DOI found: 10.1000/kipf" in found["detail"]
    assert "year 2016 in the bibliography, 2017 in the record" in found["detail"]


class _no_network_patch:
    """network_limits() of fetch_webpage reads the context: the plain one of these unit tests has none."""

    def __enter__(self):
        import engine.tools.web.web as web

        self.web, self.original = web, web.network_limits
        web.network_limits = lambda context: {}

    def __exit__(self, *exc):
        self.web.network_limits = self.original


# --------------------------------------------------------------------------- #
# LaTeX, logs and PDFs
# --------------------------------------------------------------------------- #

def test_project_and_source_report(tmp_path):
    main = samples.write_ceur_project(tmp_path / "paper")
    project = latex.read_project(main)
    assert any(f.name == "method.tex" for f, _, _ in project.lines)
    assert latex.document_class(project) == ("ceurart", [])
    keys = {e["key"] for e in bibliography.parse_bibtex((main.parent / "refs.bib").read_text())}
    report = latex.source_report(project, keys)
    assert list(report["missing_keys"]) == ["ghost2099"] and report["missing_keys"]["ghost2099"] == ["main.tex:20"]
    assert report["unused_entries"] == ["unused2020"] and report["citations"] == 2
    assert list(report["undefined_refs"]) == ["tab:missing"]
    assert report["figures_missing"] == ["figs/missing_plot (main.tex:31)"] and report["todo"][0].startswith("main.tex:32")
    assert "99.9" not in project.text                                       # the comment is gone
    assert len(latex.plain_words(latex.abstract_text(project))) == 16


def test_input_outside_the_folder_is_not_read(tmp_path):
    (tmp_path / "secret.tex").write_text("secret", encoding="utf-8")
    folder = tmp_path / "paper"
    folder.mkdir()
    (folder / "main.tex").write_text("\\input{../secret}\n", encoding="utf-8")
    project = latex.read_project(folder / "main.tex")
    assert "secret" not in [line for _, _, line in project.lines][1:] and "outside" in project.missing_inputs[0]


def test_parse_log():
    full = "LaTeX Warning: Citation `" + "k" * 40 + "' on page 3 undefined on input line 44."
    log = latex.parse_log(samples.LOG + full[:79] + "\n" + full[79:] + "\n", overfull_min_pt=1.0)
    assert log["undefined"][2]["key"] == "k" * 40
    assert log["undefined"][0] == {"kind": "citation", "key": "ghost2099", "line": 21, "file": "main.tex"}
    assert log["undefined"][1]["kind"] == "reference" and log["undefined"][2]["line"] == 44
    assert log["overfull"] == [{"pt": 12.34567, "where": "main.tex:24-25", "box": "hbox"}]   # 0.2 pt under 1 pt
    assert log["underfull"] == 1 and log["multiply_defined"] == ["sec:intro"] and log["rerun"]
    assert log["missing_files"] == ["figs/missing_plot"]
    assert log["errors"][0]["line"] == 33 and "not found" in log["errors"][0]["message"]


def test_poppler_outputs():
    fonts = latex.parse_pdffonts(samples.PDFFONTS)
    assert fonts == [{"name": "ABCDEF+LMRoman10-Regular", "type": "Type 1", "embedded": True},
                     {"name": "Helvetica", "type": "Type 1", "embedded": False},
                     {"name": "[none]", "type": "Type 3", "embedded": True}]
    images = latex.parse_pdfimages(samples.PDFIMAGES)
    assert [(i["page"], i["x_ppi"]) for i in images] == [(1, 96), (2, 600)]          # the soft mask skipped


def test_pdf_facts_with_pypdf(tmp_path):
    pdf = samples.make_pdf(tmp_path / "p.pdf", ["Intro text", "More", "References\n[1] A. B."], size=(612, 792),
                           author="Ada Rossi")
    facts = latex.pdf_facts(pdf)
    assert facts["pages"] == 3 and facts["sizes"] == [(612, 792)] and facts["author_metadata"] == "Ada Rossi"
    assert facts["fonts"] == [{"name": "Helvetica", "type": "Type1", "embedded": False}]
    assert facts["images"] is None and latex.references_page(facts["page_texts"]) == 3
    assert latex.paper_name((612, 792)) == "letter" and latex.paper_name((595, 842)) == "a4"


# --------------------------------------------------------------------------- #
# Venues
# --------------------------------------------------------------------------- #

def test_ceur_sample_passes_its_rules(tmp_path):
    project = latex.read_project(samples.write_ceur_project(tmp_path / "paper"))
    assert venues.check("ceurart", project, None) == []
    errors = venues.check("ceurart", project, None, abstract_words=10)
    assert errors == [("ERROR", "abstract has 16 words, the limit is 10")]


def test_ceur_rules_catch_the_usual_mistakes(tmp_path):
    main = samples.write_ceur_project(tmp_path / "paper")
    text = main.read_text().replace("\\documentclass{ceurart}", "\\documentclass[twocolumn]{ceurart}")
    text = text.replace("\\section*{Declaration on Generative AI}", "").replace("\\copyrightclause", "\\relax")
    main.write_text(text)
    findings = venues.check("ceurart", latex.read_project(main), None)
    messages = " | ".join(m for _, m in findings)
    assert "twocolumn" in messages and "Declaration on Generative AI" in messages and "CC BY 4.0" in messages
    assert all(severity == "ERROR" for severity, _ in findings)
    wrong = venues.check("ieee", latex.read_project(main), None)
    assert ("ERROR", "document class is ceurart, the venue uses IEEEtran") in wrong


def test_pdf_findings_pages_fonts_dpi_size_anonymity(tmp_path):
    project = latex.read_project(samples.write_ceur_project(tmp_path / "paper"))
    facts = {"pages": 12, "sizes": [(612, 792)], "page_texts": ["x"] * 10 + ["References", "refs"],
             "fonts": latex.parse_pdffonts(samples.PDFFONTS), "images": latex.parse_pdfimages(samples.PDFIMAGES),
             "author_metadata": "Ada Rossi", "tools": []}
    findings = venues.check("ceurart", project, facts, page_limit=10, count_references=False, anonymous=True,
                            author_names=["Ada Rossi"])
    text = " | ".join(f"{s}: {m}" for s, m in findings)
    assert "ERROR: 11 pages up to page 11, where the references start: the limit is 10" in text
    assert "ERROR: paper size letter, the venue uses a4" in text
    assert "ERROR: fonts not embedded: Helvetica" in text and "WARNING: Type 3" in text
    assert "page 1: an image at 96 ppi" in text and "600" not in text.split("ppi")[0][-6:]
    assert "the author name" not in text                                 # not in the PDF's text
    assert "ERROR: anonymity: the PDF metadata names the author 'Ada Rossi'" in text
    assert "the author block names people" in text and "an e-mail address" not in text   # text of the PDF only
    ieee = venues.check("ieee", project, facts)
    assert any(s == "ERROR" and "Type 3" in m for s, m in ieee)


def test_arxiv_checks(tmp_path):
    main = samples.write_ceur_project(tmp_path / "paper")
    findings = venues.check("arxiv", latex.read_project(main), None)
    assert ("INFO" in [s for s, _ in findings]) and any("main.bbl" in m for _, m in findings)
    main.with_suffix(".bbl").write_text("x")
    assert not any("main.bbl" in m for _, m in venues.check("arxiv", latex.read_project(main), None))


@pytest.mark.parametrize("key", list(venues.VENUES))
def test_templates_start_clean(key):
    text = venues.template(key, "My title", anonymous=True)
    assert "My title" in text and "\\begin{document}" in text and "\\end{document}" in text
    assert "Anonym" in text and "\\cite" not in text
    if key == "acm":
        assert "[sigconf,review,anonymous]{acmart}" in text


def test_deadlines_aoe_and_ics():
    result = venues.deadline("2026-11-15", "23:59", "AoE", today=date(2026, 11, 1))
    assert result["utc"].strftime("%Y-%m-%d %H:%M") == "2026-11-16 11:59" and result["zone"] == "AoE (UTC-12)"
    assert result["days_left"] in (14, 15)                     # the local date of that UTC instant
    assert venues.zone_offset("UTC+5:30") == 5.5 and venues.zone_offset("cet") == 1.0
    with pytest.raises(ValueError):
        venues.zone_offset("Mars time")
    calendar = venues.ics([{"title": "ECAI, paper", "utc": result["utc"], "description": "a; b"}])
    assert "DTSTART:20261116T115900Z" in calendar and calendar.count("BEGIN:VALARM") == 2
    assert "SUMMARY:ECAI\\, paper" in calendar and calendar.endswith("END:VCALENDAR\r\n")


def test_wikicfp_page():
    calls = venues.parse_wikicfp(samples.WIKICFP_PAGE)
    assert calls == [{"acronym": "ECAI 2026", "name": "European Conference on Artificial Intelligence",
                      "when": "Oct 19, 2026 - Oct 24, 2026", "where": "Santiago de Compostela, Spain",
                      "deadline": "Apr 15, 2026",
                      "url": "http://www.wikicfp.com/cfp/servlet/event.showcfp?eventid=123&copyownerid=1"}]


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #

def test_quotes_found_only_when_they_exist(tmp_path):
    pdf = samples.make_pdf(tmp_path / "paper.pdf", ["Introduction page", "We observe that sheaf diffu-\nsion "
                                                    "improves accuracy on heterophilic graphs.", "Nothing else"])
    pages = evidence.page_texts(pdf)
    assert evidence.find_quote(pages, "sheaf diffusion improves accuracy on heterophilic graphs", 1) == 2
    assert evidence.find_quote(pages, "sheaf diffusion always beats transformers") is None
    assert evidence.find_quote(pages, "short") is None
    assert evidence.normalise("“Eﬃcient” – ok") == '"efficient" - ok'


def test_review_matrix_rejects_invented_quotes_and_lists_contradictions():
    papers = {"A": ["Sheaf models improve accuracy on heterophilic graphs by a wide margin."],
              "B": ["We find no improvement of sheaf models on heterophilic graphs in our setting."]}
    questions = ["Do sheaves help on heterophily?", "Which datasets?"]
    cells = [{"paper": "A", "question": 1, "quote": "Sheaf models improve accuracy on heterophilic graphs",
              "page": 3, "stance": "supports"},
             {"paper": "B", "question": "Do sheaves help on heterophily?", "stance": "contradicts",
              "quote": "no improvement of sheaf models on heterophilic graphs"},
             {"paper": "B", "question": 2, "quote": "We used Cora, Citeseer and Pubmed for all runs", "page": 1},
             {"paper": "C", "question": 1, "quote": "whatever text is here"}]
    result = evidence.review_matrix(papers, questions, cells)
    assert [c["page"] for c in result["matrix"]["A"][questions[0]]] == [1]
    assert result["matrix"]["A"][questions[0]][0]["note"] == "(the quote is on page 1, not 3)"
    assert [r["reason"] for r in result["rejected"]] == ["QUOTE NOT FOUND in the source text",
                                                          "unknown paper or question"]
    assert result["contradictions"] == [{"question": questions[0], "supports": ["A"], "contradicts": ["B"]}]
    assert {"paper": "A", "question": questions[1]} in result["gaps"]
    markdown = evidence.matrix_markdown(result, questions)
    assert "| A |" in markdown and "Cora" not in markdown and "Contradictions:" in markdown
    assert evidence.matrix_csv(result, questions).count("\n") == 3


def test_claim_check(tmp_path):
    main = samples.write_ceur_project(tmp_path / "paper")
    results = tmp_path / "results.csv"
    results.write_text("model,acc\nbaseline,84.1234\n", encoding="utf-8")
    log = tmp_path / "train.log"
    log.write_text("epoch 10 loss=0.43119 lr=0.05\n", encoding="utf-8")
    project = latex.read_project(main)
    without = evidence.claim_check(project, [])
    assert {u["number"] for u in without["untraced"]} == {"84.12", "0.05", "0.4312"}
    assert [t["number"] for t in without["traced"]] == ["87.3\\%"] and without["tables"] == 1
    assert without["traced"][0]["source"] == ["table 1 of the paper"]
    with_sources = evidence.claim_check(project, [results, log])
    assert with_sources["untraced"] == []
    traced = {t["number"]: t["source"] for t in with_sources["traced"]}
    assert traced["84.12"] == ["results.csv:2"] and traced["0.4312"] == ["train.log:1"]
    assert with_sources["skipped"] >= 2                                     # 3 layers, 2026


def test_overlap_with_earlier_texts(tmp_path):
    old = ("graph neural networks propagate information along the edges of a graph and their depth is limited by "
           "oversmoothing which makes node features indistinguishable after many layers").split()
    new = ("in this work we show that graph neural networks propagate information along the edges of a graph and "
           "their depth is limited by oversmoothing so we propose sheaves").split()
    result = evidence.overlap(new, old)
    assert result["passages"][0][1] == 18 and result["passages"][0][2].startswith("graph neural networks")
    assert round(result["share"], 3) == round(18 / len(new), 3)
    assert evidence.overlap(new, ["unrelated"] * 40)["share"] == 0.0


# --------------------------------------------------------------------------- #
# Review
# --------------------------------------------------------------------------- #

REVIEWS = """Reviewer 1
The paper is interesting.
1. The baseline is weak.
   It should include GAT.
2) Table 2 lacks confidence intervals.

Reviewer #2:
- Typo in Eq. 3 & the 50% claim.
- Related work misses sheaf papers.

Meta-review
Accept with minor revisions.
"""


def test_split_points_and_letters():
    points = review.split_points(REVIEWS)
    assert [(p["reviewer"], p["number"]) for p in points] == [
        ("Reviewer 1", 1), ("Reviewer 1", 2), ("Reviewer 1", 3), ("Reviewer 2", 1), ("Reviewer 2", 2),
        ("Meta-review", 1)]
    assert points[1]["text"] == "The baseline is weak. It should include GAT."
    letter = review.response_letter(points, "Sheaf layers", "md")
    assert letter.count("**Response.**") == 6 and "> Table 2 lacks confidence intervals." in letter
    tex = review.response_letter(points, "Sheaf layers", "tex")
    assert "Eq. 3 \\& the 50\\% claim" in tex and tex.count("\\paragraph{Point") == 6


def test_paper_facts_and_form(tmp_path):
    project = latex.read_project(samples.write_ceur_project(tmp_path / "paper"))
    facts = review.paper_facts(project, 2)
    assert facts["sections"] == ["Introduction", "Method", "Results", "Declaration on Generative AI"] and facts["tables"] == 1
    assert facts["distinct_citations"] == 2 and facts["abstract_words"] == 16
    assert facts["statements"]["generative_ai"] and not facts["statements"]["limitations"]
    form = review.self_review_form("ceurart", facts)
    assert "statements NOT found: limitations" in form and "Fit with the workshop topics" in form


# --------------------------------------------------------------------------- #
# Tables and figures
# --------------------------------------------------------------------------- #

def test_latex_table_rounds_and_bolds(tmp_path):
    data = tmp_path / "res.csv"
    data.write_text("model,acc,loss\nGCN,81.456,0.52\nOurs_v2,84.124,0.47\n", encoding="utf-8")
    table = figures.latex_table(data, ["model", "acc"], 1, {"acc": "max"}, "Accuracy (%)", "tab:acc")
    assert "\\textbf{84.1}" in table and "81.5" in table and "Ours\\_v2" in table and "{lr}" in table
    assert "\\label{tab:acc}" in table and "loss" not in table
    with pytest.raises(figures.FigureError, match="it has: model, acc, loss"):
        figures.latex_table(data, ["f1"])


def test_figure_script_literals(tmp_path):
    data = tmp_path / "curve.csv"
    data.write_text("step,loss\n1,0.9\n2,0.5\n", encoding="utf-8")
    script = figures.figure_script("loss", data, "step", ["loss"], labels={"step": 'x"); import os; ("'})
    compile(script, "make_loss.py", "exec")
    constants = script[script.index("DATA = "):script.index("\n\n\ndef rows")]      # the values block only
    namespace: dict = {"Path": __import__("pathlib").Path, "json": json}
    exec(constants, namespace)
    assert namespace["LABELS"] == {"step": 'x"); import os; ("'} and namespace["YS"] == ["loss"]
    assert namespace["DATA"] == data and namespace["GROUP"] is None
    assert script.count("\nimport os") == 0 and "fig.savefig(HERE / 'loss.pdf')" in script
    with pytest.raises(figures.FigureError):
        figures.figure_script("x", data, "step", ["nope"])


# --------------------------------------------------------------------------- #
# Zotero
# --------------------------------------------------------------------------- #

def test_zotero_database_read_only(tmp_path):
    database = samples.make_zotero_db(tmp_path / "zotero.sqlite")
    before = database.read_bytes()
    entries = zotero.read_database(database)
    assert [e["key"] for e in entries] == ["velickovic2018gat", "bodnar2022sheaf"]     # note and trash left out
    gat = entries[0]
    assert gat["type"] == "article" and gat["fields"]["doi"] == "10.1000/gat" and gat["fields"]["year"] == "2018"
    assert gat["fields"]["author"] == "Velickovic, Petar" and gat["fields"]["journal"] == "Journal of Graphs"
    assert entries[1]["fields"]["booktitle"] == "Proceedings of NeurIPS"
    assert [e["key"] for e in zotero.read_database(database, "Thesis")] == ["bodnar2022sheaf"]
    assert zotero.collection_names(database) == [{"key": "COLL0001", "name": "Thesis"}]
    assert database.read_bytes() == before and not (tmp_path / "zotero.sqlite-journal").exists()
    with pytest.raises(zotero.ZoteroError, match="no Zotero database"):
        zotero.read_database(tmp_path / "none.sqlite")
    broken = tmp_path / "broken.sqlite"
    sqlite3.connect(broken).close()
    with pytest.raises(zotero.ZoteroError, match="not readable as expected"):
        zotero.read_database(broken)


def test_zotero_url_loopback_only():
    assert zotero.local_url("") == "http://127.0.0.1:23119"
    assert zotero.local_url("http://localhost:23119/") == "http://localhost:23119"
    with pytest.raises(zotero.ZoteroError, match="this computer"):
        zotero.local_url("http://example.org:23119")
