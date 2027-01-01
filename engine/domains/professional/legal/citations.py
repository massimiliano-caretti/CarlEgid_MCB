"""
Legal citations: recognised in a text, normalised, and checked against what the tools returned.

The Legal agent cites ONLY provisions a tool retrieved (an act read from Normattiva / EUR-Lex or a local file, a
checklist, a template, the deadline calculator). unsupported_citations(report, tool_outputs) is the claim check of
its runs (DomainAgent.report_check, used by the delegation acceptance check): every "art. N <act>" and every court
decision ("Cass. n. 1234/2020") of the final report must appear in the outputs of the run's tools; the ones that do
not are problems, and the run gets one retry to retrieve them or drop them.

Normal form: "<act>#<article>", with acts as
  cc / cpc / cp / cpp / cost                        the codes and the Constitution
  l:1998:431, dlgs:2005:206, dl:2014:132, dpr:..    national acts: kind, year, number
  eu:2016:679                                       EU regulations / directives (year, number)
An article supported by the outputs: the same normal form, or the same act named anywhere in the outputs plus the
same article number (a local file shows "Art. 2" under its own title). An article without a recognisable act is not
checked (it cannot be compared). The patterns are user-facing data in Italian and English (what a text writes).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LATIN = ("bis|ter|quater|quinquies|sexies|septies|octies|novies|nonies|decies|undecies|duodecies|terdecies|"
         "quaterdecies|quinquiesdecies|sexiesdecies|septiesdecies|duodevicies|undevicies|vicies")
_NUMBER = rf"\d+(?:\s*[-‑]?\s*(?:{LATIN})\b)?"
ARTICLE = re.compile(rf"\b(?:artt?\.|articol[oi]|articles?|art)\s*({_NUMBER}(?:\s*(?:,|e|ed|and|-)\s*{_NUMBER})*)",
                     re.IGNORECASE)
MONTHS = ("gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre|"
          "january|february|march|april|may|june|july|august|september|october|november|december")
_KINDS = (
    (r"d\.\s?lgs\.?|d\.\s?leg(?:islativo)?\.?|decreto legislativo|dlgs|legislative decree", "dlgs"),
    (r"d\.\s?l\.|decreto[- ]legge|law decree", "dl"),
    (r"d\.\s?p\.\s?r\.|decreto del presidente della repubblica|dpr", "dpr"),
    (r"r\.\s?d\.|regio decreto", "rd"),
    (r"d\.\s?m\.|decreto ministeriale", "dm"),
    (r"l\.|legge|law", "l"),
)
NATIONAL = re.compile(
    r"(?<![\w.])(" + "|".join(p for p, _ in _KINDS) + r")\s*"
    rf"(?:(?:del\s+|of\s+)?\d{{1,2}}\s+(?:{MONTHS})\s+(\d{{4}}),?\s*)?"
    r"(?:n(?:\.|um\.|umero|o\.)?\s*)?(\d{1,4})\s*(?:/\s*|del\s+|of\s+|,\s*)?(\d{4})?", re.IGNORECASE)
EU = re.compile(r"\b(?:gdpr|rgpd|(?:reg(?:olamento|ulation)?\.?|dir(?:ettiva|ective)?\.?)\s*\(?(?:ue|ce|eu|ec)\)?"
                r"\s*(?:n\.\s*)?(\d{4})/(\d{1,4}))", re.IGNORECASE)
CODES = (
    (re.compile(r"c\.\s?p\.\s?c\.|cod(?:ice)?\.?\s*(?:di\s+)?proc(?:edura)?\.?\s*civ(?:ile)?\.?|"
                r"code of civil procedure", re.IGNORECASE), "cpc"),
    (re.compile(r"c\.\s?p\.\s?p\.|cod(?:ice)?\.?\s*(?:di\s+)?proc(?:edura)?\.?\s*pen(?:ale)?\.?|"
                r"code of criminal procedure", re.IGNORECASE), "cpp"),
    (re.compile(r"(?<![\w.])c\.\s?c\.|cod(?:ice)?\.?\s*civ(?:ile)?\b\.?|civil code", re.IGNORECASE), "cc"),
    (re.compile(r"(?<![\w.])c\.\s?p\.(?!\s?[cp]\.)|codice penale|criminal code|penal code", re.IGNORECASE), "cp"),
    (re.compile(r"\bcost(?:ituzione|\.)|\bconstitution\b", re.IGNORECASE), "cost"),
    (re.compile(r"cod(?:ice)?\.?\s*(?:del\s+)?cons(?:umo)?\b\.?|consumer code", re.IGNORECASE), "dlgs:2005:206"),
    (re.compile(r"codice (?:della |in materia di protezione dei dati )?privacy|privacy code|codice in materia di "
                r"protezione dei dati personali", re.IGNORECASE), "dlgs:2003:196"),
    (re.compile(r"statuto dei lavoratori|workers' statute", re.IGNORECASE), "l:1970:300"),
)
CASE = re.compile(r"\b(?:cass(?:azione)?\.?|corte di cassazione|court of cassation|corte cost(?:ituzionale|\.)|"
                  r"cons(?:iglio)?\.? (?:di )?stato)[^\n]{0,60}?\b(?:n\.|num\.|no\.|sent(?:enza)?\.?\s*n\.?)\s*"
                  r"(\d{1,6})\s*(?:/|del\s+|of\s+)\s*(\d{4})", re.IGNORECASE)
WINDOW_AFTER, WINDOW_BEFORE = 70, 40
MAX_LISTED = 5


@dataclass(frozen=True)
class Citation:
    act: str
    article: str

    @property
    def key(self) -> str:
        return f"{self.act}#{self.article}"

    def label(self) -> str:
        return f"art. {self.article} {act_label(self.act)}"


def act_label(act: str) -> str:
    named = {"cc": "c.c.", "cpc": "c.p.c.", "cp": "c.p.", "cpp": "c.p.p.", "cost": "Cost.",
             "dlgs:2005:206": "D.Lgs. 206/2005 (Codice del consumo)", "eu:2016:679": "Reg. (UE) 2016/679 (GDPR)"}
    if act in named:
        return named[act]
    kind, year, number = (act.split(":") + ["", "", ""])[:3]
    prefix = {"l": "L.", "dlgs": "D.Lgs.", "dl": "D.L.", "dpr": "D.P.R.", "rd": "R.D.", "dm": "D.M.",
              "eu": "EU act"}.get(kind, kind)
    return f"{prefix} {number}/{year}"


def article_key(raw: str) -> str:
    """'2 bis' / '2-bis' / '2bis' -> '2-bis'."""
    found = re.fullmatch(rf"\s*(\d+)\s*[-‑]?\s*({LATIN})?\s*", raw, re.IGNORECASE)
    if not found:
        return raw.strip().lower()
    return found.group(1) + (f"-{found.group(2).lower()}" if found.group(2) else "")


def _national(match: re.Match) -> str:
    kind_text, dated_year, number, year = match.groups()
    year = year or dated_year
    if not year:
        return ""
    kind = next(k for p, k in _KINDS if re.fullmatch(p, kind_text.strip(), re.IGNORECASE))
    return f"{kind}:{year}:{int(number)}"


def acts_in(text: str) -> list[tuple[int, int, str]]:
    """Every act named in the text: (start, end, normal form), in order."""
    found: list[tuple[int, int, str]] = []
    for pattern, act in CODES:
        found += [(m.start(), m.end(), act) for m in pattern.finditer(text)]
    for match in EU.finditer(text):
        act = "eu:2016:679" if match.group(1) is None else f"eu:{match.group(1)}:{int(match.group(2))}"
        found.append((match.start(), match.end(), act))
    for match in NATIONAL.finditer(text):
        act = _national(match)
        if act:
            found.append((match.start(), match.end(), act))
    found.sort()
    kept: list[tuple[int, int, str]] = []
    for item in found:                                   # overlapping matches: the first (longest at that point)
        if kept and item[0] < kept[-1][1]:
            continue
        kept.append(item)
    return kept


def _articles(raw: str) -> list[str]:
    return [article_key(part) for part in re.findall(_NUMBER, raw, re.IGNORECASE)]


def extract(text: str) -> list[Citation]:
    """The citations "art. N <act>" / "<act>, art. N" of a text (articles with an act only), without duplicates."""
    text = str(text or "")
    acts = acts_in(text)
    found: dict[str, Citation] = {}
    for match in ARTICLE.finditer(text):
        after = [a for a in acts if match.end() <= a[0] <= match.end() + WINDOW_AFTER]
        nxt = ARTICLE.search(text, match.end())
        if nxt is not None:
            after = [a for a in after if a[0] < nxt.start()]
        if after:
            act = after[0][2]
        else:
            before = [a for a in acts if match.start() - WINDOW_BEFORE <= a[1] <= match.start()]
            if not before:
                continue
            act = before[-1][2]
        for article in _articles(match.group(1)):
            citation = Citation(act, article)
            found.setdefault(citation.key, citation)
    return list(found.values())


def cases(text: str) -> list[str]:
    """Court decisions cited: 'n/year' normal forms."""
    return sorted({f"{int(m.group(1))}/{m.group(2)}" for m in CASE.finditer(str(text or ""))})


def unsupported_citations(report: str, outputs: list[str]) -> list[str]:
    """The citations of the report that no tool output contains (labels; [] = all supported)."""
    evidence = "\n".join(str(o or "") for o in outputs)
    keys = {c.key for c in extract(evidence)}
    acts = {a[2] for a in acts_in(evidence)}
    bare = {article for match in ARTICLE.finditer(evidence) for article in _articles(match.group(1))}
    missing = [c.label() for c in extract(report)
               if c.key not in keys and not (c.act in acts and c.article in bare)]
    decisions = set(cases(evidence))
    missing += [f"decision n. {case}" for case in cases(report) if case not in decisions
                and not re.search(rf"\b{re.escape(case.split('/')[0])}\b", evidence)]
    return missing


def report_problems(report: str, outputs: list[str]) -> list[str]:
    """The acceptance problem of a Legal run whose report cites what no tool returned ([] = none)."""
    missing = unsupported_citations(report, outputs)
    if not missing:
        return []
    listed = ", ".join(missing[:MAX_LISTED]) + (f" and {len(missing) - MAX_LISTED} more" if len(missing) > MAX_LISTED
                                                else "")
    return [f"the report cites provisions or decisions that no tool returned ({listed}): retrieve them with "
            "legal_source (or a public source for case law) or remove them; cite only what a tool returned"]
