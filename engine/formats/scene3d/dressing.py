"""
A room dressed so it reads as the room it is (pure Python, deterministic for a seed): the composer calls dress() for
a "room" setting, after the person's own objects are placed. Furniture and decor go along the walls the camera sees
(the back wall behind the subject, the side walls' far half), never between the camera and the subject, never on the
person's objects, with one style for the whole room. Only furniture and decor are added: never people, animals,
vehicles or anything else the person did not ask for.

    room_kind(request) -> "living_room" | "bedroom" | "kitchen" | "office" | "empty" | ""     from the request's words
    dress(stage, windows, placed, seed, index, kind="") -> Dressing(objects, textures, curtains, notes, kind)
    apply(steps, stage, windows, placed, seed, seconds, index, kind) -> notes     the dressing put into the plan's
        steps: the pieces into the objects step, the wall paint and the curtains into the setting step

ROOMS is the table of room kinds -> roles (what stands where); a role names its Poly Haven models (installed by the
owner's script, scene3d.assets_dir) best first, and the procedural library item that stands in without them. STYLES
picks, by the seed, the wall paint, the rug, the curtains' fabric and the order the models are tried in, so a room
does not mix a Chinese cabinet with a school chair. Nothing is downloaded.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field

from engine.formats.scene3d.layout_geometry import box_of, overlaps
from engine.formats.scene3d.library import ITEMS, family

CLEARANCE = 0.4          # metres kept free round the person's objects (and the camera's way to them)
WALL_GAP = 0.03          # between a piece and its wall


@dataclass(frozen=True)
class Role:
    name: str
    place: str                    # back, side, corner, floor, hang, beside:<role>; "back|side": the first that fits
    models: tuple[str, ...] = ()  # Poly Haven model ids, best first
    item: str = ""                # the library item drawn without the models ("" = left out then)
    covers: tuple[str, ...] = ()  # the person's own objects (library families) that make it unneeded


ROOMS: dict[str, tuple[Role, ...]] = {
    "living_room": (
        Role("rug", "floor", (), "rug", ("rug",)),
        Role("sofa", "back|side", ("sofa_02", "Sofa_01", "sofa_03", "chinese_sofa"), "sofa", ("sofa", "bed")),
        Role("floor lamp", "beside:sofa", (), "lamp_floor", ("lamp_floor",)),
        Role("armchair", "side", ("ArmChair_01", "modern_arm_chair_01", "mid_century_lounge_chair",
                                  "chinese_armchair"), "armchair", ("armchair",)),
        Role("side table", "beside:armchair", ("side_table_01", "side_table_tall_01", "chinese_tea_table"), ""),
        Role("shelf", "side", ("Shelf_01", "wooden_bookshelf_worn", "vintage_cabinet_01", "chinese_cabinet"),
             "shelf", ("shelf",)),
        Role("plant", "corner", ("potted_plant_01", "potted_plant_02"), "plant", ("plant",)),
        Role("picture", "hang", ("fancy_picture_frame_02", "hanging_picture_frame_01", "hanging_picture_frame_02",
                                 "fancy_picture_frame_01"), "painting", ("painting",)),
    ),
    "bedroom": (
        Role("rug", "floor", (), "rug", ("rug",)),
        Role("bed", "back|side", ("GothicBed_01", "old_bed_frame"), "bed", ("bed",)),
        Role("nightstand", "beside:bed", ("ClassicNightstand_01", "painted_wooden_nightstand"), "cabinet"),
        Role("chest of drawers", "side", ("drawer_cabinet", "painted_wooden_cabinet", "vintage_wooden_drawer_01"),
             "cabinet", ("cabinet",)),
        Role("chair", "side", ("GreenChair_01", "painted_wooden_chair_02", "Rockingchair_01"), "chair",
             ("chair", "armchair")),
        Role("plant", "corner", ("potted_plant_02", "potted_plant_01"), "plant", ("plant",)),
        Role("picture", "hang", ("hanging_picture_frame_02", "fancy_picture_frame_01"), "painting", ("painting",)),
    ),
    "kitchen": (
        Role("cabinet", "back|side", ("modern_wooden_cabinet", "painted_wooden_cabinet", "ClassicConsole_01"), "cabinet",
             ("cabinet",)),
        Role("stove", "beside:cabinet", ("electric_stove",), ""),
        Role("shelves", "side", ("steel_frame_shelves_02", "painted_wooden_cabinet_02"), "shelf", ("shelf",)),
        Role("stool", "side", ("bar_chair_round_01", "wooden_stool_01", "metal_stool_02"), "chair", ("chair",)),
        Role("plant", "corner", ("potted_plant_04", "potted_plant_02"), "plant", ("plant",)),
        Role("clock", "hang", ("wall_clock", "vintage_telephone_wall_clock"), "clock", ("clock",)),
    ),
    "office": (
        Role("rug", "floor", (), "rug", ("rug",)),
        Role("desk", "back|side", ("metal_office_desk", "SchoolDesk_01", "WoodenTable_03"), "table", ("table",)),
        Role("chair", "beside:desk", ("modern_arm_chair_01", "GreenChair_01"), "chair", ("chair", "armchair")),
        Role("shelves", "side", ("Shelf_01", "steel_frame_shelves_01", "wooden_bookshelf_worn"), "shelf",
             ("shelf",)),
        Role("plant", "corner", ("potted_plant_01", "potted_plant_02"), "plant", ("plant",)),
        Role("floor lamp", "corner", (), "lamp_floor", ("lamp_floor",)),
        Role("picture", "hang", ("hanging_picture_frame_01", "fancy_picture_frame_02"), "painting", ("painting",)),
    ),
}
STYLES = (
    {"name": "warm", "walls": ("beige_wall_001", "beige_wall_002"), "wall_color": (0.74, 0.66, 0.56),
     "rug_color": (0.45, 0.12, 0.08), "rug": ("quatrefoil_jacquard_fabric", "floral_jacquard"),
     "curtains": ("cotton_jersey", "polar_fleece"), "curtain_color": (0.86, 0.8, 0.7)},
    {"name": "calm", "walls": ("plaster_grey_04", "beige_wall_001"), "wall_color": (0.66, 0.68, 0.64),
     "rug_color": (0.2, 0.25, 0.3), "rug": ("poly_wool_herringbone", "floral_jacquard"),
     "curtains": ("crepe_georgette", "cotton_jersey"), "curtain_color": (0.7, 0.78, 0.78)},
)
ROOM_WORDS = (   # (kind, words): the first kind whose words the request holds; English, Italian, French, Spanish,
    # German
    ("empty", r"\b(?:empty|bare|vuot[aoie]|spoglia|vide|vac[ií]a|leer(?:e[nr]?)?)\b"),
    ("bedroom", r"bedroom|camera da letto|stanza da letto|chambre(?: à coucher)?|dormitorio|schlafzimmer"),
    ("kitchen", r"kitchen|cucina|cuisine|cocina|k[üu]che"),
    ("office", r"\b(?:office|study|ufficio|studiolo|bureau|oficina|despacho|b[üu]ro|arbeitszimmer)\b"),
    ("living_room", r"living|lounge|soggiorno|salotto|\bsala\b|salon|sal[oó]n|wohnzimmer"),
)


@dataclass
class Dressing:
    objects: list[dict] = field(default_factory=list)      # instances for the objects step (as compose._instance)
    textures: dict = field(default_factory=dict)            # surface -> texture pick for the setting (the walls)
    curtains: dict = field(default_factory=dict)            # {"color", "texture"} for the setting kit
    notes: list[str] = field(default_factory=list)
    kind: str = ""


def room_kind(request: str) -> str:
    """The room the request names ("" when it names none: a room is dressed as a living room)."""
    text = (request or "").lower()
    for kind, pattern in ROOM_WORDS:
        if re.search(pattern, text):
            return kind
    return ""


def _model(index, ids: tuple[str, ...]) -> tuple[str, dict, tuple] | None:
    """The first of these Poly Haven models that is installed: (id, files, real size)."""
    if index is None:
        return None
    for asset_id in ids:
        asset = index.assets.get(asset_id)
        if not isinstance(asset, dict) or asset.get("type") != "model":
            continue
        gltf = (asset.get("files") or {}).get("gltf")
        dims = tuple(float(v) for v in asset.get("dimensions_m") or () if isinstance(v, (int, float)))
        if isinstance(gltf, str) and gltf and len(dims) == 3 and all(v > 0 for v in dims):
            return asset_id, {"gltf": gltf}, dims
    return None


def _texture(index, ids: tuple[str, ...]) -> dict | None:
    if index is None:
        return None
    for asset_id in ids:
        asset = index.assets.get(asset_id)
        if isinstance(asset, dict) and asset.get("type") == "texture":
            files = {k: v for k, v in (asset.get("files") or {}).items()
                     if k in ("diffuse", "normal", "rough") and isinstance(v, str)}
            if "diffuse" in files:
                return {"pack": "polyhaven", "id": asset_id, "kind": "texture", "files": dict(sorted(files.items()))}
    return None


class _Room:
    """The free floor and wall of one room while it is dressed."""

    def __init__(self, stage, windows: list[dict], placed: list, motions: dict | None = None):
        self.walls = stage.walls
        self.ceiling = stage.ceiling or 2.7
        self.windows = windows
        self.taken = [self._grown(_swept(p, (motions or {}).get(p.id))) for p in placed]
        self.decor: list[tuple] = []
        mids = [((p.box[0] + p.box[3]) / 2, (p.box[1] + p.box[4]) / 2) for p in placed if p.support == ""]
        x0, y0, x1, y1 = self.walls
        self.focus = (sum(m[0] for m in mids) / len(mids), sum(m[1] for m in mids) / len(mids)) if mids else \
            ((x0 + x1) / 2, (y0 + y1) / 2)

    @staticmethod
    def _grown(box):
        return (box[0] - CLEARANCE, box[1] - CLEARANCE, -1.0, box[3] + CLEARANCE, box[4] + CLEARANCE, 99.0)

    def _clear_of_windows(self, box) -> bool:
        x0, y0, x1, y1 = self.walls
        for window in self.windows:
            cx, cy, cz = window["centre"]
            w, h = window["size"]
            if box[5] <= cz - h / 2 + 0.02:                  # below the sill
                continue
            if window["wall"] == "back" and box[4] > y1 - 0.7 and box[0] < cx + w / 2 + 0.1 and \
                    box[3] > cx - w / 2 - 0.1:
                return False
            if window["wall"] == "left" and box[0] < x0 + 0.7 and box[1] < cy + w / 2 + 0.1 and \
                    box[4] > cy - w / 2 - 0.1:
                return False
        return True

    def free(self, box) -> bool:
        x0, y0, x1, y1 = self.walls
        if box[0] < x0 or box[1] < y0 or box[3] > x1 or box[4] > y1 or box[5] > self.ceiling - 0.05:
            return False
        if box[1] < (y0 + y1) / 2 - 0.15 * (y1 - y0):          # the camera's half of the room stays clear
            return False
        if any(overlaps(box, other) for other in self.taken + [d[0] for d in self.decor]):
            return False
        return self._clear_of_windows(box)

    def candidates(self, place: str, size, rng: random.Random, beside=None):
        """(location, yaw) to try for a piece of this size."""
        w, d, h = size
        x0, y0, x1, y1 = self.walls
        fx = self.focus[0]
        if place == "back":
            for k in range(0, 14):
                for sign in ((1, -1) if k else (1,)):
                    yield (fx + sign * k * 0.25, y1 - d / 2 - WALL_GAP, 0.0), 0.0
        elif place == "side":
            sides = [(x1 - d / 2 - WALL_GAP, -90.0), (x0 + d / 2 + WALL_GAP, 90.0)]
            rng.shuffle(sides)
            for x, yaw in sides:
                for k in range(0, 12):
                    yield (x, y1 - w / 2 - 0.15 - k * 0.2, 0.0), yaw
        elif place == "corner":
            corners = [(x1 - w / 2 - 0.08, -45.0), (x0 + w / 2 + 0.08, 45.0)]
            rng.shuffle(corners)
            for x, yaw in corners:
                for k in range(0, 6):
                    yield (x, y1 - d / 2 - 0.08 - k * 0.2, 0.0), 0.0
        elif place.startswith("beside") and beside is not None:
            bx0, by0, _bz0, bx1, by1, _bz1 = beside[0]
            yaw = beside[1]
            if abs(yaw) < 1:                                 # along the back wall: left or right of it
                for x in (bx1 + 0.08 + w / 2, bx0 - 0.08 - w / 2):
                    yield (x, y1 - d / 2 - WALL_GAP, 0.0), 0.0
            else:                                            # along a side wall: nearer the back, then further
                x = (bx0 + bx1) / 2
                for y in (by1 + 0.08 + w / 2, by0 - 0.08 - w / 2):
                    yield (x, y, 0.0), yaw
        elif place == "hang":
            for anchor in [d_[1] for d_ in self.decor if d_[2] in ("sofa", "bed", "desk", "cabinet")] + [fx]:
                z = 1.75 - h / 2 if h < 1.0 else 1.2
                for k in range(0, 8):
                    for sign in ((1, -1) if k else (1,)):
                        yield (anchor + sign * k * 0.3, y1 - d / 2 - 0.01, z), 0.0

    def hang_free(self, box) -> bool:
        """A picture on the wall: clear of windows and of other pictures, above what stands under it."""
        if not self._clear_of_windows((box[0], box[1], box[2], box[3], box[4], box[5])):
            return False
        x0, y0, x1, y1 = self.walls
        if box[0] < x0 + 0.1 or box[3] > x1 - 0.1:
            return False
        if any(overlaps(box, other) for other in self.taken):    # a clock or a shelf the person asked for
            return False
        for other, _x, _name, hung in self.decor:
            if overlaps(box, other):
                return False
            if not hung and box[2] < other[5] + 0.2 and box[0] < other[3] and other[0] < box[3] and \
                    other[4] > y1 - 0.8:
                return False
        return True


def _swept(p, motion: dict | None) -> tuple:
    """The space an object takes over the whole clip: its box, grown by the box its centre moves in (a walk's loop,
    a drive's lane, an orbit's circle; validator.centres), so no piece of furniture stands in its way."""
    if not motion:
        return p.box
    from engine.formats.scene3d.validator import centres

    c = centres(p, motion)
    reach = max(p.size[0], p.size[1]) / 2             # it turns as it goes: its longest side, whichever way it faces
    h = p.size[2]
    return (min(p.box[0], c[0] - reach), min(p.box[1], c[1] - reach), min(p.box[2], c[2] - h / 2),
            max(p.box[3], c[3] + reach), max(p.box[4], c[4] + reach), max(p.box[5], c[5] + h / 2))


def dress(stage, windows: list[dict], placed: list, seed: int, index=None, kind: str = "",
          motions: dict | None = None) -> Dressing:
    """The furniture and decor of a room (see the module docstring); an empty Dressing outside a room."""
    out = Dressing(kind=kind or "living_room")
    if stage.kind != "room" or not stage.walls or kind == "empty":
        return out
    rng = random.Random(f"{seed}:dressing")
    style = STYLES[seed % len(STYLES)]
    asked = {family(p.key) for p in placed} | {p.key for p in placed}
    room = _Room(stage, windows, placed, motions)
    wall = _texture(index, style["walls"])
    if wall:
        out.textures["wall"] = wall
    out.curtains = {"color": list(style["curtain_color"]), **({"texture": t} if (t := _texture(
        index, style["curtains"])) else {})}
    rug = _texture(index, style["rug"])
    style = {**style, "rug_texture": rug} if rug else style
    names: dict[str, tuple] = {}
    made = []
    for role in ROOMS[out.kind]:
        if asked & set(role.covers):
            continue
        model = _model(index, role.models[seed % 2:] + role.models[:seed % 2]) if role.models else None
        if model is None and not role.item:
            continue
        size = model[2] if model else ITEMS[role.item].size
        if role.place == "floor":
            spot = _rug_spot(room, size)
            if spot is None:
                continue
            location, yaw, size = spot
        else:
            beside = names.get(role.place.split(":", 1)[1]) if role.place.startswith("beside:") else None
            if role.place.startswith("beside:") and beside is None:
                continue
            found = _spot(room, role.place, size, rng, beside)
            if found is None:
                continue
            location, yaw, box = found
            room.decor.append((box, location[0], role.name, role.place == "hang"))
            names[role.name] = (box, yaw)
        out.objects.append(_instance(role, len(made), location, yaw, size, model, style))
        made.append(role.name)
    if made:
        out.notes.append(f"room dressed as a {out.kind.replace('_', ' ')}: {', '.join(made)}")
    return out


def apply(steps: list[dict], stage, windows: list[dict], placed: list, seed: int, seconds: float, index=None,
          kind: str = "", motions: dict | None = None) -> list[str]:
    """The room's dressing put into the composer's steps (one call from compose.compose_steps); `motions` (by object
    id) keeps the furniture out of every moving thing's way."""
    found = dress(stage, windows, placed, seed, index, kind, motions)
    if not (found.objects or found.textures or found.curtains):
        return found.notes
    setting = next((step for step in steps if step["kit"] == "setting"), None)
    if setting is not None:
        textures = setting["params"].setdefault("textures", {})
        textures.update(found.textures)
        setting["params"]["curtains"] = found.curtains
    if found.objects:
        objects = next((step for step in steps if step["kit"] == "objects"), None)
        if objects is None:
            objects = {"kit": "objects", "params": {"stage": stage.as_plan(), "objects": [], "seconds": seconds,
                                                    "textures": {}, "snippets": {}}}
            steps.append(objects)
        objects["params"]["objects"].extend(found.objects)
    return found.notes


