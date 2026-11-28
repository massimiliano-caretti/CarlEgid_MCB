"""
Peer review support: the facts of a paper measured for a structured self-review, and the reviewers' comments split
into numbered points for a point-by-point response letter.

paper_facts() counts what a reviewer looks at (words, abstract words, sections, figures, tables, equations, distinct
citations, bibliography entries) and detects the statements the usual criteria ask for (limitations / threats to
validity, data and code availability, ethics, reproducibility, related work, conclusion). The model judges the
paper against the criteria with these facts in front of it; the numbers are never estimated.

split_points() finds the reviewers ("Reviewer 2", "R2", "Referee #2", "Revisore 2", "Meta-review") and, inside each
review, the points: numbered items (1. / 1) / (1) / Q1 / W1 / Comment 1), bullets, else the paragraphs. The response
letter quotes every point verbatim with a "Response" and a "Changes in the manuscript" slot.
"""

from __future__ import annotations

import re

from engine.domains.science.academic import latex

CRITERIA = {
    "generic": ("Originality / novelty with respect to the cited related work",
                "Significance of the problem and of the results",
                "Technical soundness: method, proofs, experimental design, statistics",
                "Experimental evidence: baselines, ablations, several seeds / confidence intervals",
                "Reproducibility: data, code, hyper-parameters, environment",
                "Clarity and organisation; figures and tables readable",
                "Related work complete and fairly described",
                "Limitations and threats to validity stated",
                "Ethics, licences of data / models, conflicts of interest"),
    "ceurart": ("Fit with the workshop topics stated in the call",),
    "ieee": ("Fit with the conference scope; IEEE formatting and PDF eXpress compliance",),
    "acm": ("ACM CCS concepts and keywords appropriate; artifact badges if claimed",),
    "lncs": ("Fit with the conference scope; LNCS page limit including references",),
    "elsevier": ("Journal scope; highlights and graphical abstract if required",),
    "arxiv": ("Correct primary category; licence chosen",),
}

STATEMENTS = {
    "limitations": r"\\(?:sub)*section\*?\{[^}]*(?:limitation|threats? to validity)",
    "data_availability": r"data (?:and code )?availability|code availability|available at|github\.com|zenodo",
    "ethics": r"ethic|informed consent|institutional review board|\bIRB\b",
    "reproducibility": r"reproducib|random seed|seeds?\b|hyper-?parameters?",
    "related_work": r"\\(?:sub)*section\*?\{[^}]*(?:related work|background|state of the art)",
    "conclusion": r"\\(?:sub)*section\*?\{[^}]*conclusion",
    "generative_ai": r"generative ai|large language model",
}


def paper_facts(project: latex.Project, bib_entries: int | None = None) -> dict:
    text = project.text
    body = text.split("\\begin{document}", 1)[-1]
    sections = re.findall(r"\\(section|subsection)\*?\s*\{([^}]*)\}", body)
    citations = set()
    for group in latex.CITE.findall(body):
        citations.update(k.strip() for k in group.split(",") if k.strip())
    facts = {
        "words": len(latex.plain_words(body)),
        "abstract_words": len(latex.plain_words(latex.abstract_text(project))),
        "sections": [title for kind, title in sections if kind == "section"],
        "subsections": sum(1 for kind, _ in sections if kind == "subsection"),
        "figures": len(re.findall(r"\\begin\{figure\*?\}", body)),
        "tables": len(re.findall(r"\\begin\{table\*?\}", body)),
        "equations": len(re.findall(r"\\begin\{(?:equation|align|gather|multline)\*?\}", body)),
        "distinct_citations": len(citations),
        "bibliography_entries": bib_entries,
        "statements": {name: bool(re.search(pattern, body, re.IGNORECASE)) for name, pattern in STATEMENTS.items()},
    }
    return facts


def self_review_form(venue_key: str, facts: dict) -> str:
    criteria = list(CRITERIA["generic"]) + list(CRITERIA.get(venue_key, ()))
    present = [name for name, found in facts["statements"].items() if found]
    absent = [name for name, found in facts["statements"].items() if not found]
    lines = ["# Self-review", "", "## Measured facts (computed from the sources)",
             f"- words in the body: {facts['words']}; abstract: {facts['abstract_words']} words",
             f"- sections: {', '.join(facts['sections']) or 'none found'} ({facts['subsections']} subsections)",
             f"- figures {facts['figures']}, tables {facts['tables']}, numbered equations {facts['equations']}",
             f"- distinct citations {facts['distinct_citations']}"
             + (f"; bibliography entries {facts['bibliography_entries']}" if facts["bibliography_entries"] is not None
                else ""),
             f"- statements found: {', '.join(present) or 'none'}",
             f"- statements NOT found: {', '.join(absent) or 'none'}", "", "## Criteria",
             "Score 1 (poor) - 5 (excellent); each judgement with the section / line it rests on.", ""]
    for number, criterion in enumerate(criteria, 1):
        lines += [f"### {number}. {criterion}", "- Score: ", "- Evidence: ", "- To fix: ", ""]
    lines += ["## Summary", "- Main strengths: ", "- Main weaknesses: ", "- Recommendation: "]
    return "\n".join(lines) + "\n"


