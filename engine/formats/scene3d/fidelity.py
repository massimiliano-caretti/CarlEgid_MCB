"""
How true to life each object of a 3D scene came out, and what the person asked that the libraries could not give:
the "gaps" create_3d_scene reports so the model may OFFER an online search for a better model (find_3d_asset).
Nothing is searched or downloaded here, nor automatically anywhere: the model proposes, the person decides.

Fidelity is data, per source (SOURCES, and a "fidelity" field of an index entry wins over it):
    placeholder   a simple shape for a name the object library does not know
    stylized      CarlEgid's procedural builders (made of simple shapes by code), the low-poly Quaternius packs,
                  an object built by Blender code the model wrote (scene3d.object_code: the source's "code")
    realistic     Poly Haven's photoscanned models, a downloaded model marked realistic

    wants_realism(text) -> bool          a word for "realistic" in the five languages
    realism(names, request) -> list[bool]   per object: its own name says it, or the request says it next to the
                                         object's thing, or for the whole scene ("un video realistico di...")
    gaps(summary, request, motions) -> list[dict]   what, why, made from, the search to offer
    gap_lines(gaps) -> list[str]         the answer's lines for the model
"""

from __future__ import annotations

import re
from functools import lru_cache

from engine.formats.scene3d.library import ITEMS, canonical, family, normalise
from engine.formats.scene3d.library_words import ITEM_WORDS

LEVELS = ("placeholder", "stylized", "realistic")
# source -> fidelity; a pack's own fidelity first ("quaternius_cars"), then the source's
SOURCES = {"procedural": "stylized", "primitive": "placeholder", "polyhaven": "realistic", "quaternius": "stylized",
           "user": "unknown"}
PACK_WORDS = {"procedural": "CarlEgid's procedural builder", "code": "Blender code the model wrote",
              "polyhaven": "Poly Haven model",
              "quaternius": "Quaternius low-poly model", "user": "your library's model"}
# "realistic" in Italian, English, French, Spanish and German (normalised: lower case, no accents)
REALISM = re.compile(
    r"(?<![a-z])(?:realistic\w*|realism\w*|photo ?-?real\w*|hyper ?-?real\w*|life ?-?like|true to life|naturalistic|"
    r"real(?! ?-?time)|realist\w*|fotorealist\w*|fotorrealist\w*|iperrealist\w*|verosimil\w*|naturalistic\w*|"
    r"reale|reali|dal vero|photorealist\w*|hyperrealist\w*|plus vrai que nature|reel|reels|reelle|reelles|"
    r"hiperrealist\w*|realistisch\w*|fotorealistisch\w*|lebensecht\w*|naturgetreu\w*|echte?[nrs]?)(?![a-z])")
NEAR_WORDS = 4                    # a realism word this close to a thing's word is about that thing
# the words of the whole scene: "un video realistico", "a realistic animation", "une scène réaliste"
SCENE = re.compile(r"(?<![a-z])(?:video|scen[ae]s?|scene|escenas?|szenen?|animat\w*|animaz\w*|animaci\w*|render\w*|"
                   r"film\w*|clips?|rendu|style|stile|estilo|stil)(?![a-z])")
MOVING = ("walk", "run", "swim", "fly", "ride", "drive", "path", "orbit")


def wants_realism(text: str) -> bool:
    return bool(REALISM.search(normalise(text or "")))


@lru_cache(maxsize=1)
def _items():
    return [(key, re.compile(rf"(?<![a-z0-9])(?:{words})(?![a-z0-9])")) for key, words in ITEM_WORDS.items()]


def _word_at(text: str, position: int) -> int:
    return len(text[:position].split())


