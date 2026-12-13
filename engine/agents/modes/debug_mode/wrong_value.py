"""
A bug reported as a wrong value: what the code gives against what it should give (proof trial 2026-12-12:
"apply_discount(200, 10) returns 190, it should be 180. Fix it." was not read as a bug task, so no reproduction ran).

Deterministic, on the request's text (whitespace folded, line breaks included). Four shapes, each needing a VALUE on
both sides (a number with its unit or currency, a quoted or back-quoted text, True / False / None / null...), so a
plain "use pathlib instead of os.path" or "set it to 60 instead of 30" is not a bug report:

  actual instead of expected   "returns 10 instead of 5", "is charged 46.40 EUR instead of 50.90 EUR",
                               "calcola 2,25 invece di 2,26", "da' 190 anziche' 180", "gives X, not Y"
  actual, should be expected   "returns 190, it should be 180", "restituisce 190, dovrebbe essere 180"
  expected, got actual         "expected 180 got 190", "expected 180, but got 190", "got 190, expected 180",
                               "atteso 180, ottenuto 190", "mi aspettavo 180 ma ottengo 190"
  should be expected but gives actual   "deve dare IVA 2,26 EUR ... ma il programma calcola 2,25 EUR"

The actual side needs a reporting verb in the third person or the past ("returns", "gave", "restituisce"), never the
imperative: "make it return 0 instead of None" asks for a change, it does not report a wrong result.

Multilingual user-input data (English and Italian): keep both when editing.
"""

from __future__ import annotations

import re

_NUMBER = r"[-+]?(?:[€$£]\s*)?\d(?:[\d.,:/-]*\d)?(?:\s*[%€$£]|\s*(?:eur|euro|usd|ms|s|kb|mb|gb|km|m|cm|kg|g)\b)?"
_TEXT = r"'[^'\n]{0,60}'|\"[^\"\n]{0,60}\"|`[^`\n]{0,80}`|“[^”\n]{0,60}”|«[^»\n]{0,60}»"
_LITERAL = (r"\b(?:true|false|none|null|nan|undefined|nil|vero|falso)\b|\[\]|\{\}|<[^<>\n]{1,40}>|"
            r"\b[A-Za-z_][\w.]{0,30}\([^()\n]{0,40}\)")          # Some(16), date(2024, 3, 29)
VALUE = rf"(?:{_NUMBER}|{_TEXT}|{_LITERAL})"

# What the code did (third person / past only: never an imperative)
_ACTUAL_EN = (r"returns|returned|gives|gave|outputs|outputted|prints|printed|yields|yielded|produces|produced|"
              r"computes|computed|calculates|calculated|shows|showed|shown|displays|displayed|charges|charged|"
              r"is charged|evaluates to|evaluated to|comes out as|came out as|results in|resulted in|reports|"
              r"reported|equals|is|are|was|were|becomes|became|ends up as|ended up as|got|gets")
_ACTUAL_IT = (r"restituisce|restituiva|ha restituito|ritorna|ritornava|ha ritornato|torna|tornava|d[àa]'?|dava|"
              r"ha dato|produce|produceva|calcola|calcolava|ha calcolato|stampa|stampava|mostra|mostrava|vale|valeva|"
              r"risulta|risultava|esce|usciva|addebita|addebitava|fa|faceva|viene|veniva|è|e'|era|ottengo|ottiene|"
              r"ho ottenuto|ottenuto|ricevo|ricevuto")
ACTUAL = rf"(?:{_ACTUAL_EN}|{_ACTUAL_IT})"
_INSTEAD = r"(?:instead of|rather than|and not|not|invece di|invece che|anzich[ée]'?|al posto di|e non|non)"
_SHOULD = (r"(?:should|must|ought to|is supposed to|was supposed to|needs to|dovrebbe|deve|doveva|dovrebbe essere|"
           r"avrebbe dovuto|andrebbe)")
_EXPECTED = r"(?:expected|expecting|i expect(?:ed)?|atteso|attesa|attesi|mi aspettavo|mi aspetto|aspettato)"
_BUT = r"(?:but|yet|however|while|whereas|instead|ma|per[òo]|invece|mentre)"

_FLAGS = re.IGNORECASE
INSTEAD_OF = re.compile(rf"\b{ACTUAL}\s+(?:[^.;\n]{{0,30}}?\s)?{VALUE}\s*(?:\([^)]{{0,80}}\)\s*)?,?\s*{_INSTEAD}\s+"
                        rf"(?:the\s+|il\s+|lo\s+|la\s+|i\s+|gli\s+|le\s+)?(?:expected\s+|correct\s+|corretto\s+|"
                        rf"giusto\s+|atteso\s+)?{VALUE}", _FLAGS)
SHOULD_BE = re.compile(rf"\b{ACTUAL}\s+(?:[^.;\n]{{0,30}}?\s)?{VALUE}\s*(?:\([^)]{{0,80}}\)\s*)?[,;:]?\s*(?:{_BUT}\s+)?"
                       rf"(?:it\s+|this\s+|that\s+|the result\s+|il risultato\s+)?{_SHOULD}\b(?:\s+\w+){{0,3}}?\s+"
                       rf"{VALUE}", _FLAGS)
_GOT = (r"got|gets|received|returned|returns|actual|ottengo|ottiene|ho ottenuto|ottenuto|ricevo|ricevuto|esce|"
        r"restituisce|d[àa]'?")
EXPECTED_GOT = re.compile(rf"\b{_EXPECTED}\s*:?\s*{VALUE}[^\n]{{0,25}}?\b(?:(?:{_BUT}\s+)?(?:i\s+|it\s+)?(?:{_GOT})|"
                          rf"{_BUT}\s+(?:it\s+)?(?:was|is|è|e'|era))\b\s*:?\s*{VALUE}"
                          rf"|\b(?:got|actual|ottengo|ottenuto|ho ottenuto)\s*:?\s*{VALUE}[^\n]{{0,25}}?"
                          rf"\b{_EXPECTED}\s*:?\s*{VALUE}", _FLAGS)
SHOULD_BUT = re.compile(rf"\b{_SHOULD}\s+(?:\w+\s+){{0,3}}?{VALUE}[^\n]{{0,140}}?\b{_BUT}\b[^\n]{{0,60}}?\b"
                        rf"{ACTUAL}\s+(?:[^.;\n]{{0,20}}?\s)?{VALUE}", _FLAGS)
SHAPES = (INSTEAD_OF, SHOULD_BE, EXPECTED_GOT, SHOULD_BUT)


# A change asked in the same breath ("make it return 0 instead of None", "set it to 60 instead of 30"): not a report
CHANGE_ASK = re.compile(r"\b(?:make|makes|ensure|set|change|switch|use|update|let|fai|fate|assicurati|imposta|cambia|"
                        r"usa|metti|aggiorna)\b(?:(?!\b(?:but|ma)\b)[^.;!?])*$", _FLAGS)
ASK_WINDOW = 60


def reports_wrong_value(text: str) -> bool:
    """True when the text reports a value the code gives against the value it should give (see the module doc)."""
    if not text:
        return False
    folded = " ".join(str(text).split())[:4000]
    for shape in SHAPES:
        for match in shape.finditer(folded):
            if not CHANGE_ASK.search(folded[max(0, match.start() - ASK_WINDOW):match.start()]):
                return True
    return False
