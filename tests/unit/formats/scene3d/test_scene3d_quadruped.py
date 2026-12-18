"""
The procedural four-legged animals (ANIM-1), without Blender:
  - the species table: every species and body plan builds a body with its bones, its skin weights (normalised),
    its coat attributes, two visible eyes, a jaw, ears and a tail, at its natural proportions;
  - the planned motion: feet planted while in stance (no sliding), within the leg's reach, the gait changing with the
    speed (walk, then trot or bound, then a run), a breathing idle when it stands, sitting when asked, blinking eyes
    and an opening mouth; the pose the planner writes is the one its forward kinematics reproduce;
  - the choice: any four-legged animal named without an animated model walks on the rig (never a statue), an unknown
    four-legged name falls back to the nearest body plan, a statue asked stays a statue, a colour asked is a
    natural coat, "procedural" skips any model; the person's library never lends a statue to a living animal.
"""

from __future__ import annotations

import math

import pytest

from engine.formats.scene3d import plan as plans
from engine.formats.scene3d.animals import fur_colour, rigged, wants_procedural, wants_statue
from engine.formats.scene3d.assets_user import clip_roles
from engine.formats.scene3d.blender_side.kits import quadruped_body as qb
from engine.formats.scene3d.blender_side.kits import quadruped_motion as qm
from engine.formats.scene3d.blender_side.kits.motion_math import q_conj, q_mul, q_rotate, v_add, v_sub
from engine.formats.scene3d.blender_side.kits.quadruped_species import (BODY_PLANS, NEAREST_PLAN_SPECIES, SPECIES,
                                                                        SPECIES_KEYS, plan_of, species)
from engine.formats.scene3d.capabilities import can_do
from engine.formats.scene3d.library import ITEMS, resolve
from engine.formats.scene3d.spec import parse_spec
from tests.unit.formats.scene3d.test_scene3d_user_library import _entry, _library

KITS = plans.available_kits()
FPS = 24
ASKED = ("cat", "dog", "fox", "rabbit", "mouse", "lion", "tiger", "leopard", "wolf", "bear", "deer")


# --------------------------------------------------------------------------------------------------------------------
# the species table
# --------------------------------------------------------------------------------------------------------------------

def test_the_table_holds_the_asked_species_and_every_plan_has_one():
    assert set(ASKED) <= set(SPECIES_KEYS)
    assert len(SPECIES_KEYS) >= 40
    assert set(NEAREST_PLAN_SPECIES) == set(BODY_PLANS)
    for plan, key in NEAREST_PLAN_SPECIES.items():
        assert plan_of(key) == plan
    for key in SPECIES_KEYS:
        assert species(key)["plan"] in BODY_PLANS
    with pytest.raises(KeyError):
        species("unicorn")


