"""
Venues: the formatting rules of the usual targets, checked on the facts measured by engine/domains/science/academic/latex.py, their
LaTeX skeletons, and the deadlines of a submission.

The rules are the stable ones of each template (class, paper size, required front matter, fonts, figure resolution);
the limits that change with every call (pages, words of the abstract, anonymous or not) come from the call and are
given by the user / the model as arguments: check() never invents them. Severity: ERROR (the venue refuses it),
WARNING (often refused or asked to fix), INFO.

Deadlines: a date and time in a time zone (AoE = Anywhere on Earth = UTC-12, the usual one of the calls) converted to
UTC and to the local time of this computer, days left counted from today, and an .ics calendar (with alarms one week
and one day before) that any calendar program imports. WikiCFP's search page can be read for the dates of a call
(declared online use); its dates are always to be checked on the venue's own page.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from engine.domains.science.academic import latex


@dataclass(frozen=True)
class Venue:
    key: str
    label: str
    document_class: str                       # "" = any class
    paper: str = ""                           # "a4" | "letter" | "" (either)
    min_dpi: int = 300                        # raster figures below this are flagged
    no_type3: bool = False                    # Type 3 (bitmap) fonts refused (IEEE PDF eXpress)
    forbidden_options: tuple[str, ...] = ()   # class options the venue refuses
    required: tuple[tuple[str, str, str], ...] = ()   # (regex on the source, severity, message when missing)
    notes: tuple[str, ...] = ()
    install: dict = field(default_factory=dict)       # how to get the class, per OS


TEXLIVE_PUBLISHERS = {"linux": "sudo apt install texlive-publishers", "windows": "MiKTeX installs the class on first "
                      "use (or: mpm --install=<package>)", "macos": "sudo tlmgr install <package>   (MacTeX)"}

VENUES: dict[str, Venue] = {venue.key: venue for venue in (
    Venue("ceurart", "CEUR-WS (ceurart)", "ceurart", paper="a4", forbidden_options=("twocolumn",),
          required=((r"\\copyrightclause\s*\{[^}]*Creative\s+Commons\s+License\s+Attribution\s+4\.0", "ERROR",
                     "the CC BY 4.0 \\copyrightclause of CEUR-WS"),
                    (r"\\conference\s*\{", "ERROR", "the \\conference{...} line (event, dates, place)"),
                    (r"\\begin\{keywords\}", "WARNING", "the keywords environment (\\sep between keywords)"),
                    (r"Declaration on Generative AI", "ERROR",
                     "the 'Declaration on Generative AI' section (CEUR-WS policy since January 2025, "
                     "https://ceur-ws.org/GenAI/Policy.html)")),
          notes=("one column only: twocolumn is not accepted by CEUR-WS",
                 "acknowledgments in the 'acknowledgments' environment, not an unnumbered section"),
          install={"linux": "sudo apt install texlive-publishers   (or: tlmgr install ceurart)",
                   "windows": "MiKTeX installs ceurart on first use (or: mpm --install=ceurart)",
                   "macos": "sudo tlmgr install ceurart"}),
    Venue("ieee", "IEEE conference (IEEEtran)", "IEEEtran", paper="letter", no_type3=True,
          required=((r"\\begin\{abstract\}", "ERROR", "the abstract"),
                    (r"\\begin\{IEEEkeywords\}", "WARNING", "the IEEEkeywords environment")),
          notes=("check the final PDF with IEEE PDF eXpress when the conference asks for it",
                 "all fonts embedded, no Type 3 fonts", "figures: 300 dpi for photos, 600 dpi for line art"),
          install={**TEXLIVE_PUBLISHERS, "macos": "sudo tlmgr install ieeetran"}),
    Venue("acm", "ACM (acmart)", "acmart", paper="letter",
          required=((r"\\begin\{abstract\}", "ERROR", "the abstract"),
                    (r"\\ccsdesc|\\begin\{CCSXML\}", "ERROR", "the ACM CCS concepts (\\ccsdesc)"),
                    (r"\\keywords\s*\{", "WARNING", "\\keywords{...}")),
          notes=("review copies: \\documentclass[sigconf,review,anonymous]{acmart}",
                 "the rights block (\\setcopyright, \\acmDOI...) comes from the ACM form after acceptance"),
          install={**TEXLIVE_PUBLISHERS, "macos": "sudo tlmgr install acmart"}),
    Venue("lncs", "Springer LNCS (llncs)", "llncs",
          required=((r"\\begin\{abstract\}", "ERROR", "the abstract"),
                    (r"\\institute\s*\{", "WARNING", "\\institute{...} (affiliations)"),
                    (r"\\keywords\s*\{", "WARNING", "\\keywords{...} inside the abstract")),
          notes=("bibliography style splncs04", "page limits of LNCS calls usually count the references: check the "
                 "call"),
          install={"linux": "download llncs from https://www.springer.com/gp/computer-science/lncs/conference-"
                            "proceedings-guidelines (or: tlmgr install llncs)",
                   "windows": "MiKTeX installs llncs on first use (or: mpm --install=llncs)",
                   "macos": "sudo tlmgr install llncs"}),
    Venue("elsevier", "Elsevier journal (elsarticle)", "elsarticle",
          required=((r"\\begin\{frontmatter\}", "ERROR", "the frontmatter environment"),
                    (r"\\begin\{abstract\}", "ERROR", "the abstract"),
                    (r"\\begin\{keyword\}", "WARNING", "the keyword environment"),
                    (r"\\journal\s*\{", "WARNING", "\\journal{...}")),
          notes=("highlights go in a separate file (3-5 bullet points) when the journal asks for them",),
          install={**TEXLIVE_PUBLISHERS, "macos": "sudo tlmgr install elsarticle"}),
    Venue("arxiv", "arXiv", "",
          notes=("arXiv compiles the sources: include the .bbl (it does not run biber; bibtex output must match "
                 "its TeX Live)", "\\pdfoutput=1 in the first 5 lines when the paper is built with pdflatex",
                 "no absolute paths, no spaces in file names; file names are case-sensitive")),
)}

CLASS_PACKAGES = {"ceurart": "ceurart", "IEEEtran": "ieeetran", "acmart": "acmart", "llncs": "llncs",
                  "elsarticle": "elsarticle"}


def venue(key: str) -> Venue:
    found = VENUES.get(str(key or "").lower())
    if found is None:
        raise ValueError(f"unknown venue {key!r}: one of {', '.join(VENUES)}")
    return found


ANONYMITY_PATTERNS = (
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "an e-mail address"),
    (re.compile(r"\bour (?:previous|prior|earlier) (?:work|paper|study)\b", re.I), "'our previous work'"),
    (re.compile(r"\b(?:acknowledg(?:e)?ments?|ringraziamenti)\b", re.I), "an acknowledgements section"),
    (re.compile(r"\b(?:github\.com|gitlab\.com)/(?!anonymous)[\w-]+", re.I), "a personal code repository URL"),
)


def check(venue_key: str, project: latex.Project, facts: dict | None, *, page_limit: int = 0,
          count_references: bool = True, abstract_words: int = 0, anonymous: bool = False,
          author_names: list[str] | None = None) -> list[tuple[str, str]]:
    """[(severity, finding)] of the paper against the venue and the call's limits."""
    rules = venue(venue_key)
    findings: list[tuple[str, str]] = []
    cls, options = latex.document_class(project)
    if rules.document_class and cls != rules.document_class:
        findings.append(("ERROR", f"document class is {cls or 'missing'}, the venue uses {rules.document_class}"))
    for option in rules.forbidden_options:
        if option in options:
            findings.append(("ERROR", f"class option '{option}' is not accepted by {rules.label}"))
    for pattern, severity, message in rules.required:
        if not re.search(pattern, project.text, re.DOTALL):
            findings.append((severity, f"missing: {message}"))
    if abstract_words:
        words = len(latex.plain_words(latex.abstract_text(project)))
        if words > abstract_words:
            findings.append(("ERROR", f"abstract has {words} words, the limit is {abstract_words}"))
    if rules.key == "arxiv":
        head = "\n".join(line for _, _, line in project.lines[:5])
        if "\\pdfoutput=1" not in head.replace(" ", ""):
            findings.append(("INFO", "\\pdfoutput=1 is not in the first 5 lines (needed if arXiv builds it with "
                                     "pdflatex)"))
        if latex.bib_files(project) and not project.main.with_suffix(".bbl").is_file():
            findings.append(("WARNING", f"no {project.main.with_suffix('.bbl').name} next to the paper: arXiv needs "
                                        "the .bbl uploaded"))
    if anonymous:
        findings += _anonymity(project, facts, author_names or [], rules)
    if facts:
        findings += _pdf_findings(rules, facts, page_limit, count_references)
    return findings


