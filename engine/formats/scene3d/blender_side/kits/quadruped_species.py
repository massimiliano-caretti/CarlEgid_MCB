"""
The four-legged animals of the procedural rig, as DATA (pure Python, no bpy; the engine reads it too: library.ITEMS
takes every species as an item, animals.py picks the nearest one for a name it does not know).

A species is a body plan (BODY_PLANS: the skeleton's proportions, the head, the ears, the eyes, the tail, the feet,
the gaits, the voice) with a few values of its own on top, and a coat. Lengths are in withers heights (the top of the
shoulders is 1.0, the ground 0), x forward, z up; the builder (quadruped_body.py) makes the animal at these
proportions and fits it to the item's size, which is the species' "size" (metres: length with the tail, depth,
height to the top of the head or the ears) and agrees with the proportions (a test checks it).

    species(key) -> dict        the full description of one species (its plan merged under its own values)
    SPECIES                     key -> its own values ("plan", "size", "speed", "coat", overrides)
    PLAN_OF                     key -> body plan; NEAREST plan for a name the engine only knows as "four-legged"

Coats: {"base": rgb, "under": rgb (belly, chest, inside of the legs; None: the base a little paler), "pattern":
"solid" | "tabby" | "stripes" | "spots" | "rosettes", "mark": rgb (the pattern's colour), "points": rgb or None
(lower legs, ear backs: a fox's black socks), "tip": rgb or None (the tail's tip), "keep": the pattern stays when a
colour is asked (a tiger is striped in any colour)}. Colours are linear RGB.
"""

from __future__ import annotations

from functools import lru_cache

# ---- colours (linear RGB) -------------------------------------------------------------------------------------------
GREY_TABBY = (0.16, 0.15, 0.14)
TAWNY = (0.42, 0.25, 0.10)
GOLD = (0.55, 0.30, 0.08)
FOX_RED = (0.55, 0.16, 0.035)
WOLF_GREY = (0.24, 0.22, 0.20)
BROWN = (0.16, 0.08, 0.035)
DARK_BROWN = (0.06, 0.035, 0.02)
DEER_BROWN = (0.30, 0.15, 0.06)
CREAM = (0.70, 0.62, 0.50)
WHITE = (0.78, 0.77, 0.74)
NEAR_BLACK = (0.02, 0.018, 0.016)
MOUSE_GREY = (0.22, 0.20, 0.19)
PINK = (0.62, 0.30, 0.28)
SANDY = (0.48, 0.36, 0.20)


def _coat(base, under=None, pattern="solid", mark=NEAR_BLACK, points=None, tip=None, keep=False) -> dict:
    return {"base": base, "under": under, "pattern": pattern, "mark": mark, "points": points, "tip": tip,
            "keep": keep}


# a big cat's tail: hanging in a J at a walk, out behind at a run, low at rest, a slow sway
BIG_CAT_TAIL = {"walk": (-15.0, 45.0), "run": (0.0, 10.0), "idle": (-30.0, 45.0), "wag": ("sway", 0.4, 10.0)}


