"""
MEDIA LITERACY checks, computed from the text itself (signals with their evidence, never a verdict made up):

  check_url(url)        the address: a lookalike of a known outlet (one or two letters changed, the real name used
                        as a sub-domain of another site, Unicode / punycode look-alikes), no HTTPS, a link shortener,
                        a raw IP address, a throw-away top-level domain;
  check_headline(text)  clickbait signals: teasing phrases ("non crederai", "ecco perché"), vague references,
                        sensational words, shouting capitals, piles of exclamation marks, numbered lists;
  check_message(text)   SCAM red flags of a message / SMS / e-mail: urgency, threats, requests for codes or payments,
                        prizes, the schemes common in Italy (parcel on hold, "ciao mamma" new number, fake bank
                        operator, INPS / Agenzia delle Entrate refunds, fines to pay, easy trading earnings) and the
                        links it contains (checked with check_url).
Each check returns a level (low / medium / high) with the reasons found. These are signals: a low score never
proves that a source or a message is genuine; the agent says so and points to the official channels.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlparse

from engine.domains.humanities.society.topics import fold

# Domains of well-known Italian outlets and institutions (lookalike detection); the user's sources are added at run time
KNOWN_DOMAINS = (
    "ilfattoquotidiano.it", "bolognaindiretta.it", "editorialedomani.it", "fanpage.it", "corriere.it", "repubblica.it",
    "gazzetta.it", "rollingstone.it", "ansa.it", "ilsole24ore.com", "lastampa.it", "ilpost.it", "rainews.it",
    "tgcom24.mediaset.it", "skytg24.it", "iltirreno.it", "lanazione.it", "ilmessaggero.it", "avvenire.it",
    "ilgiornale.it", "liberoquotidiano.it", "open.online", "agi.it", "adnkronos.com", "internazionale.it",
    "gov.it", "governo.it", "inps.it", "agenziaentrate.gov.it", "poste.it", "posteitaliane.it", "bancaditalia.it",
    "salute.gov.it", "interno.gov.it", "poliziadistato.it", "carabinieri.it", "comune.bologna.it",
)
SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "ow.ly", "is.gd", "buff.ly", "cutt.ly", "rebrand.ly",
              "shorturl.at", "rb.gy", "t.ly", "tiny.cc", "s.id"}
RISKY_TLDS = {"xyz", "top", "click", "zip", "mov", "icu", "buzz", "rest", "cam", "monster", "cfd", "sbs", "lol",
              "quest", "gq", "tk", "ml", "cf", "ga"}
SECOND_LEVEL = {"co.uk", "com.au", "co.jp", "gov.it", "com.br", "co.in"}

CLICKBAIT = (
    ("teasing phrase", r"\b(non (ci )?crederai|non indovinerai|ecco (perche|cosa|come|chi)|ecco il motivo|"
                       r"quello che (e )?successo dopo|you won'?t believe|what happened next|this is why|"
                       r"rimarrai (senza parole|a bocca aperta)|da non perdere|lo ha fatto davvero|nessuno (te )?lo dice)\b"),
    ("vague reference", r"\b(questo|questa|questi) (semplice )?(trucco|segreto|metodo|gesto|alimento|errore)\b|"
                        r"\b(this|one) (simple )?(trick|secret)\b"),
    ("sensational word", r"\b(shock|choc|incredibile|clamoroso|clamorosa|sconvolgente|pazzesco|bomba|"
                         r"shocking|unbelievable|insane|mind-blowing)\b"),
    ("numbered list", r"^\s*\d{1,2} (cose|motivi|modi|segreti|trucchi|things|reasons|ways)\b"),
)
SCAM_SIGNS = (
    ("urgency", r"\b(urgente|subito|immediatamente|entro (24|48) ore|entro oggi|ultimo avviso|scade oggi|"
                r"urgent|immediately|within 24 hours|final notice)\b"),
    ("threat of a block or fine", r"\b(conto|carta|account|utenza) (e |sara |verra )?(bloccat|sospes|disattivat)\w*|"
                                  r"\b(multa|sanzione|pignoramento|denuncia)\b|\baccount (suspended|locked)\b"),
    ("request for codes or passwords", r"\b(codice|codici) (otp|di verifica|di sicurezza|ricevut\w*)\b|\b(otp|pin|password|"
                                       r"credenziali|cvv)\b|verification code"),
    ("request for money or bank details", r"\b(bonifico( istantaneo)?|ricarica|carta regalo|gift ?card|"
                                          r"criptovalut\w*|bitcoin|iban|western union|paysafecard)\b"),
    ("prize or easy money", r"\b(hai vinto|vincitore|premio in denaro|rimborso (spettante|di)|guadagn\w+ (facil|da casa|"
                            r"garantit)\w*|rendimento garantito|you (have )?won|guaranteed (return|profit))\b"),
    ("parcel on hold", r"\b(pacco|spedizione|consegna) (in giacenza|sospes\w*|non (e )?(stata )?consegnat\w*)|"
                       r"\bspese di (spedizione|sdoganamento)\b"),
    ("'ciao mamma / papà' new number", r"\bciao (mamma|papa|ma|pa)\b.*\b(nuovo numero|numero nuovo|cambiato numero|"
                                       r"telefono (rotto|caduto))|\b(nuovo numero|cambiato numero)\b"),
    ("fake bank / police operator", r"\b(operatore|ufficio) (antifrode|sicurezza)\b|\bsono (un |il )?(carabiniere|"
                                    r"maresciallo|funzionario della banca)\b|movimento sospetto|accesso anomalo"),
    ("fake public body refund", r"\b(inps|agenzia delle entrate|ministero|poste italiane|enel|agcom)\b.*\b(rimborso|"
                                r"accredito|bonus|aggiornare|verifica)\w*"),
    ("asks to click or call back", r"\b(clicca|click|tocca|accedi|chiama) (qui|il link|subito|al numero)\b|"
                                   r"\bclick here\b"),
)
# The schemes common in Italy (more specific than the generic signs above)
KNOWN_SCHEMES = {"parcel on hold", "'ciao mamma / papà' new number", "fake bank / police operator",
                 "fake public body refund"}
LINK = re.compile(r"\b(?:https?://|www\.)[^\s<>\"')]+|\b[a-z0-9-]+\.(?:it|com|net|org|info|xyz|top|click|ly|co)"
                  r"/[^\s<>\"')]*", re.IGNORECASE)


@dataclass
class Check:
    kind: str
    target: str
    level: str = "low"
    reasons: list[str] = field(default_factory=list)
    score: int = 0

    def add(self, reason: str, weight: int) -> None:
        self.reasons.append(reason)
        self.score += weight

    def finish(self, medium: int, high: int) -> "Check":
        self.level = "high" if self.score >= high else "medium" if self.score >= medium else "low"
        return self


def registered_domain(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in SECOND_LEVEL:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def distance(first: str, second: str) -> int:
    """Levenshtein edit distance (small strings)."""
    previous = list(range(len(second) + 1))
    for i, a in enumerate(first, 1):
        current = [i]
        for j, b in enumerate(second, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (a != b)))
        previous = current
    return previous[-1]


def check_url(url: str, known: tuple[str, ...] | list[str] = ()) -> Check:
    check = Check("url", url)
    raw = url.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", raw, re.IGNORECASE):
        raw = "http://" + raw
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if not host:
        check.add("no readable address", 3)
        return check.finish(2, 4)
    domains = {registered_domain(d) if d.count(".") > 1 and not d.endswith("gov.it") else d
               for d in (*KNOWN_DOMAINS, *known)}
    domain = registered_domain(host)
    if parsed.scheme == "http":
        check.add("no HTTPS (the connection is not encrypted)", 1)
    if host in SHORTENERS or domain in SHORTENERS:
        check.add(f"link shortener ({host}): the real destination is hidden", 2)
    if re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", host):
        check.add("a raw IP address instead of a site name", 3)
    if "xn--" in host:
        check.add("international (punycode) name: letters that look like Latin ones may hide another site", 3)
    elif any(ord(ch) > 127 for ch in host):
        check.add("non-Latin letters in the name: possible look-alike", 3)
    tld = host.rsplit(".", 1)[-1]
    if tld in RISKY_TLDS:
        check.add(f"top-level domain .{tld}, often used by throw-away sites", 2)
    if domain in domains or any(host == d or host.endswith("." + d) for d in domains):
        check.reasons.append(f"known site: {domain}")
        return check.finish(2, 4)
    try:
        readable = host.encode("ascii").decode("idna") if "xn--" in host else host
    except UnicodeError:
        readable = host
    folded = registered_domain(fold(readable))
    if folded != domain and folded in domains:
        check.add(f"written to look exactly like {folded} with different letters ({readable})", 4)
        return check.finish(2, 4)
    labels = host.split(".")
    for known_domain in domains:
        name = known_domain.split(".")[0]
        if len(name) >= 4 and name in labels[:-2]:
            check.add(f"uses the name of {known_domain} as a part of another site ({domain})", 4)
            break
        candidate = domain.split(".")[0]
        if len(name) >= 5 and candidate != name and distance(candidate, name) <= (1 if len(name) < 8 else 2):
            check.add(f"looks like {known_domain} but is {domain} (letters changed)", 4)
            break
        if len(name) >= 5 and candidate != name and name in candidate.split("-"):
            check.add(f"uses the name of {known_domain} inside another site name ({domain})", 4)
            break
        if len(name) >= 5 and candidate.replace("-", "") == name and candidate != name:
            check.add(f"looks like {known_domain} but is {domain} (hyphen added)", 4)
            break
        if len(name) >= 5 and candidate == name and domain != known_domain and not known_domain.endswith("gov.it"):
            check.add(f"same name as {known_domain} with another ending ({domain})", 3)
            break
    return check.finish(2, 4)


def check_headline(text: str) -> Check:
    check = Check("headline", text)
    folded = fold(text)
    for label, pattern in CLICKBAIT:
        found = {match.group(0) for match in re.finditer(pattern, folded, re.IGNORECASE | re.MULTILINE)}
        if found:                                    # two different teasing phrases weigh more than one
            check.add(f"{label}", 1 if label == "numbered list" else 2 * min(len(found), 2))
    letters = [w for w in re.findall(r"[A-Za-zÀ-ÿ]{4,}", text)]
    shouting = [w for w in letters if w.isupper()]
    if letters and len(shouting) >= 2 and len(shouting) / len(letters) >= 0.3:
        check.add(f"shouting capitals ({len(shouting)} words)", 1)
    if re.search(r"[!?]{2,}|!.*!", text):
        check.add("several exclamation / question marks", 1)
    if text.strip().endswith("?") and not re.search(r"\b(chi|come|quando|dove|perche|who|how|when|where|why)\b", folded):
        check.add("a yes / no question as a headline (often answered 'no')", 1)
    return check.finish(2, 4)


def check_message(text: str, known: tuple[str, ...] | list[str] = ()) -> tuple[Check, list[Check]]:
    """(the message check, the checks of its links)."""
    check = Check("message", text[:200])
    folded = unicodedata.normalize("NFKC", fold(text))
    for label, pattern in SCAM_SIGNS:
        if re.search(pattern, folded, re.IGNORECASE | re.DOTALL):
            check.add(label, 3 if label in KNOWN_SCHEMES else 2)     # a known scheme weighs more than a generic sign
    links = []
    for raw in dict.fromkeys(LINK.findall(text)):
        link = check_url(raw, known)
        links.append(link)
        if link.level == "high":
            check.add(f"suspicious link: {raw} ({'; '.join(link.reasons)})", 3)
        elif link.level == "medium":
            check.add(f"link to check: {raw} ({'; '.join(link.reasons)})", 1)
    return check.finish(2, 5), links


def render(check: Check, links: list[Check] | None = None) -> str:
    lines = [f"{check.kind.upper()} CHECK: {check.target[:200]}", f"risk signals: {check.level.upper()} (score {check.score})"]
    lines += [f"- {reason}" for reason in check.reasons] or ["- no warning sign found"]
    for link in links or []:
        lines.append(f"link {link.target}: {link.level} — " + ("; ".join(link.reasons) or "no warning sign"))
    lines.append("These are signals computed from the text, not proof: a low level does not guarantee that it is "
                 "genuine. Check with the official site / phone number, never with the contacts in the message.")
    return "\n".join(lines)