def _anonymity(project: latex.Project, facts: dict | None, author_names: list[str], rules: Venue) -> list:
    findings = []
    cls, options = latex.document_class(project)
    if rules.key == "acm" and "anonymous" not in options:
        findings.append(("ERROR", "acmart without the 'anonymous' option: the authors are printed"))
    author_block = " ".join(re.findall(r"\\(?:author|address|affiliation|institute|email)\s*(?:\[[^\]]*\])?\s*\{"
                                       r"([^}]*)\}", project.text))
    if author_block and not re.search(r"anonym", author_block, re.I) and rules.key != "acm":
        findings.append(("ERROR", f"the author block names people / places: {author_block[:120]!r}"))
    text = " ".join(facts["page_texts"]) if facts else project.text
    for pattern, what in ANONYMITY_PATTERNS:
        match = pattern.search(text)
        if match:
            findings.append(("WARNING", f"anonymity: {what} found ({match.group(0)[:60]!r})"))
    for name in author_names:
        if name and re.search(r"\b" + re.escape(name) + r"\b", text, re.I):
            findings.append(("ERROR", f"anonymity: the author name {name!r} appears in the text"))
    if facts and facts.get("author_metadata") and not re.search(r"anonym", facts["author_metadata"], re.I):
        findings.append(("ERROR", f"anonymity: the PDF metadata names the author {facts['author_metadata']!r}"))
    return findings


