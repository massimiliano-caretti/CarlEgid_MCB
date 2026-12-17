"""
Who the actors are (pure Python, seeded): bodies, skins, hair, outfits and colours, chosen from the CC0 MakeHuman
system assets that MPFB installs. No bpy here: the choices are unit-tested, and the same seed gives the same cast.

Rules kept here:
  - only CC0 system assets (skins, eyes, eyebrows, hair, proxies, clothes of the base pack);
  - no logo is ever shown: every garment gets our own fabric material (motion and colour from these specs), the
    original diffuse textures (some carry the MakeHuman logo) are never used; their AO map gives the folds;
  - runners look like runners: sports top, tights, running shoes, a race bib with a number at race pace;
  - a crowd is a few distinct bodies ("templates") reused with other colours, sizes and timing ("instances").
"""

from __future__ import annotations

import colorsys
import random
from dataclasses import dataclass, field

ETHNICITIES = ("african", "asian", "caucasian")
# skin folder names of the base pack: <age>_<ethnicity>_<gender>, age in young / middleage / old
HAIR = {
    ("runner", "male"): ("short02", "short03", "short04", "short01"),
    ("runner", "female"): ("ponytail01", "braid01", "bob02", "short02"),
    ("walker", "male"): ("short01", "short02", "short03", "short04"),
    ("walker", "female"): ("bob01", "bob02", "long01", "ponytail01", "braid01"),
    ("cyclist", "male"): ("short02", "short03", "short04"),
    ("cyclist", "female"): ("ponytail01", "braid01", "short02"),
}
AFRO_CHANCE = 0.35                                   # an african male gets the afro hair this often (else short)
OUTFITS = {                                          # (garment mesh, shoes meshes)
    ("runner", "female"): (("female_sportsuit01",), ("shoes05", "shoes06")),
    ("runner", "male"): (("male_casualsuit04", "male_casualsuit06"), ("shoes05", "shoes06")),
    ("cyclist", "female"): (("female_sportsuit01",), ("shoes05", "shoes06")),
    ("cyclist", "male"): (("male_casualsuit04", "male_casualsuit06"), ("shoes05", "shoes06")),
    ("walker", "female"): (("female_casualsuit01", "female_sportsuit01", "female_elegantsuit01"),
                           ("shoes01", "shoes02", "shoes06")),
    ("walker", "male"): (("male_casualsuit01", "male_casualsuit03", "male_casualsuit05", "male_casualsuit06"),
                         ("shoes01", "shoes02", "shoes04")),
}
SPORT_TOPS = ((0.92, 0.12, 0.10), (1.00, 0.45, 0.05), (0.98, 0.84, 0.10), (0.55, 0.85, 0.12), (0.10, 0.70, 0.85),
              (0.12, 0.30, 0.85), (0.85, 0.18, 0.60), (0.95, 0.95, 0.95), (0.08, 0.08, 0.10), (0.45, 0.20, 0.70))
SPORT_BOTTOMS = ((0.03, 0.03, 0.035), (0.04, 0.06, 0.16), (0.12, 0.12, 0.13), (0.20, 0.20, 0.22))
SPORT_SHOES = ((0.95, 0.95, 0.95), (0.85, 0.95, 0.15), (0.95, 0.30, 0.05), (0.15, 0.55, 0.95), (0.10, 0.10, 0.12))
CASUAL_TOPS = ((0.80, 0.78, 0.72), (0.35, 0.45, 0.60), (0.55, 0.20, 0.20), (0.25, 0.40, 0.30), (0.90, 0.88, 0.85),
               (0.15, 0.17, 0.25), (0.70, 0.55, 0.35))
CASUAL_BOTTOMS = ((0.10, 0.14, 0.28), (0.30, 0.26, 0.20), (0.18, 0.18, 0.20), (0.55, 0.50, 0.42))
HAIR_TONES = ((0.05, 0.035, 0.03), (0.16, 0.09, 0.05), (0.32, 0.20, 0.10), (0.55, 0.40, 0.22))
GREY_HAIR = (0.55, 0.55, 0.53)                      # only for the older bodies (see person_specs)
TEMPLATE_CAP = {"preview": 2, "standard": 4, "high": 6}     # distinct bodies per group, by quality


@dataclass
class BodySpec:
    """One distinct MPFB body (a template): what MakeHuman builds once and the crowd reuses."""

    key: str
    kind: str
    gender: str                                      # "male" | "female"
    macro: dict                                      # MPFB macro details (gender, age, muscle, weight, height...)
    skin: str
    hair: str
    eyebrows: str
    garment: str
    shoes: str
    height_m: float                                  # approximate standing height (for the bike size, spacing)


@dataclass
class PersonSpec:
    """One actor: a template plus what makes this one different (colours, size, timing)."""

    index: int
    template: int
    kind: str
    scale: float                                     # uniform scale of the whole person (0.96..1.04)
    top: tuple[float, float, float]
    bottom: tuple[float, float, float]
    shoe: tuple[float, float, float]
    hair_tone: tuple[float, float, float]
    skin_tint: float                                 # small brightness change of the skin texture (0.92..1.08)
    speed_factor: float                              # x the pace speed (personal pace)
    phase: float                                     # where in its gait loop this one starts (0..1)
    sway: float                                      # lateral sway amplitude (metres)
    bib: str = ""                                    # race number ("" = no bib)
    extras: dict = field(default_factory=dict)


def to_linear(colour) -> list[float]:
    """An sRGB colour (how the palettes here are written) in Blender's linear scene space."""
    return [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in colour]


