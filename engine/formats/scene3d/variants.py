"""
Parametric variants of the object library: the details of a free name that the procedural builders can make, read
into build parameters (pure Python, plain data, the five languages of library_words, on library.normalise'd words).

    read(words, key) -> Variant(params, used, parts)      what the words ask of this item, the positions they fill
    size_factor(params) -> (fx, fy, fz)                   how much bigger the variant's box is (a veil tail is long)

A variant is a small JSON object the plan carries to the Blender side (blender_side/kits/lib_variants.py), where the
builder's defaults stay today's look:

    {"tail": "double" | "veil" | "fan" | "single",       fish: a fantail's twin tails, a long flowing veil
     "eyes": "bulging",                                  fish and animals: big eyes standing out
     "crest": true,                                      birds: a crest of feathers on the head
     "two_tone": true,                                   vehicles: the roof in a second colour; animals: the belly
     "legs": 1..8,                                       tables: one stem, three, four, six legs
     "pattern": "spots" | "stripes", "pattern_color": [r, g, b],     any family: marks of the material
     "colors": {part: [r, g, b]}}                        a part's own colour: "pinne blu", "blue fins"

Three kinds of rows, all data: PARTS (a part's words and the families that have it: a colour next to one colours that
part, never the whole), FEATURES (a phrase that sets a parameter: "coda doppia", "fantail", "a pois") and the legs
count ("a tre gambe"). What a row does not cover stays a detail the library notes as not made (library.details).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from engine.formats.scene3d.blender_side.kits.quadruped_species import SPECIES_KEYS
from engine.formats.scene3d.counts import number_at
from engine.formats.scene3d.library_words import BINDERS, COLOR_WORDS

FISH = ("goldfish", "fish", "shark", "dolphin", "whale")
BIRDS = ("bird", "duck", "gull", "butterfly")
ANIMALS = SPECIES_KEYS          # every four-legged animal (quadruped_species.py): the cat, the dog... the lion
VEHICLES = ("car", "truck", "bus", "boat", "bicycle", "plane", "rocket")
FURNITURE = ("table", "table_round", "chair", "bench", "cabinet", "shelf", "sofa", "armchair", "bed")
VESSELS = ("vase", "bowl", "cup", "plate", "jar", "bottle")
FAMILY_OF: dict[str, str] = {
    **{k: "fish" for k in FISH}, **{k: "bird" for k in BIRDS}, **{k: "animal" for k in ANIMALS},
    **{k: "vehicle" for k in VEHICLES}, **{k: "furniture" for k in FURNITURE}, **{k: "vessel" for k in VESSELS}}
ALL = frozenset(FAMILY_OF.values())
TABLES = frozenset({"table", "table_round"})                  # the builders that take a legs count

# part -> (regex of its words, the families that have it). A colour next to it colours that part.
PARTS: dict[str, tuple[str, frozenset]] = {
    "fins": (r"fins?|pinn[ae]|pinnette|nageoires?|aletas?|flossen?", frozenset({"fish"})),
    "tail": (r"tails?|cod[ae]|codin[ae]|queues?|colas?|schwanz\w*", frozenset({"fish", "bird", "animal"})),
    "eyes": (r"eyes?|occhi|occhio|occhietti|yeux|oeil|ojos?|augen?", frozenset({"fish", "bird", "animal"})),
    "belly": (r"bell(?:y|ies)|pancia|pancina|ventre|panza|vientre|bauch\w*", frozenset({"fish", "bird", "animal"})),
    "wings": (r"wings?|ali|ala|ailes?|alas|flugel\w*", frozenset({"bird"})),
    "crest": (r"crests?|cresta|creste|ciuff[oi]|huppes?|cretes?|copetes?|haube|schopf", frozenset({"bird"})),
    "head": (r"heads?|test[ae]|testina|tetes?|cabezas?|kopf\w*", frozenset({"bird", "animal"})),
    "beak": (r"beaks?|bills?|becco|becchi|bec|pico|schnabel", frozenset({"bird"})),
    "ears": (r"ears?|orecchi\w*|oreilles?|orejas?|ohren?", frozenset({"animal"})),
    "legs": (r"legs?|paws?|feet|gamb[ae]|zamp[ae]|piedi|pattes?|pieds|patas|beine?|pfoten?|fusse",
             frozenset({"animal", "furniture", "bird"})),
    "top": (r"tops?|tabletops?|ripian[oi]|plateaux?|tableros?|platte|tischplatte", frozenset({"furniture"})),
    "seat": (r"seats?|sedil[ei]|sedut[ae]|sieges?|assises?|asientos?|sitz\w*", frozenset({"furniture"})),
    "roof": (r"roofs?|tettuccio|tetto|toits?|techos?|dach", frozenset({"vehicle"})),
    "wheels": (r"wheels?|ruot[ae]|cerchi|cerchioni|roues?|ruedas?|rader|felgen?", frozenset({"vehicle"})),
    "rim": (r"rims?|edges?|brims?|bord[oi]|orl[oi]|bords?|bordes?|rand|rander", frozenset({"vessel"})),
    "spots": (r"spots?|dots?|macchi[ae]|macchioline|chiazz[ae]|pois|puntini|taches?|points|manchas?|lunares|"
              r"puntos|flecken|punkte|tupfen", ALL),
    "stripes": (r"stripes?|bands?|strisc[ei]|righe|rayures?|bandes?|rayas?|franjas?|streifen", ALL),
}
PATTERNS = ("spots", "stripes")
# the parts of its family an item's builder does not have (a duck has no wings of its own, a bus no roof part is
# still made: a band of the body): a colour asked for one stays a note. tests check this against the builders
_NO_BIRD_PARTS = frozenset({"head"})
LACKS: dict[str, frozenset] = {
    "bird": _NO_BIRD_PARTS, "gull": _NO_BIRD_PARTS, "duck": frozenset({"tail", "wings", "legs"}),
    "butterfly": frozenset({"tail", "eyes", "head", "beak", "legs", "crest", "belly"}),
    "boat": frozenset({"wheels"}), "bicycle": frozenset({"roof"}), "plane": frozenset({"roof", "wheels"}),
    "rocket": frozenset({"roof", "wheels"}), "table": frozenset({"seat"}), "table_round": frozenset({"seat"}),
    "cabinet": frozenset({"top", "seat"}), "shelf": frozenset({"legs", "seat"}), "sofa": frozenset({"top"}),
    "armchair": frozenset({"top"}), "bed": frozenset({"top", "seat"}), "chair": frozenset({"top"})}

# (regex of the phrase, the families it applies to, parameter, value). Matched on whole words; the longest first.
FEATURES: tuple[tuple[str, frozenset, str, object], ...] = (
    (r"(?:with )?(?:a )?(?:double|twin|split|forked) tails?|two tails|fan ?tails?|fantail(?:ed)?|"
     r"cod[ae] doppi[ae]|doppia coda|due code|code doppie|coda biforcuta|"
     r"queue double|double queue|deux queues|queue fourchue|"
     r"cola doble|doble cola|dos colas|cola bifurcada|"
     r"doppel(?:te[rn]?)? ?schwanz\w*|zwei schwanz\w*|doppelschwanz\w*", frozenset({"fish"}), "tail", "double"),
    (r"veil ?tail(?:ed)?|veiltail|(?:long )?flowing tails?|long tails?|"
     r"coda (?:a velo|velata|lunga|lunghissima|fluente)|code (?:a velo|velate|lunghe)|"
     r"queue (?:en voile|voilee|longue)|queues longues|longue queue|cola (?:de velo|larga)|"
     r"schleierschwanz\w*|lange[rn]? schwanz\w*", frozenset({"fish"}), "tail", "veil"),
    (r"coda a ventaglio|queue en eventail|cola de abanico|facherschwanz\w*", frozenset({"fish"}), "tail", "fan"),
    (r"single tail|coda (?:singola|semplice)|queue simple|cola simple|einfache[rn]? schwanz\w*",
     frozenset({"fish"}), "tail", "single"),
    (r"(?:big|large|bulging|telescope|pop|googly) eyes|pop-?eyed|bug-?eyed|"
     r"occhi (?:grandi|grossi|sporgenti|a telescopio|globosi|a palla|enormi)|occhioni|"
     r"(?:grands|gros) yeux|yeux (?:globuleux|exorbites|saillants)|"
     r"ojos (?:grandes|saltones|saltados)|grosse[n]? augen|glotzaugen|teleskopaugen|kulleraugen",
     frozenset({"fish", "animal", "bird"}), "eyes", "bulging"),
    (r"crested|crestat[oaie]|ciuffat[oaie]|huppe\w*|copetud[oa]s?", frozenset({"bird"}), "crest", True),
    (r"two-?tone|two tone|two colou?red|bicolou?re?|bicolor\w*|a due colori|bicolore\w*|deux tons|de dos colores|"
     r"zweifarbig\w*|zweiton\w*", frozenset({"vehicle", "animal"}), "two_tone", True),
    (r"spotted|spotty|dotted|polka-?dots?|with polka dots|maculat[oaie]|pezzat[oaie]|a pois|a puntini|a macchie|"
     r"chiazzat[oaie]|macchiettat[oaie]|tachete\w*|mouchete\w*|a pois|a points|moteado\w*|manchad[oa]s?|"
     r"a lunares|de lunares|gefleckt\w*|gepunktet\w*|getupft\w*", ALL, "pattern", "spots"),
    (r"striped|stripy|tabby|a strisce|a righe|striat[oaie]|tigrat[oaie]|rigat[oaie]|raye\w*|tigre\w*|"
     r"a rayures|rayad[oa]s?|a rayas|de rayas|gestreift\w*|getigert\w*", ALL, "pattern", "stripes"),
)

# the box of a variant against the item's own (fx, fy, fz), measured on the builders (lib_variants.py): a veil tail
# is longer and hangs lower, twin tails splay sideways, a crest stands up; the body keeps its proportions
SIZE_FACTORS: dict[tuple[str, object], tuple[float, float, float]] = {
    ("tail", "veil"): (1.155, 1.0, 1.065), ("tail", "double"): (0.97, 1.52, 1.0), ("crest", True): (1.0, 1.0, 1.14)}
MAX_LEGS = 8


@dataclass(frozen=True)
class Variant:
    """What a name's words ask that the builder makes: the parameters, the word positions they fill, and the
    positions of part words this item has (a part named bare, "con la coda", asks for nothing)."""

    params: dict = field(default_factory=dict, hash=False)
    used: frozenset = frozenset()
    parts: frozenset = frozenset()


def _whole(words: str) -> re.Pattern:
    return re.compile(rf"(?<![a-z0-9-])(?:{words})(?![a-z0-9-])")


@lru_cache(maxsize=1)
def _compiled():
    parts = {name: (re.compile(rf"(?:{words})"), families) for name, (words, families) in PARTS.items()}
    features = [(_whole(words), families, param, value) for words, families, param, value in FEATURES]
    colours = [(re.compile(rf"(?:{words})"), rgb) for words, rgb in COLOR_WORDS.values()]
    return parts, features, colours


def _colour(word: str):
    for pattern, rgb in _compiled()[2]:
        if pattern.fullmatch(word):
            return [round(c, 4) for c in rgb]
    return None


def _part(word: str, family: str, key: str) -> str:
    for name, (pattern, families) in _compiled()[0].items():
        if family in families and name not in LACKS.get(key, ()) and pattern.fullmatch(word):
            return name
    return ""


def _spans(text: str, words: list[str], pattern: re.Pattern) -> list[tuple[int, int]]:
    """The word ranges [first, last + 1) a pattern matches in the joined words."""
    starts, at = [], 0
    for word in words:
        starts.append(at)
        at += len(word) + 1
    out = []
    for found in pattern.finditer(text):
        first = next(i for i, s in enumerate(starts) if s >= found.start())
        last = max(i for i, s in enumerate(starts) if s < found.end())
        out.append((first, last + 1))
    return out


def _step(words: list[str], at: int, step: int) -> int:
    """The next word from `at` in direction `step` past binders ("le", "di", "colore"); -1 when none."""
    j = at + step
    while 0 <= j < len(words) and words[j] in BINDERS:
        j += step
    return j if 0 <= j < len(words) else -1


def read(words: list[str], key: str, skip=frozenset()) -> Variant:
    """
    The variant a name's (normalised) words ask of item `key`; an empty one for an item with no family. `skip`: the
    positions of the item's own name ("pesce rosso"), never a part's colour.
    """
    family = FAMILY_OF.get(key, "")
    if not family:
        return Variant()
    params: dict = {}
    used: set[int] = set(skip)
    text = " ".join(words)
    for pattern, families, param, value in _compiled()[1]:
        if family not in families:
            continue
        for first, last in _spans(text, words, pattern):
            if used & set(range(first, last)):
                continue
            params.setdefault(param, value)
            used.update(range(first, last))
            if param == "pattern":                              # "a pois bianchi": the colour of the marks
                after = _step(words, last - 1, 1)
                rgb = _colour(words[after]) if after >= 0 and after not in used else None
                if rgb is not None:
                    params.setdefault("pattern_color", rgb)
                    used.add(after)
    parts = {at: _part(word, family, key) for at, word in enumerate(words) if at not in used}
    parts = {at: name for at, name in parts.items() if name}
    colours: dict[str, list] = {}
    for at, word in enumerate(words):                           # "pinne blu", "blue fins", "coda di colore bianco"
        rgb = _colour(word) if at not in used else None
        if rgb is None:
            continue
        before, after = _step(words, at, -1), _step(words, at, 1)
        target = next((j for j in (before, after) if j in parts and parts[j] not in colours), None)
        if target is None:
            continue
        colours[parts[target]] = rgb
        used.update(range(min(at, target), max(at, target) + 1))
    for at, name in parts.items():                              # "a tre gambe", "with six legs": a table's legs
        if name != "legs" or key not in TABLES:
            continue
        before = _step(words, at, -1)
        found = number_at(words, before) if before >= 0 else None
        if found and found[1] == 1 and 1 <= found[0] <= MAX_LEGS:
            params["legs"] = found[0]
            used.update(range(before, at + 1))
    for pattern in PATTERNS:                                     # "macchie nere", "black stripes": marks in a colour
        if pattern in colours:
            params.setdefault("pattern", pattern)
            params.setdefault("pattern_color", colours.pop(pattern))
    if colours:
        params["colors"] = colours
    for at, name in parts.items():                              # "con le macchie", "with stripes": marks
        if name in PATTERNS and at not in used and "pattern" not in params:
            params["pattern"] = name
            used.add(at)
        if name == "crest":                                     # "con la cresta", "cresta rossa"
            params["crest"] = True
            used.add(at)
    return Variant(params=params, used=frozenset(used - set(skip)), parts=frozenset(parts))


def size_factor(params: dict) -> tuple[float, float, float]:
    """How much bigger than the item's own box the variant makes it (1, 1, 1 for most)."""
    fx = fy = fz = 1.0
    for (param, value), (ax, ay, az) in SIZE_FACTORS.items():
        if params.get(param) == value:
            fx, fy, fz = fx * ax, fy * ay, fz * az
    return fx, fy, fz