def _pdf_findings(rules: Venue, facts: dict, page_limit: int, count_references: bool) -> list:
    findings = []
    pages = facts["pages"]
    if page_limit:
        start = latex.references_page(facts["page_texts"])
        counted = pages if count_references or start is None else start
        how = "including the references" if count_references or start is None else \
            f"up to page {start}, where the references start"
        if counted > page_limit:
            findings.append(("ERROR", f"{counted} pages {how}: the limit is {page_limit}"))
        else:
            findings.append(("INFO", f"{counted} pages {how} (limit {page_limit})"))
    for size in facts["sizes"]:
        name = latex.paper_name(size)
        if rules.paper and name != rules.paper:
            findings.append(("ERROR", f"paper size {name}, the venue uses {rules.paper}"))
    not_embedded = [f["name"] for f in facts["fonts"] if not f["embedded"]]
    if not_embedded:
        findings.append(("ERROR", f"fonts not embedded: {', '.join(not_embedded[:8])}"))
    type3 = [f["name"] for f in facts["fonts"] if "Type 3" in f["type"]]
    if type3:
        findings.append(("ERROR" if rules.no_type3 else "WARNING",
                         f"Type 3 (bitmap) fonts: {', '.join(type3[:8])} (usually from a figure or from \\usepackage"
                         "{times} without the T1 Type 1 fonts)"))
    if facts["images"] is None:
        findings.append(("INFO", "image resolution not checked: poppler's pdfimages is not installed"))
    else:
        low = [i for i in facts["images"] if min(i["x_ppi"], i["y_ppi"]) < rules.min_dpi]
        for image in low[:10]:
            findings.append(("WARNING", f"page {image['page']}: an image at {min(image['x_ppi'], image['y_ppi'])} ppi "
                                        f"({image['width']}x{image['height']} px) is under {rules.min_dpi} dpi"))
    return findings


# --------------------------------------------------------------------------- #
# Skeletons
# --------------------------------------------------------------------------- #