def realism(names: list[str], keys: list[str], request: str) -> list[bool]:
    """
    Per object (its name and its library key): whether realism was asked for it. Its own name says so ("realistic
    horse"); or the request says it within NEAR_WORDS words of the object's thing ("un cavallo realistico e un
    albero": the horse only); or the request says it of the scene ("un video 3D realistico") or near no thing at
    all: for the whole scene.
    """
    text = normalise(request or "")
    said = [_word_at(text, m.start()) for m in REALISM.finditer(text)]
    things = [(family(key), _word_at(text, m.start())) for key, pattern in _items() for m in pattern.finditer(text)]
    words = text.split()
    near: set[str] = set()
    whole = False
    for at in said:
        gap = min((abs(where - at) for _kind, where in things), default=NEAR_WORDS + 1)
        close = {kind for kind, where in things if abs(where - at) == gap <= NEAR_WORDS}     # the nearest thing
        of_scene = any(SCENE.fullmatch(word) for word in words[max(0, at - 2):at + 3] if word != "3d")
        near |= set() if of_scene else close
        whole = whole or of_scene or not close
    return [wants_realism(name) or whole or family(key) in near for name, key in zip(names, keys)]


def level_of(asset: dict | None, key: str, fidelity: str = "") -> str:
    """The fidelity of what drew an object: the index entry's own, else its pack's, else its source's."""
    if fidelity:
        return fidelity
    if asset:
        return SOURCES.get(str(asset.get("pack")), "unknown")
    return SOURCES["primitive" if key == "primitive" else "procedural"]


def _query(key: str, name: str) -> str:
    """The English words to search a catalogue with: the item's first search term, or the name as written."""
    item = ITEMS.get(key)
    if key == "primitive" or item is None:
        return normalise(re.sub(REALISM, " ", normalise(name)))
    return (item.terms[0] if item.terms else canonical(key))


def gaps(summary: dict, request: str, fidelities: dict | None = None) -> list[dict]:
    """
    What the scene could not give as asked, one entry per kind of thing: a name the library does not know (drawn as a
    simple shape), or realism asked where a stylized model or builder drew it. fidelities: {asset id: fidelity} of
    the person's own library (its entries say). Each gap: what (the name), item, reason (missing | stylized),
    made_from, fidelity, query (English), animated (it moves: a rigged, animated model suits it).
    """
    sources = [s for s in summary.get("sources") or () if isinstance(s, dict)]
    asked = realism([str(s.get("name") or "") for s in sources], [str(s.get("key") or "") for s in sources], request)
    out, seen = [], set()
    for source, real in zip(sources, asked):
        key, asset = str(source.get("key") or ""), source.get("asset")
        level = "stylized" if source.get("code") else level_of(asset, key,
                                                                (fidelities or {}).get((asset or {}).get("id", ""), ""))
        if level == "placeholder":
            reason, made = "missing", "a simple shape (the object library has no such thing)"
        elif real and level == "stylized":
            reason = "stylized"
            made = (f"{PACK_WORDS.get(asset.get('pack'), 'model')} {asset.get('id')}" if asset
                    else PACK_WORDS["code" if source.get("code") else "procedural"]) + f" ({level})"
        else:
            continue
        query = _query(key, str(source.get("name") or ""))
        if not query or (reason, query) in seen:
            continue
        seen.add((reason, query))
        out.append({"what": str(source.get("name") or ""), "item": canonical(key) if key != "primitive" else "",
                    "reason": reason, "made_from": made, "fidelity": level, "query": query,
                    "realistic": bool(real), "animated": str(source.get("motion") or "none") in MOVING})
    return out


def gap_lines(found: list[dict]) -> list[str]:
    """The answer's lines: each gap, then what the model may offer (never do on its own)."""
    if not found:
        return []
    lines = []
    for gap in found:
        why = "asked realistic, " if gap["reason"] == "stylized" else ""
        extra = ", animated" if gap["animated"] else ""
        lines.append(f"Not as asked: {gap['what']} ({why}made from {gap['made_from']}); search: "
                     f"'{gap['query']}'{extra}.")
    lines.append("You may OFFER the person to search online for a better model (find_3d_asset; translate the search "
                 "words to English). Do not search or download without their yes; a download always shows its "
                 "licence, author and size first.")
    return lines