REVIEWER = re.compile(r"^\s*(?:#+\s*)?(?:\*\*)?\s*(?:(?:reviewer|referee|revisore|review)\s*#?\s*(\d+|[A-Z])\b|"
                      r"(R\d+)\b|(meta-?review(?:er)?))\s*(?:\*\*)?\s*[:.)-]?\s*$", re.IGNORECASE)
ITEM = re.compile(r"^\s*(?:(?:\(?(\d{1,2})[.)]|\((\d{1,2})\))|(?:Q|W|C|Comment|Point|Weakness|Question)\s*"
                  r"(\d{1,2})\s*[:.)-]|[-*•])\s+", re.IGNORECASE)


def split_points(text: str) -> list[dict]:
    """[{"reviewer", "number", "text"}] in the order of the text."""
    reviews: list[tuple[str, list[str]]] = []
    current_name, current = "Reviewer 1", []
    for line in text.splitlines():
        header = REVIEWER.match(line)
        if header:
            if any(x.strip() for x in current):
                reviews.append((current_name, current))
            label = header.group(1) or header.group(2) or header.group(3)
            current_name = ("Meta-review" if header.group(3) else
                            f"Reviewer {label.upper().lstrip('R') if header.group(2) else label}")
            current = []
        else:
            current.append(line)
    if any(x.strip() for x in current):
        reviews.append((current_name, current))
    points = []
    for name, lines in reviews:
        items: list[str] = []
        has_items = any(ITEM.match(line) for line in lines)
        if has_items:
            for line in lines:
                if ITEM.match(line):
                    items.append(ITEM.sub("", line, count=1).strip())
                elif line.strip() and items:
                    items[-1] += " " + line.strip()
                elif line.strip():
                    items.append(line.strip())               # text before the first item (summary)
        else:
            paragraph: list[str] = []
            for line in lines + [""]:
                if line.strip():
                    paragraph.append(line.strip())
                elif paragraph:
                    items.append(" ".join(paragraph))
                    paragraph = []
        for number, item in enumerate(items, 1):
            points.append({"reviewer": name, "number": number, "text": item})
    return points


def _tex_escape(text: str) -> str:
    return re.sub(r"([&%$#_{}])", r"\\\1", text).replace("~", "\\textasciitilde{}").replace("^", "\\^{}")


def response_letter(points: list[dict], title: str, fmt: str = "md") -> str:
    if fmt == "tex":
        lines = ["\\documentclass[11pt]{article}", "\\usepackage[margin=2.5cm]{geometry}", "\\usepackage{xcolor}",
                 "\\newenvironment{point}{\\par\\noindent\\itshape}{\\par}", "\\begin{document}",
                 f"\\section*{{Response to the reviewers: {_tex_escape(title)}}}",
                 "We thank the reviewers for their comments. Each point is quoted, followed by our response and the "
                 "changes made in the manuscript.", ""]
        reviewer = None
        for point in points:
            if point["reviewer"] != reviewer:
                reviewer = point["reviewer"]
                lines.append(f"\\subsection*{{{_tex_escape(reviewer)}}}")
            lines += [f"\\paragraph{{Point {point['number']}.}}",
                      "\\begin{point}" + _tex_escape(point["text"]) + "\\end{point}",
                      "\\noindent\\textbf{Response.} \\textcolor{blue}{}", "",
                      "\\noindent\\textbf{Changes in the manuscript.} \\textcolor{blue}{}", ""]
        lines.append("\\end{document}")
        return "\n".join(lines) + "\n"
    lines = [f"# Response to the reviewers: {title}", "",
             "We thank the reviewers for their comments. Each point is quoted, followed by our response and the "
             "changes made in the manuscript.", ""]
    reviewer = None
    for point in points:
        if point["reviewer"] != reviewer:
            reviewer = point["reviewer"]
            lines += [f"## {reviewer}", ""]
        quoted = "\n".join("> " + line for line in point["text"].splitlines())
        lines += [f"### Point {point['number']}", quoted, "", "**Response.** ", "",
                  "**Changes in the manuscript.** ", ""]
    return "\n".join(lines)
