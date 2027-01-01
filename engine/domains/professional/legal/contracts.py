"""
Contract review against a checklist per contract type, and the unfair-terms scan of consumer contracts.

review(text, contract_type) looks for every element the type should contain (the patterns below match the usual
Italian and English wording) and reports, for each one, found / MISSING with the line where it was found and the
provision it comes from; then the clauses that are presumed unfair in a consumer contract (art. 33 c. 2 Codice del
consumo) or that need a specific written approval in standard terms (art. 1341 c. 2 c.c.); then the figures the law
bounds (residential lease: duration, deposit). It is a deterministic text check: "missing" means the usual wording
was not found, not that the contract is void; the agent reads the clause before concluding.

Types: rent_4_4 (L. 431/1998 art. 2 c. 1), rent_3_2 (agreed rent, art. 2 c. 3), rent_transitional (art. 5 c. 1),
rent_students (art. 5 c. 2), employment, purchase, services, consumer (any business-to-consumer contract).
The checklist texts are data in Italian and English (the words contracts are written with).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

RENT_TYPES = ("rent_4_4", "rent_3_2", "rent_transitional", "rent_students")
TYPES = RENT_TYPES + ("employment", "purchase", "services", "consumer")
MAX_EXCERPT = 160

# (id, element, pattern, provision)
_RENT_COMMON = (
    ("parties", "landlord and tenant identified", r"locator[ei]|conduttor[ei]|landlord|tenant", ""),
    ("property", "property and cadastral data", r"dati catastali|foglio\s*\d|particella|subaltern|cadastr",
     "art. 1 c. 4 L. 431/1998 (written form)"),
    ("use", "residential use", r"uso abitativ|ad uso di abitazione|abitazione principale|residential use", ""),
    ("duration", "duration of the lease", r"durata|duration|term of the lease", "art. 2 L. 431/1998"),
    ("rent", "rent amount", r"canone|rent\b|monthly rent", "art. 13 L. 431/1998"),
    ("payment", "payment terms", r"pagament|payable|payment|da versare|entro il giorno", ""),
    ("deposit", "security deposit (max three months, with legal interest)", r"deposito cauzional|cauzione|deposit",
     "art. 11 L. 392/1978"),
    ("expenses", "service charges", r"oneri accessori|spese condominiali|service charges", "art. 9 L. 392/1978"),
    ("energy", "energy performance certificate (APE)", r"attestato di prestazione energetica|\bAPE\b|"
     r"energy performance", "art. 6 D.Lgs. 192/2005"),
    ("registration", "registration with the tax office", r"registrazion|registered|agenzia delle entrate",
     "art. 1 c. 346 L. 311/2004"),
    ("termination", "notice of termination / renewal", r"disdett|rinnov|recesso|withdraw|renewal",
     "art. 3 L. 431/1998"),
)
CHECKLISTS: dict[str, tuple] = {
    "rent_4_4": _RENT_COMMON + (
        ("free_rent", "free-market lease 4 + 4 years", r"quattro anni|4\s*\+\s*4|4 anni|four years",
         "art. 2 c. 1 L. 431/1998"),),
    "rent_3_2": _RENT_COMMON + (
        ("agreed_rent", "agreed-rent lease 3 + 2 years", r"tre anni|3\s*\+\s*2|3 anni|three years",
         "art. 2 c. 3 L. 431/1998"),
        ("local_agreement", "local agreement (accordo territoriale) applied", r"accord[oi] territorial|"
         r"local agreement", "art. 2 c. 3 L. 431/1998"),),
    "rent_transitional": _RENT_COMMON + (
        ("transitional_need", "the transitional need stated", r"esigenz[ae] transitori|transitional need|"
         r"natura transitoria", "art. 5 c. 1 L. 431/1998"),),
    "rent_students": _RENT_COMMON + (
        ("students", "university students", r"student[ei]|universit", "art. 5 c. 2 L. 431/1998"),),
    "employment": (
        ("parties", "employer and employee identified", r"datore di lavoro|lavorat|employer|employee", ""),
        ("start", "start date", r"data di inizio|decorrenz|assunzion|start date|commencement", "D.Lgs. 152/1997"),
        ("place", "place of work", r"luogo di lavoro|sede di lavoro|place of work", "D.Lgs. 152/1997"),
        ("role", "job title, level and duties", r"mansion|qualifica|livello|inquadrament|job title|duties",
         "art. 2103 c.c."),
        ("agreement", "collective agreement (CCNL)", r"\bccnl\b|contratto collettivo|collective agreement",
         "D.Lgs. 152/1997"),
        ("pay", "pay and its items", r"retribuzion|stipendio|salary|wage", "art. 36 Cost."),
        ("hours", "working hours", r"orario di lavoro|working hours|tempo pieno|part[- ]time", "D.Lgs. 66/2003"),
        ("probation", "probation period", r"periodo di prova|probation", "art. 2096 c.c."),
        ("holidays", "paid holidays", r"\bferie\b|paid (?:holiday|leave)|annual leave", "art. 2109 c.c."),
        ("notice", "notice period", r"preavviso|notice period", "art. 2118 c.c."),
        ("term", "fixed term and its end date (if fixed-term)", r"tempo determinato|scadenza del contratto|"
         r"fixed[- ]term", "art. 19 D.Lgs. 81/2015"),
    ),
    "purchase": (
        ("parties", "seller and buyer identified", r"vendit|venditor|acquirent|compratore|seller|buyer", ""),
        ("object", "the goods described", r"oggetto|bene|descrizion|goods|item", "art. 1470 c.c."),
        ("price", "price", r"prezzo|corrispettivo|price", "art. 1470 c.c."),
        ("payment", "payment terms", r"pagament|payment", "art. 1498 c.c."),
        ("delivery", "delivery", r"consegn|delivery", "art. 1476 c.c."),
        ("warranty", "warranty against defects", r"garanzi|vizi|warrant|defect", "art. 1490 c.c."),
        ("deposit", "down payment (caparra) and its kind", r"caparra|acconto|down payment", "art. 1385 c.c."),
    ),
    "services": (
        ("parties", "client and provider identified", r"committent|appaltator|prestator|fornitor|client|provider|"
         r"contractor", ""),
        ("object", "the work or service and its specifications", r"oggetto|capitolat|specific|scope of work|"
         r"servizi", "art. 1655 c.c."),
        ("price", "price", r"prezzo|corrispettivo|compenso|fee|price", "art. 1657 c.c."),
        ("timing", "completion dates", r"termin[ei] di (?:consegna|ultimazione|esecuzione)|tempi|deadline|"
         r"completion", ""),
        ("acceptance", "inspection and acceptance", r"collaud|verific|accettazion|acceptance|inspection",
         "art. 1665 c.c."),
        ("defects", "defects and their reporting", r"vizi|difformit|defect", "art. 1667 c.c."),
        ("penalty", "penalty for delay", r"penale|penalt", "art. 1382 c.c."),
        ("subcontract", "subcontracting", r"subappalt|subcontract", "art. 1656 c.c."),
        ("withdrawal", "client's withdrawal", r"recesso|recedere|withdraw|terminat", "art. 1671 c.c."),
    ),
    "consumer": (
        ("trader", "trader identified", r"ragione sociale|partita iva|p\.\s?iva|sede legale|trader|vat number",
         "art. 49 D.Lgs. 206/2005"),
        ("price", "total price with taxes", r"prezzo|price|iva inclusa|including vat", "art. 49 D.Lgs. 206/2005"),
        ("withdrawal", "right of withdrawal (14 days for distance and off-premises contracts)",
         r"diritto di recesso|recesso|right of withdrawal|cooling[- ]off", "art. 52 D.Lgs. 206/2005"),
        ("warranty", "legal guarantee of conformity", r"garanzia legale|conformit|legal guarantee",
         "art. 128 D.Lgs. 206/2005"),
        ("complaints", "how to complain", r"reclam|complaint|assistenza clienti|customer service", ""),
    ),
}

# Clauses presumed unfair in consumer contracts (art. 33 c. 2 D.Lgs. 206/2005, letters) / art. 1341 c. 2 c.c.
UNFAIR = (
    ("liability", "excludes or limits the trader's liability", r"esclud\w* (?:ogni |qualsiasi )?responsabilit|"
     r"esonero da (?:ogni )?responsabilit|non risponde in alcun caso|not be liable|excludes? (?:all )?liability",
     "art. 33 c. 2 lett. a-b D.Lgs. 206/2005"),
    ("penalty", "penalty on the consumer (check that it is not manifestly excessive)", r"penale|penalt",
     "art. 33 c. 2 lett. f D.Lgs. 206/2005"),
    ("withdrawal", "the trader may withdraw at will", r"(?:facoltà|diritto) di recedere in qualsiasi momento|"
     r"recedere .{0,40}senza preavviso|may terminate at any time", "art. 33 c. 2 lett. g D.Lgs. 206/2005"),
    ("renewal", "tacit renewal (check the notice period to stop it)", r"tacit\w* rinnov|rinnov\w* tacit|"
     r"si rinnova automaticamente|automatically renew", "art. 33 c. 2 lett. i D.Lgs. 206/2005"),
    ("changes", "unilateral changes by the trader", r"modificar\w* unilateralmente|modifich\w* unilateral|"
     r"si riserva (?:il diritto |la facoltà )?di modificare|may change these terms", "art. 33 c. 2 lett. m "
     "D.Lgs. 206/2005"),
    ("forum", "court other than the consumer's home", r"foro competente|foro esclusivo|exclusive jurisdiction",
     "art. 33 c. 2 lett. u D.Lgs. 206/2005"),
    ("exceptions", "limits on raising objections", r"rinuncia a (?:sollevare|opporre) eccezion|solve et repete",
     "art. 33 c. 2 lett. t D.Lgs. 206/2005"),
    ("arbitration", "arbitration clause", r"clausola compromissoria|arbitrat", "art. 1341 c. 2 c.c."),
)
SPECIFIC_APPROVAL = re.compile(r"art(?:t)?\.?\s*1341 e 1342|approvazione specifica|specifically approve",
                               re.IGNORECASE)


@dataclass
class Review:
    contract_type: str
    found: list[dict] = field(default_factory=list)
    missing: list[dict] = field(default_factory=list)
    flagged: list[dict] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"contract_type": self.contract_type, "elements_found": self.found, "elements_missing": self.missing,
                "clauses_to_check": self.flagged, "figures": self.figures}


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in str(text or "").splitlines() if line.strip()]


def _first(lines: list[str], pattern: str) -> tuple[int, str] | None:
    compiled = re.compile(pattern, re.IGNORECASE)
    for number, line in enumerate(lines, 1):
        if compiled.search(line):
            return number, line[:MAX_EXCERPT]
    return None


_WORD_NUMBERS = {"uno": 1, "una": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6, "one": 1, "two": 2,
                 "three": 3, "four": 4, "five": 5, "six": 6}


def _count(raw: str) -> int:
    raw = raw.lower()
    return int(raw) if raw.isdigit() else _WORD_NUMBERS.get(raw, 0)


_N = r"(\d+|uno|una|due|tre|quattro|cinque|sei|one|two|three|four|five|six)"


def rent_figures(text: str, contract_type: str) -> list[dict]:
    """The figures of a residential lease checked against their legal bounds."""
    figures = []
    flat = " ".join(str(text or "").split())
    deposit = re.search(rf"(?:deposito cauzionale|cauzione|deposit)[^.]{{0,120}}?\b{_N}\s*(?:mensilit|mesi|months?)",
                        flat, re.IGNORECASE)
    if deposit:
        months = _count(deposit.group(1))
        figures.append({"figure": "deposit", "value": f"{months} months of rent", "limit": "at most 3 months",
                        "ok": months <= 3, "provision": "art. 11 L. 392/1978"})
    duration = re.search(rf"durata[^.]{{0,80}}?\b{_N}\s*(anni|mesi|years|months)", flat, re.IGNORECASE)
    if duration:
        amount = _count(duration.group(1))
        months = amount * 12 if duration.group(2).lower() in ("anni", "years") else amount
        bounds = {"rent_4_4": (48, None, "at least 4 years (+ 4 of renewal)", "art. 2 c. 1 L. 431/1998"),
                  "rent_3_2": (36, None, "at least 3 years (+ 2 of renewal)", "art. 2 c. 3 L. 431/1998"),
                  "rent_transitional": (1, 18, "from 1 to 18 months", "art. 5 c. 1 L. 431/1998"),
                  "rent_students": (6, 36, "from 6 to 36 months", "art. 5 c. 2 L. 431/1998")}.get(contract_type)
        if bounds:
            low, high, limit, provision = bounds
            figures.append({"figure": "duration", "value": f"{months} months", "limit": limit,
                            "ok": months >= low and (high is None or months <= high), "provision": provision})
    return figures


def review(text: str, contract_type: str) -> Review:
    if contract_type not in CHECKLISTS:
        raise ValueError(f"contract_type must be one of {', '.join(TYPES)}")
    lines = _lines(text)
    if not lines:
        raise ValueError("the contract has no readable text (a scan? read it with OCR first)")
    result = Review(contract_type)
    for key, element, pattern, provision in CHECKLISTS[contract_type]:
        hit = _first(lines, pattern)
        entry = {"id": key, "element": element, "provision": provision}
        if hit:
            result.found.append({**entry, "line": hit[0], "text": hit[1]})
        else:
            result.missing.append(entry)
    approved = bool(SPECIFIC_APPROVAL.search(text))
    for key, what, pattern, provision in UNFAIR:
        hit = _first(lines, pattern)
        if hit:
            note = ("specific written approval found (arts. 1341-1342 c.c.)" if approved else
                    "no specific written approval found (art. 1341 c. 2 c.c.)")
            result.flagged.append({"id": key, "clause": what, "provision": provision, "line": hit[0],
                                   "text": hit[1], "approval": note})
    if contract_type in RENT_TYPES:
        result.figures = rent_figures(text, contract_type)
    return result


def render(result: Review) -> str:
    lines = [f"Checklist '{result.contract_type}': {len(result.found)} elements found, {len(result.missing)} missing"]
    for item in result.missing:
        lines.append(f"  MISSING  {item['element']}" + (f" ({item['provision']})" if item["provision"] else ""))
    for item in result.found:
        lines.append(f"  found    {item['element']} — line {item['line']}: \"{item['text']}\""
                     + (f" ({item['provision']})" if item["provision"] else ""))
    if result.figures:
        lines.append("Figures with a legal limit:")
        for item in result.figures:
            verdict = "within the limit" if item["ok"] else "OUTSIDE THE LIMIT"
            lines.append(f"  {item['figure']}: {item['value']} — {item['limit']}, {verdict} ({item['provision']})")
    if result.flagged:
        lines.append("Clauses to check (presumed unfair in consumer contracts / needing specific approval):")
        for item in result.flagged:
            lines.append(f"  {item['clause']} — line {item['line']}: \"{item['text']}\" ({item['provision']}; "
                         f"{item['approval']})")
    lines.append("'Missing' = the usual wording was not found: read the contract before concluding.")
    return "\n".join(lines)
