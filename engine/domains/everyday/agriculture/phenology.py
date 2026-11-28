"""
BBCH growth stages (the extended BBCH scale, Meier 2001 / 2018 monograph of the Julius Kühn-Institut):
  GENERAL     the ten principal stages of every plant
  GRAPEVINE   Lorenz et al. (1995), Australian Journal of Grape and Wine Research 1: 100-110
  OLIVE       Sanz-Cortés et al. (2002), Annals of Applied Biology 140: 151-157
A code is looked up exactly; a free description is matched to the closest stage by its words (the caller shows both).
"""

from __future__ import annotations

import re

from engine.domains.everyday.agriculture import AgricultureError

GENERAL = {
    0: "germination / sprouting / bud development", 1: "leaf development (main shoot)",
    2: "formation of side shoots / tillering", 3: "stem elongation, rosette growth or shoot development",
    4: "development of harvestable vegetative parts / booting", 5: "inflorescence emergence / heading",
    6: "flowering", 7: "development of fruit", 8: "ripening of fruit and seed", 9: "senescence, beginning of dormancy",
}

GRAPEVINE = {
    0: "winter dormancy: winter buds pointed to rounded, light or dark brown; bud scales closed",
    1: "beginning of bud swelling: buds expand inside the bud scales",
    3: "end of bud swelling: buds swollen, but not green",
    5: "wool stage: brown wool clearly visible",
    7: "beginning of bud burst: green shoot tips just visible",
    9: "bud burst: green shoot tips clearly visible",
    11: "first leaf unfolded and spread away from the shoot",
    12: "2 leaves unfolded", 13: "3 leaves unfolded", 14: "4 leaves unfolded", 15: "5 leaves unfolded",
    16: "6 leaves unfolded", 19: "9 or more leaves unfolded",
    53: "inflorescences clearly visible",
    55: "inflorescences swelling, flowers closely pressed together",
    57: "inflorescences fully developed; flowers separating",
    60: "first flowerhoods detached from the receptacle",
    61: "beginning of flowering: 10 % of flowerhoods fallen", 63: "early flowering: 30 % of flowerhoods fallen",
    65: "full flowering: 50 % of flowerhoods fallen", 68: "80 % of flowerhoods fallen", 69: "end of flowering",
    71: "fruit set: young fruits begin to swell, remains of flowers lost",
    73: "berries groat-sized, bunches begin to hang", 75: "berries pea-sized, bunches hang",
    77: "berries beginning to touch", 79: "majority of berries touching",
    81: "beginning of ripening (veraison): berries begin to develop the variety-specific colour",
    83: "berries developing colour", 85: "softening of berries", 89: "berries ripe for harvest",
    91: "after harvest; end of wood maturation", 92: "beginning of leaf discolouration", 93: "beginning of leaf-fall",
    95: "50 % of leaves fallen", 97: "end of leaf-fall", 99: "harvested product",
}

OLIVE = {
    0: "apical leaf buds on last year's shoots fully closed, pointed, stalkless, ochre",
    1: "leaf buds begin to swell and open, showing new leaf primordia",
    3: "leaf buds elongate and separate from the base",
    7: "outer small leaves open, still joined at their tips", 9: "outer small leaves open further, tips crossing",
    11: "first leaves fully separated, grey-green", 15: "leaves spread further, not yet final size; upper side green",
    19: "leaves of the typical size and shape of the variety",
    31: "shoots 10 % of final size", 33: "shoots 30 % of final size", 37: "shoots 70 % of final size",
    50: "flower cluster buds in leaf axils fully closed, pointed, stalkless, ochre",
    51: "flower cluster buds begin to swell on their stems", 52: "flower cluster buds open, cluster development starts",
    54: "flower cluster growing", 55: "flower cluster fully expanded, floral buds begin to open",
    57: "green corolla longer than the calyx", 59: "corolla changes from green to white",
    60: "first flowers open", 61: "beginning of flowering: about 10 % of flowers open",
    65: "full flowering: at least 50 % of flowers open", 67: "first petals fall",
    68: "majority of petals fallen or faded", 69: "end of flowering, fruit set, unfertilised ovaries fallen",
    71: "fruit about 10 % of final size", 75: "fruit about 50 % of final size; the stone starts to harden",
    79: "fruit about 90 % of final size; suitable for picking green olives",
    80: "deep green fruit turns yellowish green", 81: "beginning of fruit colouring",
    85: "increasing specific fruit colouring",
    89: "harvest maturity: typical variety colour, fruit still turgid, suitable for oil extraction",
    92: "over-mature: fruit loses turgidity and starts to fall",
}

SCALES = {"general": (GENERAL, "BBCH principal stages (Meier 2001)"),
          "grapevine": (GRAPEVINE, "BBCH grapevine (Lorenz et al. 1995)"),
          "olive": (OLIVE, "BBCH olive (Sanz-Cortés et al. 2002)")}
SCALE_ALIASES = {"vite": "grapevine", "grape": "grapevine", "vine": "grapevine", "vigneto": "grapevine",
                 "olivo": "olive", "ulivo": "olive", "olives": "olive", "oliveto": "olive"}


def scale(name: str) -> tuple[dict, str]:
    key = SCALE_ALIASES.get(str(name or "general").strip().lower(), str(name or "general").strip().lower())
    if key not in SCALES:
        raise AgricultureError(f"BBCH scale {name!r}: general, grapevine or olive")
    return SCALES[key]


def lookup(name: str, code: int | None = None, text: str = "") -> dict:
    stages, source = scale(name)
    if code is not None:
        code = int(code)
        principal = code // 10 if stages is not GENERAL else code
        result = {"code": code, "principal_stage": GENERAL.get(principal if stages is not GENERAL else code),
                  "source": source}
        if code in stages:
            result["description"] = stages[code]
        else:
            near = sorted(stages, key=lambda c: (abs(c - code), c))[:2]
            result["description"] = None
            result["nearest_codes"] = {c: stages[c] for c in near}
        return result
    words = set(re.findall(r"[a-z]+", text.lower())) - {"the", "of", "a", "and", "to", "on", "in", "is", "are"}
    if not words:
        return {"scale": source, "stages": stages}
    scored = sorted(stages.items(), key=lambda item: -len(words & set(re.findall(r"[a-z]+", item[1].lower()))))
    best = [{"code": c, "description": d} for c, d in scored[:3]]
    return {"candidates": best, "source": source,
            "note": "matched by words: confirm the code with the user (or from a photo described by the vision model)"}
