"""
Evidence for a paper, checked by code.

  page_texts(path)       the text of a source page by page: PDF (pypdf), DOCX (python-docx, one page), LaTeX /
                         Markdown / text (pages split on form feeds)
  find_quote()           a quote looked for in those pages after the same normalisation on both sides (ligatures,
                         curly quotes and dashes, words split at the end of a line, spacing, case): the page where it
                         is, or None. Nothing approximate: a paraphrase is NOT a quote
  review_matrix()        the literature-review matrix papers x questions, filled ONLY with the quotes found in the
                         source (the others are rejected and listed), with the gaps (no evidence) and the
                         contradictions (verified quotes marked "supports" and "contradicts" on the same question)
  claim_check()          every number written in the paper's text traced to a table of the paper or to a data / log
                         file (the same value at the printed precision, percentages too), the untraced ones listed
  overlap()              shared 8-word sequences between the paper and the user's earlier texts (local only): the
                         share of the paper found in each one and the longest shared passages
"""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from pathlib import Path

from engine.domains.science.academic import latex

TEXT_SUFFIXES = (".txt", ".md", ".qmd", ".tex", ".rst", ".csv", ".tsv", ".log", ".json", ".jsonl", ".yaml", ".yml")
STANCES = ("supports", "contradicts", "neutral", "")


class EvidenceError(ValueError):
    pass


def page_texts(path: Path) -> list[str]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader

        try:
            reader = PdfReader(str(path))
        except Exception as exc:                       # pypdf raises many kinds of errors on damaged files
            raise EvidenceError(f"{path.name}: not a readable PDF ({exc})") from exc
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")
        if not any(p.strip() for p in pages):
            raise EvidenceError(f"{path.name}: the PDF has no text layer (a scan: OCR it first with ocr_document)")
        return pages
    if suffix == ".docx":
        from docx import Document

        return ["\n".join(p.text for p in Document(str(path)).paragraphs)]
    if suffix in TEXT_SUFFIXES or not suffix:
        return path.read_text(encoding="utf-8", errors="replace").split("\f")
    raise EvidenceError(f"{path.name}: unsupported source type (PDF, DOCX, LaTeX, Markdown or text)")


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = re.sub(r"[\u2018\u2019\u201a\u201b\u2032`]", "'", text)
    text = re.sub(r"[\u201c\u201d\u201e\u201f\u2033«»]", '"', text)
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", text)
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)           # a word split at the end of a line
    text = text.replace("\u00ad", "")
    return " ".join(text.lower().split())


def find_quote(pages: list[str], quote: str, page_hint: int | None = None) -> int | None:
    """1-based page holding the quote (the hinted page first), None when it is not in the source."""
    needle = normalise(quote).strip(" \"'.…")
    if len(needle) < 12:
        return None                                    # too short to be evidence
    order = list(range(len(pages)))
    if page_hint and 1 <= page_hint <= len(pages):
        order.remove(page_hint - 1)
        order.insert(0, page_hint - 1)
    normalised = [normalise(p) for p in pages]
    for index in order:
        if needle in normalised[index]:
            return index + 1
    for index in range(len(pages) - 1):                # a quote across a page break
        if needle in normalised[index] + " " + normalised[index + 1]:
            return index + 1
    return None


def review_matrix(papers: dict[str, list[str]], questions: list[str], cells: list[dict]) -> dict:
    """
    papers: {paper id: page texts}; cells: [{"paper", "question" (text or 1-based number), "quote", "page",
    "stance"}]. Returns {"matrix": {paper: {question: [cells]}}, "rejected": [...], "gaps": [...],
    "contradictions": [...]}.
    """
    matrix = {paper: {question: [] for question in questions} for paper in papers}
    rejected = []
    for cell in cells:
        paper = str(cell.get("paper") or "")
        question = cell.get("question")
        if isinstance(question, int) or str(question).isdigit():
            number = int(question)
            question = questions[number - 1] if 1 <= number <= len(questions) else None
        if paper not in papers or question not in questions:
            rejected.append({**cell, "reason": "unknown paper or question"})
            continue
        stance = str(cell.get("stance") or "").lower()
        if stance not in STANCES:
            stance = ""
        try:
            hint = int(cell.get("page") or 0) or None
        except (TypeError, ValueError):
            hint = None
        page = find_quote(papers[paper], str(cell.get("quote") or ""), hint)
        if page is None:
            rejected.append({**cell, "reason": "QUOTE NOT FOUND in the source text"})
            continue
        note = "" if hint in (None, page) else f"(the quote is on page {page}, not {hint})"
        matrix[paper][question].append({"quote": str(cell["quote"]).strip(), "page": page, "stance": stance,
                                        "note": note})
    gaps = [{"paper": p, "question": q} for p in papers for q in questions if not matrix[p][q]]
    contradictions = []
    for question in questions:
        stances = {(p, c["stance"]) for p in papers for c in matrix[p][question] if c["stance"] in ("supports",
                                                                                                   "contradicts")}
        supporting = sorted(p for p, s in stances if s == "supports")
        against = sorted(p for p, s in stances if s == "contradicts")
        if supporting and against:
            contradictions.append({"question": question, "supports": supporting, "contradicts": against})
    return {"matrix": matrix, "rejected": rejected, "gaps": gaps, "contradictions": contradictions}