# ---- body plans -----------------------------------------------------------------------------------------------------
# trunk: rump to the point of the shoulder; chest: depth of the body at the withers; wide: width / depth; tuck: the
# waist's depth / the chest's; croup: the top of the hips (withers 1). neck: (length, degrees above level). head:
# (length, muzzle share, skull width / length, depth / length). eyes: (radius / head length, degrees outwards, iris
# rgb, pupil "slit" | "round" | "bar"). ears: (shape "pointed" | "round" | "floppy" | "long" | "leaf", length,
# width, degrees outwards). tail: (length, base radius, tip radius, carry degrees above level, curl degrees at the
# tip, bushy factor). legs: leg radius (withers), "paw" | "hoof", "digitigrade" | "plantigrade" | "unguligrade".
# front / hind: the joints at rest (x from the shoulder / hip joint, z) of the elbow, the wrist (hock), the ball of
# the foot, the toe tip. gaits: the gait for a walk, a quick pace, a run (walk, trot, gallop, bound, pace). voice:
# how the mouth moves ("meow", "pant", "chew", "roar", "nibble"). sits: whether it sits on its haunches.
BODY_PLANS: dict[str, dict] = {
    "feline": {
        "trunk": 1.32, "chest": 0.50, "wide": 1.00, "tuck": 0.80, "croup": 1.02,
        "neck": (0.30, 42.0), "head": (0.44, 0.26, 0.86, 0.80),
        "eyes": (0.125, 14.0, (0.42, 0.50, 0.06), "slit"),
        "ears": ("pointed", 0.20, 0.17, 16.0),
        "tail": (1.15, 0.065, 0.045, 8.0, 30.0, 1.0),
        "tail_pose": {"walk": (72.0, -40.0), "run": (15.0, 10.0), "idle": (12.0, 35.0), "wag": ("sway", 0.45, 12.0)},
        "leg_r": 0.075, "foot": "paw", "stance": "digitigrade",
        "shoulder": (0.0, 0.66), "front": ((-0.16, 0.400), (-0.02, 0.120), (0.01, 0.035), (0.07, 0.020)),
        "hip": (0.0, 0.70), "hind": ((0.13, 0.43), (-0.08, 0.20), (0.02, 0.035), (0.08, 0.02)),
        "gaits": ("walk", "trot", "gallop"), "voice": "meow", "sits": True, "whiskers": True,
        "nose": PINK, "claws": False,
    },
    "canine": {
        "trunk": 1.15, "chest": 0.48, "wide": 0.80, "tuck": 0.68, "croup": 0.98,
        "neck": (0.34, 40.0), "head": (0.54, 0.46, 0.58, 0.62),
        "eyes": (0.10, 22.0, (0.16, 0.07, 0.02), "round"),
        "ears": ("floppy", 0.22, 0.14, 20.0),
        "tail": (0.62, 0.06, 0.03, 20.0, 10.0, 1.0),
        "tail_pose": {"walk": (38.0, 10.0), "run": (12.0, 0.0), "idle": (28.0, 10.0), "wag": ("wag", 3.0, 26.0)},
        "leg_r": 0.065, "foot": "paw", "stance": "digitigrade",
        "shoulder": (0.0, 0.64), "front": ((-0.17, 0.380), (-0.02, 0.110), (0.01, 0.035), (0.07, 0.020)),
        "hip": (0.0, 0.68), "hind": ((0.14, 0.42), (-0.09, 0.19), (0.02, 0.035), (0.08, 0.02)),
        "gaits": ("walk", "trot", "gallop"), "voice": "pant", "sits": True, "whiskers": False,
        "nose": NEAR_BLACK,
    },
    "ursine": {
        "trunk": 1.55, "chest": 0.62, "wide": 1.00, "tuck": 0.98, "croup": 0.96,
        "neck": (0.32, 18.0), "head": (0.46, 0.38, 0.72, 0.70),
        "eyes": (0.075, 18.0, (0.08, 0.04, 0.02), "round"),
        "ears": ("round", 0.10, 0.11, 25.0),
        "tail": (0.10, 0.05, 0.035, 10.0, 0.0, 1.0),
        "tail_pose": {"walk": (10.0, 0.0), "run": (15.0, 0.0), "idle": (5.0, 0.0), "wag": ("flick", 0.3, 5.0)},
        "leg_r": 0.12, "foot": "paw", "stance": "plantigrade",
        "shoulder": (0.0, 0.62), "front": ((-0.15, 0.360), (-0.02, 0.100), (0.02, 0.040), (0.10, 0.025)),
        "hip": (0.0, 0.64), "hind": ((0.12, 0.38), (-0.06, 0.12), (0.10, 0.04), (0.18, 0.025)),
        "gaits": ("walk", "pace", "gallop"), "voice": "roar", "sits": True, "whiskers": False,
        "nose": NEAR_BLACK,
    },
    "cervid": {
        "trunk": 1.05, "chest": 0.46, "wide": 0.70, "tuck": 0.85, "croup": 1.04,
        "neck": (0.62, 55.0), "head": (0.44, 0.50, 0.46, 0.55),
        "eyes": (0.10, 62.0, (0.06, 0.035, 0.02), "bar"),
        "ears": ("leaf", 0.22, 0.11, 45.0),
        "tail": (0.14, 0.05, 0.03, 15.0, 0.0, 1.0),
        "leg_r": 0.042, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.70), "front": ((-0.15, 0.460), (-0.03, 0.220), (-0.01, 0.060), (0.03, 0.000)),
        "hip": (0.0, 0.74), "hind": ((0.12, 0.50), (-0.12, 0.30), (0.02, 0.06), (0.06, 0.0)),
        "gaits": ("walk", "trot", "gallop"), "voice": "chew", "sits": False, "whiskers": False,
        "nose": NEAR_BLACK,
    },
    "equine": {
        "trunk": 1.08, "chest": 0.47, "wide": 0.80, "tuck": 0.95, "croup": 1.0,
        "neck": (0.72, 48.0), "head": (0.62, 0.58, 0.36, 0.45),
        "eyes": (0.075, 60.0, (0.05, 0.03, 0.02), "bar"),
        "ears": ("leaf", 0.15, 0.07, 18.0),
        "tail": (0.62, 0.07, 0.09, -25.0, 0.0, 1.8),
        "leg_r": 0.048, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.68), "front": ((-0.15, 0.460), (-0.03, 0.240), (0.00, 0.060), (0.04, 0.000)),
        "hip": (0.0, 0.72), "hind": ((0.12, 0.50), (-0.12, 0.30), (0.03, 0.06), (0.07, 0.0)),
        "gaits": ("walk", "trot", "gallop"), "voice": "chew", "sits": False, "whiskers": False, "mane": True,
        "nose": NEAR_BLACK,
    },
    "bovine": {
        "trunk": 1.30, "chest": 0.56, "wide": 0.95, "tuck": 1.05, "croup": 1.0,
        "neck": (0.36, 20.0), "head": (0.50, 0.44, 0.50, 0.52),
        "eyes": (0.075, 58.0, (0.05, 0.03, 0.02), "bar"),
        "ears": ("leaf", 0.14, 0.08, 80.0),
        "tail": (0.75, 0.035, 0.03, -70.0, 0.0, 1.0),
        "leg_r": 0.07, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.64), "front": ((-0.14, 0.420), (-0.03, 0.200), (-0.01, 0.060), (0.03, 0.000)),
        "hip": (0.0, 0.70), "hind": ((0.10, 0.46), (-0.10, 0.26), (0.02, 0.06), (0.06, 0.0)),
        "gaits": ("walk", "trot", "gallop"), "voice": "chew", "sits": False, "whiskers": False, "horns": True,
        "nose": PINK,
    },
    "ovine": {
        "trunk": 1.18, "chest": 0.56, "wide": 1.00, "tuck": 1.0, "croup": 1.0,
        "neck": (0.32, 40.0), "head": (0.40, 0.42, 0.50, 0.58),
        "eyes": (0.09, 60.0, (0.45, 0.32, 0.05), "bar"),
        "ears": ("leaf", 0.14, 0.07, 70.0),
        "tail": (0.20, 0.06, 0.04, -60.0, 0.0, 1.4),
        "leg_r": 0.05, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.64), "front": ((-0.14, 0.420), (-0.03, 0.200), (-0.01, 0.050), (0.02, 0.000)),
        "hip": (0.0, 0.68), "hind": ((0.10, 0.46), (-0.10, 0.25), (0.02, 0.05), (0.05, 0.0)),
        "gaits": ("walk", "trot", "gallop"), "voice": "chew", "sits": False, "whiskers": False,
        "nose": NEAR_BLACK,
    },
    "suine": {
        "trunk": 1.45, "chest": 0.62, "wide": 1.00, "tuck": 1.02, "croup": 1.0,
        "neck": (0.15, 10.0), "head": (0.50, 0.42, 0.62, 0.62),
        "eyes": (0.06, 40.0, (0.08, 0.05, 0.03), "round"),
        "ears": ("floppy", 0.16, 0.14, 30.0),
        "tail": (0.16, 0.03, 0.02, 30.0, 180.0, 1.0),
        "leg_r": 0.07, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.56), "front": ((-0.13, 0.340), (-0.03, 0.160), (-0.01, 0.050), (0.02, 0.000)),
        "hip": (0.0, 0.60), "hind": ((0.08, 0.38), (-0.08, 0.20), (0.02, 0.05), (0.05, 0.0)),
        "gaits": ("walk", "trot", "gallop"), "voice": "chew", "sits": True, "whiskers": False, "snout": True,
        "nose": PINK,
    },
    "camelid": {
        "trunk": 1.10, "chest": 0.42, "wide": 0.78, "tuck": 0.92, "croup": 1.0,
        "neck": (0.95, 75.0), "head": (0.40, 0.45, 0.48, 0.55),
        "eyes": (0.11, 55.0, (0.05, 0.03, 0.02), "bar"),
        "ears": ("leaf", 0.22, 0.08, 10.0),
        "tail": (0.20, 0.05, 0.04, -20.0, 0.0, 1.4),
        "leg_r": 0.045, "foot": "hoof", "stance": "unguligrade",
        "shoulder": (0.0, 0.70), "front": ((-0.15, 0.460), (-0.03, 0.220), (0.00, 0.050), (0.05, 0.000)),
        "hip": (0.0, 0.74), "hind": ((0.12, 0.50), (-0.12, 0.28), (0.03, 0.05), (0.08, 0.0)),
        "gaits": ("walk", "pace", "gallop"), "voice": "chew", "sits": False, "whiskers": False,
        "nose": NEAR_BLACK,
    },
    "lagomorph": {
        "trunk": 1.40, "chest": 0.78, "wide": 0.95, "tuck": 1.0, "croup": 1.38,
        "neck": (0.14, 35.0), "head": (0.62, 0.30, 0.70, 0.78),
        "eyes": (0.12, 68.0, (0.07, 0.04, 0.025), "round"),
        "ears": ("long", 0.78, 0.20, 14.0),
        "tail": (0.16, 0.10, 0.10, 35.0, 0.0, 2.2),
        "leg_r": 0.08, "foot": "paw", "stance": "plantigrade",
        "shoulder": (0.0, 0.58), "front": ((-0.13, 0.340), (-0.01, 0.100), (0.03, 0.035), (0.09, 0.020)),
        "hip": (0.0, 0.88), "hind": ((0.26, 0.56), (-0.12, 0.10), (0.24, 0.035), (0.34, 0.02)),
        "gaits": ("bound", "bound", "bound"), "voice": "nibble", "sits": True, "whiskers": True,
        "nose": PINK,
    },
    "rodent": {
        "trunk": 1.85, "chest": 0.78, "wide": 1.00, "tuck": 1.0, "croup": 1.28,
        "neck": (0.10, 15.0), "head": (0.78, 0.48, 0.62, 0.62),
        "eyes": (0.10, 58.0, (0.02, 0.015, 0.012), "round"),
        "ears": ("round", 0.30, 0.30, 35.0),
        "tail": (2.20, 0.06, 0.012, 5.0, -20.0, 1.0),
        "leg_r": 0.08, "foot": "paw", "stance": "plantigrade",
        "shoulder": (0.0, 0.56), "front": ((-0.14, 0.320), (-0.01, 0.100), (0.04, 0.035), (0.11, 0.020)),
        "hip": (0.0, 0.70), "hind": ((0.20, 0.42), (-0.10, 0.10), (0.18, 0.035), (0.30, 0.02)),
        "gaits": ("walk", "trot", "bound"), "voice": "nibble", "sits": True, "whiskers": True,
        "nose": PINK,
    },
}