@pytest.mark.parametrize("key", SPECIES_KEYS)
def test_every_species_builds_a_whole_body(key):
    sp = species(key)
    body = qb.build(key, sp["size"], sp.get("color", (0.5, 0.5, 0.5)), uniform=True)
    names = {bone.name for bone in body.bones}
    assert {"hips", "jaw", "head"} <= names
    assert {f"{bone}.{side}" for bone in qb.FRONT_BONES for side in "LR"} <= names
    assert {f"{bone}.{side}" for bone in qb.HIND_BONES for side in "LR"} <= names
    assert any(name.startswith("tail") for name in names) and any(name.startswith("ear") for name in names)
    parts = {part.name for part in body.parts}
    assert {f"{eye}.{side}" for eye in ("eye", "iris", "pupil", "glint", "lid") for side in "LR"} <= parts
    assert {"jaw", "mouth", "tongue", "tail", "ear.L", "ear.R"} <= parts
    for part in body.parts:
        n = len(part.mesh[0])
        assert part.weights, part.name                                     # every part follows the skeleton
        assert set(part.weights) <= names
        for i in range(0, n, max(1, n // 7)):
            assert sum(w[i] for w in part.weights.values()) == pytest.approx(1.0, abs=1e-4)
        if part.material == "coat":
            assert {"under", "points", "tip", "plain", "coat_co"} <= set(part.attrs)
            assert len(part.attrs["coat_co"]) == n
    # natural proportions at the item's height: the length and width follow the height
    lo, hi = qb.natural_bounds(key)
    natural = [hi[i] - lo[i] for i in range(3)]
    assert body.size[0] / body.size[2] == pytest.approx(natural[0] / natural[2], rel=0.03)
    assert body.size[2] == pytest.approx(sp["size"][2], rel=0.03)


def test_the_table_sizes_agree_with_the_built_bodies():
    for key in SPECIES_KEYS:
        lo, hi = qb.natural_bounds(key)
        natural = [hi[i] - lo[i] for i in range(3)]
        size = species(key)["size"]
        assert size[0] / size[2] == pytest.approx(natural[0] / natural[2], rel=0.03), key
        assert ITEMS[key].group == "animal" and rigged(key)


# --------------------------------------------------------------------------------------------------------------------
# the planned motion
# --------------------------------------------------------------------------------------------------------------------

def _straight(speed: float, frames: int = 96):
    origins = [(speed * i / FPS, 0.0, 0.0) for i in range(frames)]
    return origins, [0.0] * frames, [speed] * frames


def _plan_motion(key: str, speed: float, motion: dict | None = None, frames: int = 96):
    body = qb.build(key, species(key)["size"], uniform=True)
    origins, yaws, speeds = _straight(speed, frames)
    return body, origins, qm.animate(body, origins, yaws, speeds, FPS, motion or {"kind": "walk"}, 3)


def _ball_world(body, keys, rig, origins, leg: str, frame: int):
    ball = body.joints[leg]["bones"][2]
    head, q = qm.forward(body, keys, frame, rig)[ball]
    local = v_add(head, q_rotate(q_mul(q, q_conj(rig.rest_q[ball])), v_sub(rig.bones[ball].tail, rig.bones[ball].head)))
    return (origins[frame][0] + local[0], origins[frame][1] + local[1], local[2])


def _foot_errors(body, origins, keys) -> tuple[float, float]:
    """(the worst distance of a planted foot from its planned place, the worst slide of a planted foot per frame)."""
    rig = qm.Rig(body)
    worst_fk = worst_slide = 0.0
    for leg in qm.LEGS:
        prev = None
        for f in range(keys.frames):
            world = _ball_world(body, keys, rig, origins, leg, f)
            if keys.stance[leg][f]:
                worst_fk = max(worst_fk, math.dist(world, keys.feet[leg][f]))
                if prev is not None and keys.stance[leg][f - 1]:
                    worst_slide = max(worst_slide, math.dist(world[:2], prev[:2]))
            prev = world
    return worst_fk, worst_slide


# its walking speed and the composer's run (motions.RUN_FACTOR) for the animals whose stride the frame rate can show
@pytest.mark.parametrize("key,factor", [(k, f) for k in ("cat", "dog", "fox", "horse", "bear", "deer", "lion", "wolf")
                                        for f in (1.0, 2.6)] + [("rabbit", 1.0), ("mouse", 1.0)])
def test_feet_stay_planted_and_within_reach(key, factor):
    body, origins, keys = _plan_motion(key, ITEMS[key].speed * factor)
    worst_fk, worst_slide = _foot_errors(body, origins, keys)
    height = body.size[2]
    assert worst_slide < 1e-3 * height                           # a planted foot does not slide
    assert worst_fk < 0.01 * height                              # the leg reaches the planted foot
    assert keys.reach_misses <= (3 if key in ("rabbit", "mouse") else 1)


def test_the_gait_follows_the_speed():
    slow = set(_plan_motion("dog", 0.6)[2].gait)
    fast = set(_plan_motion("dog", 6.0)[2].gait)
    still = set(_plan_motion("dog", 0.0, {"kind": "none"})[2].gait)
    assert "walk" in slow and not slow & {"gallop", "run", "bound"}
    assert fast & {"gallop", "run", "bound"}
    assert still == {"still"}
    hops = set(_plan_motion("rabbit", 1.2)[2].gait)
    assert hops == {"bound"}                                          # a rabbit bounds


def test_it_breathes_blinks_and_opens_its_mouth():
    body, _origins, keys = _plan_motion("cat", 0.0, {"kind": "none"}, frames=240)
    assert max(keys.lids) >= 0.99 and min(keys.lids) <= 0.01          # the eyes close and open again
    assert max(keys.jaw) > 10.0 and min(keys.jaw) < 1.0                # the mouth opens and closes
    breath = keys.ribs_scale
    assert max(breath) - min(breath) > 0.005                          # the chest moves
    tail = [q for q in keys.rotations[next(b.name for b in body.bones if b.name.startswith("tail"))]]
    assert max(abs(a[3] - b[3]) for a, b in zip(tail, tail[1:])) > 0.0 or len(set(tail)) > 1


def test_it_sits_when_asked():
    motion = {"kind": "sequence", "acts": [{"action": "sit", "t0": 0.5, "t1": 4.0}]}
    _body, _origins, keys = _plan_motion("cat", 0.0, motion, frames=96)
    assert max(keys.sit) > 0.9 and keys.sit[0] < 0.1
    assert can_do("cat", "sit") and can_do("fox", "sit")


# --------------------------------------------------------------------------------------------------------------------
# the choice: alive, never a statue
# --------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name,key", [("gatto", "cat"), ("chat tigré", "cat"), ("volpe", "fox"), ("Hase", "rabbit"),
                                      ("leopardo", "leopard"), ("elefante", "elephant"), ("procione", "raccoon"),
                                      ("animale a quattro zampe", "dog"), ("lupo", "wolf"), ("cervo", "deer")])