def matrix_markdown(result: dict, questions: list[str]) -> str:
    def cell_text(items: list[dict]) -> str:
        if not items:
            return "—"
        return "<br>".join(f"“{c['quote'][:200]}” (p. {c['page']}{', ' + c['stance'] if c['stance'] else ''})"
                           for c in items).replace("|", "\\|")

    lines = ["| Paper | " + " | ".join(f"Q{i}" for i in range(1, len(questions) + 1)) + " |",
             "|---|" + "---|" * len(questions)]
    for paper, row in result["matrix"].items():
        lines.append(f"| {paper} | " + " | ".join(cell_text(row[q]) for q in questions) + " |")
    lines.append("")
    lines += [f"Q{i}: {q}" for i, q in enumerate(questions, 1)]
    if result["contradictions"]:
        lines += ["", "Contradictions:"] + [f"- {c['question']}: supported by {', '.join(c['supports'])}; "
                                             f"contradicted by {', '.join(c['contradicts'])}"
                                             for c in result["contradictions"]]
    if result["gaps"]:
        lines += ["", "Gaps (no evidence found in the source): " + "; ".join(
            f"{g['paper']} / Q{questions.index(g['question']) + 1}" for g in result["gaps"])]
    return "\n".join(lines) + "\n"


def matrix_csv(result: dict, questions: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["paper", "question", "quote", "page", "stance"])
    for paper, row in result["matrix"].items():
        for question in questions:
            for cell in row[question]:
                writer.writerow([paper, question, cell["quote"], cell["page"], cell["stance"]])
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# Claim check
# --------------------------------------------------------------------------- #

NUMBER = re.compile(r"(?<![\w.])(-?\d+(?:[.,]\d+)?)\s*(\\?%|\\,?\\%|percent|per cent)?(?![\w])")
# Commands and environments that hold no claim (identifiers, layout, front matter, code): blanked before the check
SKIPPED_COMMANDS = re.compile(r"\\(?:label|ref|eqref|cref|Cref|autoref|pageref|cite\w*|parencite|textcite|"
                              r"includegraphics|usepackage|documentclass|input|include|bibliography\w*|"
                              r"addbibresource|url|href|hspace|vspace|setlength|addtolength|"
                              r"section|subsection|subsubsection|paragraph|copyrightyear|copyrightclause|ccsdesc|"
                              r"conference|address|author|affiliation|institute|email|thanks|date|journal|"
                              r"acmConference|acmYear|acmDOI|acmISBN|setcopyright|newcommand|renewcommand)\*?"
                              r"(?:\s*\[[^\]]*\])*\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}")
SKIPPED_ENVIRONMENTS = re.compile(r"\\begin\{(tabular\*?|tabularx|longtable|table\*?|keywords?|CCSXML|lstlisting|"
                                  r"verbatim|minted|filecontents\*?)\}.*?\\end\{\1\}", re.DOTALL)
LENGTH = re.compile(r"-?\d+(?:\.\d+)?\s*(?:pt|cm|mm|in|em|ex|bp|\\(?:text|line|column)width|\\linewidth)")
TABULAR = re.compile(r"\\begin\{(tabular\*?|tabularx|longtable|table\*?)\}(.*?)\\end\{\1\}", re.DOTALL)


def _blank(match: re.Match) -> str:
    return re.sub(r"[^\n]", " ", match.group(0))


def _value(raw: str) -> tuple[float, int]:
    text = raw.replace(",", ".")
    decimals = len(text.split(".")[1]) if "." in text else 0
    return float(text), decimals


def _matches(claim: float, decimals: int, percent: bool, value: float) -> bool:
    tolerance = 0.5 * 10 ** (-decimals) + 1e-12
    if abs(value - claim) <= tolerance:
        return True
    return percent and abs(value * 100 - claim) <= tolerance