def template(venue_key: str, title: str = "Title of the paper", anonymous: bool = False) -> str:
    """A minimal main.tex for the venue (no reference is invented: refs.bib starts empty)."""
    rules = venue(venue_key)
    author = "Anonymous Author(s)" if anonymous else "First Author"
    body = ("\\section{Introduction}\n\n\\section{Related Work}\n\n\\section{Method}\n\n\\section{Experiments}\n\n"
            "\\section{Conclusion}\n")
    if rules.key == "ceurart":
        return ("\\documentclass{ceurart}\n\\sloppy\n\\begin{document}\n\\copyrightyear{" + str(date.today().year)
                + "}\n\\copyrightclause{Copyright for this paper by its authors.\n  Use permitted under Creative "
                "Commons License Attribution 4.0\n  International (CC BY 4.0).}\n\\conference{Workshop name, Month "
                "DD--DD, YYYY, City, Country}\n\\title{" + title + "}\n\\author[1]{" + author + "}[email=,]\n"
                "\\address[1]{Affiliation}\n\\begin{abstract}\n\\end{abstract}\n\\begin{keywords}\n  keyword \\sep\n"
                "  keyword\n\\end{keywords}\n\\maketitle\n\n" + body + "\n\\begin{acknowledgments}\n"
                "\\end{acknowledgments}\n\n\\section*{Declaration on Generative AI}\n  The author(s) have not "
                "employed any Generative AI tools.\n\n\\bibliography{refs}\n\\end{document}\n")
    if rules.key == "ieee":
        return ("\\documentclass[conference]{IEEEtran}\n\\usepackage{cite}\n\\usepackage{amsmath,amssymb}\n"
                "\\usepackage{graphicx}\n\\begin{document}\n\\title{" + title + "}\n\\author{\\IEEEauthorblockN{"
                + author + "}\n\\IEEEauthorblockA{Affiliation}}\n\\maketitle\n\\begin{abstract}\n\\end{abstract}\n"
                "\\begin{IEEEkeywords}\nkeyword, keyword\n\\end{IEEEkeywords}\n\n" + body
                + "\n\\bibliographystyle{IEEEtran}\n\\bibliography{refs}\n\\end{document}\n")
    if rules.key == "acm":
        options = "sigconf,review,anonymous" if anonymous else "sigconf"
        return ("\\documentclass[" + options + "]{acmart}\n\\begin{document}\n\\title{" + title + "}\n\\author{"
                + author + "}\n\\affiliation{\\institution{Institution}\\city{City}\\country{Country}}\n"
                "\\begin{abstract}\n\\end{abstract}\n\\ccsdesc[500]{Computing methodologies}\n\\keywords{keyword, "
                "keyword}\n\\maketitle\n\n" + body + "\n\\bibliographystyle{ACM-Reference-Format}\n"
                "\\bibliography{refs}\n\\end{document}\n")
    if rules.key == "lncs":
        return ("\\documentclass[runningheads]{llncs}\n\\usepackage{graphicx}\n\\begin{document}\n\\title{" + title
                + "}\n\\author{" + author + "\\inst{1}}\n\\authorrunning{" + author + "}\n\\institute{"
                + ("Anonymous Institution" if anonymous else "Affiliation") + "}\n\\maketitle\n\\begin{abstract}\n\n"
                "\\keywords{keyword \\and keyword}\n\\end{abstract}\n\n" + body
                + "\n\\bibliographystyle{splncs04}\n\\bibliography{refs}\n\\end{document}\n")
    if rules.key == "elsevier":
        return ("\\documentclass[preprint,12pt]{elsarticle}\n\\journal{Journal name}\n\\begin{document}\n"
                "\\begin{frontmatter}\n\\title{" + title + "}\n\\author[a]{" + author + "}\n\\affiliation[a]{"
                "organization={Institution},city={City},country={Country}}\n\\begin{abstract}\n\\end{abstract}\n"
                "\\begin{keyword}\nkeyword \\sep keyword\n\\end{keyword}\n\\end{frontmatter}\n\n" + body
                + "\n\\bibliographystyle{elsarticle-num}\n\\bibliography{refs}\n\\end{document}\n")
    return ("\\pdfoutput=1\n\\documentclass[11pt]{article}\n\\usepackage[utf8]{inputenc}\n\\usepackage{amsmath,amssymb}"
            "\n\\usepackage{graphicx}\n\\usepackage{hyperref}\n\\title{" + title + "}\n\\author{" + author + "}\n"
            "\\begin{document}\n\\maketitle\n\\begin{abstract}\n\\end{abstract}\n\n" + body
            + "\n\\bibliographystyle{plain}\n\\bibliography{refs}\n\\end{document}\n")


# --------------------------------------------------------------------------- #
# Deadlines
# --------------------------------------------------------------------------- #

ZONES = {"aoe": -12.0, "utc": 0.0, "gmt": 0.0, "pst": -8.0, "pdt": -7.0, "est": -5.0, "edt": -4.0, "cet": 1.0,
         "cest": 2.0, "bst": 1.0, "jst": 9.0, "kst": 9.0, "ist": 5.5, "aest": 10.0}