def test_names_resolve_to_a_rigged_species(name, key):
    found = resolve(name)
    assert found.key == key and rigged(found.key)


def test_procedural_and_statue_words():
    assert wants_procedural("gatto procedurale") and wants_procedural("procedural dog")
    assert not wants_procedural("gatto")
    assert wants_statue("statua di gatto") and wants_statue("cat figurine")
    assert not wants_statue("gatto nero")


def test_a_colour_asked_is_a_natural_coat():
    red = resolve("gatto rosso")
    assert red.color_asked
    ginger = fur_colour(red.color)
    assert ginger != tuple(red.color) and ginger[0] > ginger[1] > ginger[2]
    blue = (0.1, 0.2, 0.9)
    assert fur_colour(blue) == blue                                    # any other colour as asked


def _objects(plan: dict) -> dict:
    step = next(s["params"] for s in plan["steps"] if s["kit"] == "objects")
    return {item["id"]: item for item in step["objects"]}


def _plan(raw: dict, library_dir: str = ""):
    spec, _ = parse_spec({"seed": 3, "seconds": 4, **raw})
    return plans.build_plan(spec, engine="eevee", device="GPU", kits=KITS, library_dir=library_dir)[0]


def _one(plan: dict) -> dict:
    return next(iter(_objects(plan).values()))


def test_an_animal_without_a_model_walks_on_the_rig():
    cat = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto", "motion": "walk"}]}))
    assert cat["source"] == "procedural" and cat["rig"] == {"species": "cat", "color_asked": False}
    assert cat["motion"]
    ginger = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto rosso"}]}))
    assert ginger["rig"]["color_asked"] and ginger["color"] == [round(c, 4) for c in fur_colour(resolve("gatto rosso").color)]
    odd = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "capibara"}]}))
    assert odd["rig"]["species"] == "capybara"


def test_a_statue_asked_stays_still():
    statue = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "statua di gatto"}]}))
    assert "rig" not in statue


def _statue_library(tmp_path):
    statue = _entry(name="Concrete Cat Statue", tags=["cat", "statue", "concrete"], item="cat", query="cat",
                    source="polyhaven", attribution=False, licence="CC0 1.0 Universal", animations=[],
                    clip_roles={}, files={"glb": "polyhaven/cat/model.glb"}, approx_size_m=[0.2, 0.45, 0.4])
    return _library(tmp_path, {"polyhaven_cat_statue": statue})


def test_the_library_never_lends_a_statue_to_a_living_animal(tmp_path):
    library = _statue_library(tmp_path)
    alive = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto", "motion": "walk"}]},
                       library))
    assert "asset" not in alive and alive["rig"]["species"] == "cat"
    still = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "statua di gatto"}]}, library))
    assert still.get("asset", {}).get("id") == "polyhaven_cat_statue"


def test_the_persons_still_model_serves_a_still_animal_only(tmp_path):
    horse = _entry(name="Realistic Horse", tags=["horse"], item="horse", query="horse", animations=[], clip_roles={},
                   files={"glb": "sketchfab/horse/model.glb"}, approx_size_m=[0.6, 1.6, 2.4])
    library = _library(tmp_path, {"sketchfab_horse": horse})
    still = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo"}]}, library))
    assert still.get("asset", {}).get("id") == "sketchfab_horse"          # chosen by the person, it does not move
    walking = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "cavallo", "motion": "walk"}]},
                         library))
    assert "asset" not in walking and walking["rig"]["species"] == "horse"     # it would slide: alive on the rig
    cat = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto"}]}, _statue_library(tmp_path)))
    assert "asset" not in cat                                                   # a statue never, not even still


def test_an_animated_model_stays_preferred_unless_procedural_is_asked(tmp_path):
    clips = ["Cat_Idle", "Cat_Walk", "Cat_Run"]
    live = _entry(name="Animated Cat", tags=["cat", "animal"], item="cat", query="cat", animations=clips,
                  clip_roles=clip_roles(clips), files={"glb": "sketchfab/cat/model.glb"},
                  approx_size_m=[0.2, 0.45, 0.3])
    library = _library(tmp_path, {"sketchfab_cat": live})
    model = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto", "motion": "walk"}]}, library))
    assert model["asset"]["id"] == "sketchfab_cat" and "rig" not in model
    rig = _one(_plan({"environment": {"kind": "meadow"}, "objects": [{"what": "gatto procedurale", "motion": "walk"}]},
                     library))
    assert "asset" not in rig and rig["rig"]["species"] == "cat"


def test_sit_is_an_action_word():
    spec, _ = parse_spec({"objects": [{"what": "gatto", "motion": "si siede"}]})
    obj = spec.objects[0]
    assert "sit" in (obj.motion, *(a for a, _ in obj.sequence))