def numbers_in(text: str) -> list[tuple[float, int]]:
    found = []
    for match in NUMBER.finditer(text):
        try:
            found.append(_value(match.group(1)))
        except ValueError:
            continue
    return found


def source_numbers(path: Path) -> list[tuple[float, str]]:
    """(value, 'file:line') of every number of a data / log / text file (JSON values included)."""
    found = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise EvidenceError(f"{path.name}: not readable ({exc})") from exc
    for number, line in enumerate(text.splitlines(), 1):
        for match in re.finditer(r"(?<![\w.])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", line):
            try:
                found.append((float(match.group(0)), f"{path.name}:{number}"))
            except ValueError:
                continue
    return found


def claim_check(project: latex.Project, sources: list[Path], min_value: float = 10.0) -> dict:
    """
    The numbers of the paper's prose traced to its tables or to the source files. Integers under `min_value`
    (counts such as "3 layers") and years are not checked (listed as skipped). Returns {"traced", "untraced",
    "skipped", "tables"}.
    """
    text = project.text
    tables: list[tuple[float, str]] = []
    for number, match in enumerate(TABULAR.finditer(text), 1):
        for value, _ in numbers_in(SKIPPED_COMMANDS.sub(" ", match.group(2))):
            tables.append((value, f"table {number} of the paper"))
    pool = list(tables)
    for path in sources:
        pool += source_numbers(path)
    # blanked, newlines kept: every line keeps its number; the preamble holds no claim
    body = SKIPPED_ENVIRONMENTS.sub(_blank, SKIPPED_COMMANDS.sub(_blank, text))
    begin = body.find("\\begin{document}")
    if begin > 0:
        body = re.sub(r"[^\n]", " ", body[:begin]) + body[begin:]
    prose_lines = [(project.where(file, line_number), line, original)
                   for (file, line_number, original), line in zip(project.lines, body.split("\n"))]
    traced, untraced, skipped = [], [], 0
    for where, line, original in prose_lines:
        cleaned = LENGTH.sub(" ", line)
        for match in NUMBER.finditer(cleaned):
            try:
                value, decimals = _value(match.group(1))
            except ValueError:
                continue
            percent = bool(match.group(2))
            if (decimals == 0 and abs(value) < min_value and not percent) or \
                    (decimals == 0 and 1900 <= value <= 2100 and not percent):
                skipped += 1
                continue
            shown = match.group(0).strip()
            hits = [origin for source_value, origin in pool if _matches(value, decimals, percent, source_value)]
            row = {"number": shown, "where": where, "context": " ".join(original.split())[:140]}
            if hits:
                traced.append({**row, "source": sorted(set(hits))[:3]})
            else:
                untraced.append(row)
    return {"traced": traced, "untraced": untraced, "skipped": skipped, "tables": len(TABULAR.findall(text))}


# --------------------------------------------------------------------------- #
# Overlap with the user's own earlier texts
# --------------------------------------------------------------------------- #

SHINGLE = 8


def words_of(path: Path) -> list[str]:
    if path.suffix.lower() == ".tex":
        project = latex.read_project(path)
        return [w.lower() for w in latex.plain_words(project.text)]
    text = "\n".join(page_texts(path))
    return [w.lower() for w in re.findall(r"[^\W\d_][\w'-]*", text)]


def _shingles(words: list[str], size: int = SHINGLE) -> dict[tuple[str, ...], list[int]]:
    found: dict[tuple[str, ...], list[int]] = {}
    for index in range(len(words) - size + 1):
        found.setdefault(tuple(words[index:index + size]), []).append(index)
    return found


def overlap(paper: list[str], other: list[str], size: int = SHINGLE) -> dict:
    """{"share": fraction of the paper's word sequences found in `other`, "passages": [(start, length, text)]}."""
    mine = _shingles(paper, size)
    theirs = set(_shingles(other, size))
    if not mine:
        return {"share": 0.0, "passages": []}
    hit_positions = sorted(i for gram, positions in mine.items() if gram in theirs for i in positions)
    covered = set()
    for start in hit_positions:
        covered.update(range(start, start + size))
    passages, start, last = [], None, None
    for position in hit_positions:
        if start is None:
            start, last = position, position
        elif position <= last + 1:
            last = position
        else:
            passages.append((start, last + size - start))
            start, last = position, position
    if start is not None:
        passages.append((start, last + size - start))
    passages.sort(key=lambda p: -p[1])
    return {"share": len(covered) / max(1, len(paper)),
            "passages": [(s, n, " ".join(paper[s:s + n])) for s, n in passages[:5]]}


def as_json(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, default=str)