def _jitter(rng: random.Random, colour, amount: float):
    h, s, v = colorsys.rgb_to_hsv(*colour)
    h = (h + rng.uniform(-amount, amount) * 0.1) % 1.0
    s = min(1.0, max(0.0, s * rng.uniform(1.0 - amount, 1.0 + amount)))
    v = min(1.0, max(0.02, v * rng.uniform(1.0 - amount, 1.0 + amount)))
    return tuple(round(c, 4) for c in colorsys.hsv_to_rgb(h, s, v))


def _skin_name(age: float, ethnicity: str, gender: str, available: set[str] | None) -> str:
    group = "young" if age < 0.62 else "middleage" if age < 0.85 else "old"
    name = f"{group}_{ethnicity}_{gender}"
    if available is not None and name not in available:
        fallback = [n for n in sorted(available) if n.endswith(f"_{ethnicity}_{gender}")] or sorted(available)
        name = fallback[0] if fallback else name
    return name


def body_specs(rng: random.Random, kind: str, count: int, variety: float, quality: str,
               available: dict[str, set[str]] | None = None, prefix: str = "") -> list[BodySpec]:
    """The distinct bodies of a group: up to the quality's cap, never more than the people in the group.

    variety (0..1) widens ages, weights and heights; available = {"skins": names, "hair": ..., "clothes": ...} lets
    the choice skip assets that are not installed (None = trust the catalogue)."""
    n = max(1, min(count, TEMPLATE_CAP.get(quality, 4)))
    variety = max(0.0, min(1.0, variety))
    out = []
    genders = ["female" if (i + rng.random() * 0.3) % 2 >= 1 else "male" for i in range(n)]
    for i in range(n):
        gender = genders[i]
        ethnicity = ETHNICITIES[(i + rng.randrange(3)) % 3]
        age = 0.5 + rng.uniform(-0.08, 0.22 + 0.25 * variety) * (0.7 if kind == "runner" else 1.0)
        muscle = (0.55 if kind != "walker" else 0.45) + rng.uniform(-0.1, 0.15) * (0.5 + variety)
        weight = (0.42 if kind != "walker" else 0.5) + rng.uniform(-0.08, 0.12) * (0.5 + variety)
        height = 0.5 + rng.uniform(-0.25, 0.25) * (0.4 + 0.6 * variety)
        race = {e: (0.9 if e == ethnicity else 0.05) for e in ETHNICITIES}
        macro = {"gender": 1.0 if gender == "male" else 0.0, "age": round(age, 3), "muscle": round(muscle, 3),
                 "weight": round(weight, 3), "height": round(height, 3), "proportions": 0.5 + 0.3 * rng.random(),
                 "cupsize": 0.5, "firmness": 0.5, "race": race}
        hair_pool = HAIR[(kind, gender)]
        hair = "afro01" if (gender == "male" and ethnicity == "african" and rng.random() < AFRO_CHANCE) \
            else hair_pool[rng.randrange(len(hair_pool))]
        garments, shoes = OUTFITS[(kind, gender)]
        if available is not None and "clothes" in available:
            garments = tuple(g for g in garments if g in available["clothes"]) or garments
        skin = _skin_name(age, ethnicity, gender, available.get("skins") if available else None)
        base = 1.73 if gender == "male" else 1.62
        out.append(BodySpec(key=f"{prefix}{kind}{i}", kind=kind, gender=gender, macro=macro, skin=skin, hair=hair,
                            eyebrows=f"eyebrow{1 + rng.randrange(12):03d}", garment=garments[i % len(garments)],
                            shoes=shoes[rng.randrange(len(shoes))], height_m=round(base + (height - 0.5) * 0.35, 3)))
    return out


def person_specs(rng: random.Random, kind: str, count: int, variety: float, pace_name: str,
                 templates: int, first_index: int = 0, bibs: set[str] | None = None,
                 older: set[int] | None = None) -> list[PersonSpec]:
    """The people of a group: template round-robin, seeded colours, sizes, personal pace and gait phase.

    older: the templates old enough for grey hair (half of their people get it)."""
    sporty = kind in ("runner", "cyclist")
    tops, bottoms = (SPORT_TOPS, SPORT_BOTTOMS) if sporty else (CASUAL_TOPS, CASUAL_BOTTOMS)
    shoes = SPORT_SHOES if sporty else ((0.2, 0.15, 0.12), (0.9, 0.9, 0.88), (0.1, 0.1, 0.1), (0.45, 0.33, 0.22))
    used = bibs if bibs is not None else set()
    order = list(range(len(tops)))
    rng.shuffle(order)
    people = []
    for i in range(count):
        bib = ""
        if kind == "runner" and pace_name == "race":
            while not bib or bib in used:
                bib = str(rng.randint(100, 2999))
            used.add(bib)
        people.append(PersonSpec(
            index=first_index + i, template=i % max(1, templates), kind=kind,
            scale=round(1.0 + rng.uniform(-0.04, 0.04) * (0.5 + variety), 4),
            top=_jitter(rng, tops[order[i % len(order)]], 0.15 + 0.2 * variety),
            bottom=_jitter(rng, bottoms[rng.randrange(len(bottoms))], 0.1),
            shoe=_jitter(rng, shoes[rng.randrange(len(shoes))], 0.1),
            hair_tone=GREY_HAIR if (older and i % max(1, templates) in older and rng.random() < 0.5)
            else HAIR_TONES[rng.randrange(len(HAIR_TONES))],
            skin_tint=round(rng.uniform(0.94, 1.06), 3),
            speed_factor=round(1.0 + rng.uniform(-0.04, 0.04), 4),
            phase=round(rng.random(), 4),
            sway=round(rng.uniform(0.01, 0.035) if kind != "cyclist" else rng.uniform(0.0, 0.02), 4),
            bib=bib))
    return people