# ---- species --------------------------------------------------------------------------------------------------------
# key -> plan, size (m: length with the tail, depth, height), speed (m/s of a walk), the coat, and values of the plan
# it changes. "like": another species whose values it starts from (a puma is a leopard without spots, a size up).
SPECIES: dict[str, dict] = {
    # felines
    "cat": {"plan": "feline", "size": (0.663, 0.114, 0.31), "speed": 0.6,
            "coat": _coat(GREY_TABBY, CREAM, "tabby", (0.025, 0.022, 0.02))},
    "lion": {"plan": "feline", "tail_pose": BIG_CAT_TAIL, "size": (2.31, 0.614, 1.25), "speed": 1.2, "trunk": 1.45,
             "head": (0.42, 0.34, 0.78, 0.78),
             "eyes": (0.09, 12.0, (0.40, 0.24, 0.05), "round"), "ears": ("round", 0.10, 0.12, 25.0),
             "tail": (0.85, 0.05, 0.04, -40.0, 40.0, 1.0), "leg_r": 0.09, "voice": "roar", "mane": True,
             "tuft": True, "coat": _coat(TAWNY, CREAM, "solid", tip=NEAR_BLACK), "whiskers": False},
    "tiger": {"plan": "feline", "tail_pose": BIG_CAT_TAIL, "size": (2.32, 0.478, 1.12), "speed": 1.2, "trunk": 1.55,
              "head": (0.42, 0.32, 0.82, 0.78), "eyes": (0.085, 12.0, (0.45, 0.30, 0.04), "round"),
              "ears": ("round", 0.10, 0.11, 25.0), "tail": (0.95, 0.055, 0.045, -30.0, 40.0, 1.0), "leg_r": 0.09,
              "voice": "roar", "coat": _coat(GOLD, WHITE, "stripes", NEAR_BLACK, tip=NEAR_BLACK, keep=True),
              "whiskers": False},
    "leopard": {"plan": "feline", "tail_pose": BIG_CAT_TAIL, "size": (1.84, 0.331, 0.82), "speed": 1.0, "trunk": 1.5,
                "head": (0.40, 0.30, 0.84, 0.78), "eyes": (0.10, 12.0, (0.45, 0.42, 0.06), "round"),
                "ears": ("round", 0.11, 0.11, 22.0), "tail": (1.25, 0.05, 0.04, -20.0, 50.0, 1.0), "leg_r": 0.08,
                "voice": "roar", "coat": _coat(GOLD, CREAM, "rosettes", NEAR_BLACK, keep=True), "whiskers": False},
    "cheetah": {"like": "leopard", "size": (1.97, 0.367, 0.95), "speed": 1.3, "trunk": 1.30, "chest": 0.46,
                "tuck": 0.62, "head": (0.34, 0.28, 0.84, 0.78),
                "coat": _coat(GOLD, CREAM, "spots", NEAR_BLACK, keep=True)},
    "puma": {"like": "leopard", "size": (1.9, 0.344, 0.85), "coat": _coat(SANDY, CREAM, "solid", tip=DARK_BROWN)},
    "panther": {"like": "leopard", "coat": _coat(NEAR_BLACK, None, "solid")},
    "jaguar": {"like": "leopard", "size": (1.84, 0.349, 0.82), "leg_r": 0.09},
    "lynx": {"like": "cat", "size": (0.876, 0.236, 0.62), "speed": 0.9, "ears": ("pointed", 0.22, 0.14, 10.0),
             "tail": (0.18, 0.05, 0.045, 20.0, 0.0, 1.2), "leg_r": 0.085,
             "coat": _coat(SANDY, CREAM, "spots", (0.08, 0.05, 0.03))},
    # canines
    "dog": {"plan": "canine", "size": (1.27, 0.285, 0.68), "speed": 1.1,
            "coat": _coat(BROWN, (0.42, 0.30, 0.18), "solid")},
    "wolf": {"plan": "canine", "size": (1.54, 0.267, 0.92), "speed": 1.3, "trunk": 1.2,
             "ears": ("pointed", 0.22, 0.16, 12.0), "tail": (0.62, 0.08, 0.06, -25.0, 10.0, 2.0),
             "tail_pose": {"walk": (-10.0, 10.0), "run": (0.0, 0.0), "idle": (-25.0, 15.0), "wag": ("sway", 0.6, 8.0)},
             "eyes": (0.09, 20.0, (0.50, 0.36, 0.05), "round"),
             "coat": _coat(WOLF_GREY, (0.55, 0.52, 0.48), "solid", tip=NEAR_BLACK)},
    "fox": {"plan": "canine", "size": (0.96, 0.161, 0.48), "speed": 1.0, "trunk": 1.45, "chest": 0.50,
            "head": (0.56, 0.52, 0.62, 0.55), "ears": ("pointed", 0.30, 0.20, 14.0),
            "tail": (0.95, 0.07, 0.05, -15.0, 15.0, 2.6), "eyes": (0.10, 22.0, (0.55, 0.30, 0.04), "slit"),
            "tail_pose": {"walk": (-5.0, 15.0), "run": (5.0, 0.0), "idle": (-15.0, 20.0), "wag": ("sway", 0.6, 9.0)},
            "leg_r": 0.06, "whiskers": True,
            "coat": _coat(FOX_RED, WHITE, "solid", points=NEAR_BLACK, tip=WHITE, keep=True)},
    "coyote": {"like": "wolf", "size": (1.24, 0.214, 0.74), "coat": _coat(SANDY, CREAM, "solid", tip=NEAR_BLACK)},
    "jackal": {"like": "coyote", "size": (1.04, 0.18, 0.62)},
    "hyena": {"like": "wolf", "size": (1.46, 0.29, 0.95), "croup": 0.82, "ears": ("round", 0.14, 0.14, 20.0),
              "tail": (0.30, 0.05, 0.05, -40.0, 0.0, 1.6), "coat": _coat(SANDY, CREAM, "spots", DARK_BROWN)},
    # bears
    "bear": {"plan": "ursine", "size": (2.66, 0.786, 1.28), "speed": 1.0, "coat": _coat(BROWN, None, "solid")},
    "polar_bear": {"like": "bear", "size": (2.95, 0.872, 1.42), "coat": _coat(WHITE, None, "solid")},
    "panda": {"like": "bear", "size": (1.97, 0.583, 0.95), "speed": 0.6,
              "coat": _coat(WHITE, None, "solid", points=NEAR_BLACK, keep=True)},
    # deer and other hoofed animals
    "deer": {"plan": "cervid", "size": (1.25, 0.502, 1.55), "speed": 1.2, "antlers": True,
             "coat": _coat(DEER_BROWN, (0.72, 0.62, 0.50), "solid", tip=WHITE)},
    "reindeer": {"like": "deer", "size": (1.33, 0.534, 1.65), "coat": _coat((0.30, 0.25, 0.20), WHITE, "solid")},
    "moose": {"like": "deer", "size": (2.02, 0.787, 2.4), "head": (0.56, 0.58, 0.40, 0.48), "coat":
              _coat(DARK_BROWN, None, "solid")},
    "antelope": {"like": "deer", "size": (1.37, 0.341, 1.3), "antlers": False, "horns": True,
                 "coat": _coat(SANDY, WHITE, "solid")},
    "goat": {"plan": "ovine", "size": (1.35, 0.411, 1), "speed": 1.0, "horns": True, "eyes":
             (0.09, 60.0, (0.50, 0.38, 0.06), "bar"), "coat": _coat(WHITE, None, "solid")},
    "horse": {"plan": "equine", "size": (3.04, 0.454, 2), "speed": 1.5, "coat": _coat(BROWN, None, "solid",
                                                                                     tip=NEAR_BLACK)},
    "donkey": {"like": "horse", "size": (2.16, 0.324, 1.55), "speed": 1.1, "ears": ("leaf", 0.32, 0.10, 15.0),
               "coat": _coat((0.25, 0.22, 0.20), CREAM, "solid")},
    "zebra": {"like": "horse", "size": (2.81, 0.42, 1.85), "coat": _coat(WHITE, None, "stripes", NEAR_BLACK,
                                                                       keep=True)},
    "cow": {"plan": "bovine", "size": (2.84, 0.676, 1.62), "speed": 1.0,
            "coat": _coat(WHITE, None, "spots", NEAR_BLACK, keep=True)},
    "bison": {"like": "cow", "size": (3.32, 0.793, 1.9), "coat": _coat(DARK_BROWN, None, "solid"), "croup": 0.82},
    "sheep": {"plan": "ovine", "size": (1.48, 0.451, 0.98), "speed": 0.9, "wool": True,
              "coat": _coat(CREAM, None, "solid")},
    "pig": {"plan": "suine", "size": (1.68, 0.48, 0.82), "speed": 0.9, "coat": _coat(PINK, None, "solid")},
    "boar": {"like": "pig", "size": (1.88, 0.539, 0.92), "coat": _coat(DARK_BROWN, None, "solid")},
    "llama": {"plan": "camelid", "size": (1.46, 0.292, 1.85), "speed": 1.0, "wool": True,
              "coat": _coat(CREAM, None, "solid")},
    "camel": {"like": "llama", "size": (2.73, 0.432, 2.2), "neck": (0.75, 40.0), "hump": True,
              "coat": _coat(SANDY, None, "solid"), "wool": False},
    "giraffe": {"plan": "cervid", "size": (4.1, 0.514, 4.9), "speed": 1.2, "neck": (2.3, 62.0),
                "ears": ("leaf", 0.12, 0.06, 45.0), "horns": True, "tail": (0.55, 0.04, 0.03, -50.0, 0.0, 1.0),
                "coat": _coat((0.55, 0.34, 0.12), CREAM, "spots", (0.22, 0.10, 0.03), keep=True)},
    # rabbits, rodents
    "rabbit": {"plan": "lagomorph", "size": (0.469, 0.158, 0.38), "speed": 0.8,
               "coat": _coat((0.30, 0.22, 0.15), (0.75, 0.72, 0.68), "solid", tip=WHITE)},
    "hare": {"like": "rabbit", "size": (0.622, 0.215, 0.55), "ears": ("long", 0.95, 0.18, 14.0)},
    "mouse": {"plan": "rodent", "size": (0.125, 0.0212, 0.045), "speed": 0.35,
              "coat": _coat(MOUSE_GREY, (0.55, 0.52, 0.50), "solid")},
    "rat": {"like": "mouse", "size": (0.25, 0.0425, 0.09), "speed": 0.5, "ears": ("round", 0.20, 0.22, 35.0)},
    "hamster": {"like": "mouse", "size": (0.154, 0.0435, 0.07), "speed": 0.25,
                "tail": (0.12, 0.03, 0.02, 0.0, 0.0, 1.0), "coat": _coat(GOLD, WHITE, "solid")},
    "squirrel": {"like": "mouse", "size": (0.241, 0.0915, 0.22), "speed": 0.8,
                 "tail": (1.9, 0.20, 0.22, 70.0, -120.0, 3.0), "ears": ("pointed", 0.26, 0.18, 10.0),
                 "coat": _coat((0.40, 0.14, 0.04), CREAM, "solid")},
    "hedgehog": {"like": "mouse", "size": (0.263, 0.0746, 0.12), "speed": 0.3,
                 "tail": (0.08, 0.03, 0.02, 0.0, 0.0, 1.0), "spines": True,
                 "coat": _coat((0.20, 0.15, 0.10), (0.45, 0.38, 0.30), "solid")},
    # animals with no body of their own: the nearest plan, their size and coat (an elephant walks as a big bovine)
    "raccoon": {"like": "fox", "size": (0.821, 0.153, 0.42), "speed": 0.7, "ears": ("round", 0.18, 0.18, 25.0),
                "tail": (0.62, 0.08, 0.07, -10.0, 10.0, 1.8),
                "coat": _coat((0.25, 0.23, 0.21), (0.45, 0.43, 0.40), "stripes", NEAR_BLACK)},
    "badger": {"like": "bear", "size": (0.664, 0.196, 0.32), "speed": 0.6,
               "coat": _coat((0.30, 0.29, 0.28), WHITE, "solid", points=NEAR_BLACK)},
    "otter": {"like": "rat", "size": (0.913, 0.18, 0.3), "speed": 0.8, "tail": (1.5, 0.12, 0.03, 0.0, 0.0, 1.0),
              "coat": _coat(DARK_BROWN, (0.30, 0.22, 0.15), "solid")},
    "ferret": {"like": "rat", "size": (0.417, 0.0708, 0.15), "speed": 0.7, "coat": _coat(CREAM, None, "solid",
                                                                                     points=DARK_BROWN)},
    "beaver": {"like": "rat", "size": (0.872, 0.208, 0.35), "speed": 0.5, "tail": (0.8, 0.10, 0.12, -10.0, 0.0, 1.6),
               "coat": _coat(BROWN, None, "solid")},
    "guinea_pig": {"like": "hamster", "size": (0.263, 0.0746, 0.12), "speed": 0.3,
                   "coat": _coat((0.50, 0.30, 0.12), WHITE, "solid")},
    "capybara": {"like": "pig", "size": (1.26, 0.363, 0.62), "speed": 0.7, "snout": False,
                 "coat": _coat((0.30, 0.20, 0.10), None, "solid")},
    "elephant": {"like": "cow", "size": (6.37, 2.31, 3.2), "speed": 1.2, "horns": False,
                 "ears": ("floppy", 0.45, 0.40, 60.0), "coat": _coat((0.25, 0.24, 0.23), None, "solid")},
    "rhino": {"like": "bison", "size": (3.16, 0.751, 1.8), "speed": 1.0, "croup": 0.95,
              "coat": _coat((0.28, 0.27, 0.26), None, "solid")},
    "hippo": {"like": "pig", "size": (3.24, 0.937, 1.6), "speed": 0.8, "snout": False,
              "coat": _coat((0.30, 0.24, 0.24), (0.45, 0.30, 0.30), "solid")},
    "pony": {"like": "horse", "size": (2.05, 0.307, 1.35), "speed": 1.2, "coat": _coat(CREAM, None, "solid")},
}

# the plan of a name the engine knows only as some four-legged animal ("quadrupede", "four-legged creature")
NEAREST_PLAN_SPECIES = {"feline": "cat", "canine": "dog", "ursine": "bear", "cervid": "deer", "equine": "horse",
                        "bovine": "cow", "ovine": "sheep", "suine": "pig", "camelid": "llama",
                        "lagomorph": "rabbit", "rodent": "mouse"}
DEFAULT_SPECIES = "dog"


@lru_cache(maxsize=None)
def _merged(key: str) -> tuple:
    own = SPECIES[key]
    if "like" in own:
        base = dict(_merged(own["like"]))
    else:
        base = dict(BODY_PLANS[own["plan"]])
        base["plan"] = own["plan"]
    for name, value in own.items():
        if name != "like":
            base[name] = value
    base["key"] = key
    return tuple(sorted(base.items()))


def species(key: str) -> dict:
    """The full description of a species: its plan's values under its own (KeyError for an unknown key)."""
    return dict(_merged(key))


def plan_of(key: str) -> str:
    return species(key)["plan"]


SPECIES_KEYS = tuple(SPECIES)