def zone_offset(name: str) -> float:
    text = str(name or "AoE").strip().lower()
    if text in ZONES:
        return ZONES[text]
    match = re.fullmatch(r"(?:utc|gmt)?\s*([+-])\s*(\d{1,2})(?::?(\d\d))?", text)
    if match:
        hours = int(match.group(2)) + int(match.group(3) or 0) / 60
        return hours if match.group(1) == "+" else -hours
    raise ValueError(f"unknown time zone {name!r}: AoE, UTC, UTC+2, CET, PST...")


def deadline(day: str, time_of_day: str = "23:59", zone: str = "AoE", today: date | None = None) -> dict:
    """{"utc", "local", "days_left", "zone"}: one deadline converted (local = this computer's time zone)."""
    moment = datetime.strptime(f"{day.strip()} {time_of_day.strip() or '23:59'}", "%Y-%m-%d %H:%M")
    offset = zone_offset(zone)
    aware = moment.replace(tzinfo=timezone(timedelta(hours=offset)))
    utc = aware.astimezone(timezone.utc)
    local = aware.astimezone()
    today = today or date.today()
    return {"utc": utc, "local": local, "days_left": (local.date() - today).days,
            "zone": f"{zone} (UTC{offset:+g})"}


def _ics_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def ics(events: list[dict], stamp: datetime | None = None) -> str:
    """events: [{"title", "utc" (aware datetime), "description"}] -> an .ics calendar with two alarms each."""
    stamp = (stamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//academic deadlines//EN", "CALSCALE:GREGORIAN"]
    for number, event in enumerate(events, 1):
        moment = event["utc"].astimezone(timezone.utc)
        uid = re.sub(r"[^\w-]", "", f"{moment:%Y%m%dT%H%M}-{number}-{event['title']}")[:60]
        lines += ["BEGIN:VEVENT", f"UID:{uid}@carlegid", f"DTSTAMP:{stamp:%Y%m%dT%H%M%SZ}",
                  f"DTSTART:{moment:%Y%m%dT%H%M%SZ}", f"DTEND:{moment:%Y%m%dT%H%M%SZ}",
                  f"SUMMARY:{_ics_text(event['title'])}"]
        if event.get("description"):
            lines.append(f"DESCRIPTION:{_ics_text(event['description'])}")
        for before in ("-P7D", "-P1D"):
            lines += ["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_text(event['title'])}",
                      f"TRIGGER:{before}", "END:VALARM"]
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


WIKICFP_SEARCH = "http://www.wikicfp.com/cfp/servlet/tool.search"
_ROW = re.compile(r'<a href="(/cfp/servlet/event\.showcfp\?eventid=\d+[^"]*)">([^<]+)</a></td>\s*'
                  r'<td[^>]*colspan="3"[^>]*>([^<]*)</td>\s*</tr>\s*<tr[^>]*>\s*<td[^>]*>([^<]*)</td>\s*'
                  r'<td[^>]*>([^<]*)</td>\s*<td[^>]*>([^<]*)</td>', re.IGNORECASE)


def parse_wikicfp(page: str) -> list[dict]:
    """The calls of a WikiCFP search page: acronym, name, when, where, deadline, link."""
    calls = []
    for link, acronym, name, when, where, due in _ROW.findall(page):
        calls.append({"acronym": html.unescape(acronym).strip(), "name": html.unescape(name).strip(),
                      "when": html.unescape(when).strip(), "where": html.unescape(where).strip(),
                      "deadline": html.unescape(due).strip(),
                      "url": "http://www.wikicfp.com" + html.unescape(link)})
    return calls


CHECKLIST = (
    "the call read again: page limit (with or without references), anonymity, template version, supplementary "
    "material rules",
    "every citation verified (no NOT FOUND, no RETRACTED) and the .bib cleaned",
    "the claim check passed: every number traced to a table, a log or a data file",
    "LaTeX: no undefined references or citations, no overfull box over 1 pt, no TODO left",
    "the PDF: fonts embedded, no Type 3 fonts if the venue refuses them, figures at 300 dpi or more, the paper size "
    "of the venue",
    "the abstract within its word limit and the same text as on the submission form",
    "authors, affiliations and ORCID iDs as on the submission system (or anonymised for double-blind review)",
    "the figure / table scripts and the data kept next to the paper (reproducibility)",
    "the overlap with your own earlier papers checked (self-plagiarism rules of the venue)",
    "conflicts of interest, ethics, data / code availability and generative-AI statements as the venue asks",
)