def _spot(room: _Room, places: str, size, rng: random.Random, beside):
    """The first free (location, yaw, box) for a piece: its places in order ("back|side": the back wall, else a side
    wall when the person's objects stand too near the back)."""
    for place in places.split("|"):
        for location, yaw in room.candidates(place, size, rng, beside):
            box = box_of(location, size, yaw)
            if room.hang_free(box) if place == "hang" else room.free(box):
                return location, yaw, box
    return None


def _rug_spot(room: _Room, size):
    """A rug under the person's objects (flat: it may lie under them), turned with the room, inside the walls."""
    x0, y0, x1, y1 = room.walls
    w, d, h = size
    w, d = min(w, (x1 - x0) - 1.2), min(d, (y1 - y0) - 1.2)
    if w < 0.8 or d < 0.6:
        return None
    cx = min(x1 - 0.6 - w / 2, max(x0 + 0.6 + w / 2, room.focus[0]))
    cy = min(y1 - 0.6 - d / 2, max(y0 + 0.6 + d / 2, room.focus[1]))
    return (round(cx, 3), round(cy, 3), 0.0), 0.0, (w, d, h)


def _instance(role: Role, number: int, location, yaw: float, size, model, style) -> dict:
    """One piece as the objects kit takes it (compose._instance's form), marked as decor."""
    key = role.item or "primitive"
    item = ITEMS[key]
    color = style["rug_color"] if key == "rug" else item_rgb(key)
    data = {"id": f"decor_{role.name.replace(' ', '_')}_{number + 1}", "key": key,
            "size": [round(v, 4) for v in size], "location": [round(v, 4) for v in location], "yaw": round(yaw, 3),
            "color": [round(c, 4) for c in color], "material": item.material, "relation": "", "support": "",
            "snap": False, "forward_deg": -90.0, "source": "asset" if model else "procedural", "decor": True}
    if key == "rug" and style.get("rug_texture"):
        data["texture"] = style["rug_texture"]
    if model:
        data["asset"] = {"pack": "polyhaven", "id": model[0], "kind": "model", "files": model[1],
                         "dims": [round(v, 4) for v in model[2]]}
    if item.light and not model:
        data["light"] = round(item.light, 3)
    return data


def item_rgb(key: str) -> tuple:
    from engine.formats.scene3d.library import item_color

    return item_color(key)
