"""
Which installed model stands in for an object of the composer (compose.py), or none (the procedural builder draws
it): the person's own library first (assets_user.py: what fetch_3d_asset downloaded after their OK), then Poly Haven
(assets.py), then the Quaternius packs (assets_quaternius.py). Pure Python and deterministic for a seed.

    asset_for(index, found, name, seed, holds, shelf, library) -> (asset for the plan or None, size, note)
"""

from __future__ import annotations

from engine.formats.scene3d.animals import rigged, wants_procedural, wants_statue
from engine.formats.scene3d.assets import Index
from engine.formats.scene3d.assets_quaternius import WANTS, Shelf
from engine.formats.scene3d.assets_user import Library
from engine.formats.scene3d.library import ITEMS, STRAIGHT_OF, Resolved, item_color, normalise


def _builder_only(found: Resolved, holds: frozenset) -> bool:
    """Where the layout needs the builder's exact surfaces (holds: the relations other objects have with it): a
    seat's top, a container's inside, the room under a table; and a variant (blue fins, a double tail)."""
    item = ITEMS[found.key]
    return "in" in holds or "under" in holds or ("on" in holds and item.top < 0.95) or bool(item.inner) \
        or bool(found.variant)


def asset_for(index: Index | None, found: Resolved, name: str, seed: int, holds: frozenset = frozenset(),
              shelf: Shelf | None = None, library: Library | None = None,
              still: bool = False) -> tuple[dict | None, tuple, str]:
    """
    (asset for the plan or None, the size to use, a note): an installed model stands in for the builder. A library
    item takes only a model named like it (a cup is never a tea set tagged "cup") and of a size close to its own; a
    name the library does not know takes the best name or tag match. A material asked for must be in the model's
    name or tags (a "round wooden table" is never the marble coffee table: assets.MATERIAL_TAGS), else the builder
    draws it of that material. The procedural builder stays where the person asked for a colour or a material other
    than the item's own (the model has its own; a Quaternius car's paint or fish takes a colour), and where
    the layout needs its exact surfaces. The person's library first (a model they chose for the item), then Poly
    Haven, then the Quaternius packs (the only ones with animals: animated, they swim, walk and run). A living
    four-legged animal takes only a model that moves (never a statue, a toy or a model with no animation: the
    procedural rig draws it alive, animals.py), and none at all when the name asks for the procedural one. still:
    the object does not move in the scene, so a model of the person's own library that has no animation (and is no
    statue or toy) may stand in for the animal they chose it for.
    """
    if index is None and shelf is None and library is None:
        return None, found.size, ""
    item = ITEMS[found.key]
    made_of = found.material if found.material_asked else ""     # a model must be of the material asked
    if found.key == "primitive":
        got = library.named(name, seed, made_of) if library is not None else None
        if got is not None:
            return got[0].as_plan(), got[1] or found.size, f"{name}: your library's model {got[0].id}"
        pick = index.model([normalise(name)], seed, material=made_of) if index is not None else None
        if pick is None and shelf is not None:
            got = shelf.named(name, seed, made_of)
            if got is not None:
                return got[0].as_plan(), got[1], f"{name}: Quaternius model {got[0].id} (CC0)"
        if pick is None:
            return None, found.size, ""
        size = tuple(round(v, 4) for v in pick.dims) if pick.dims and all(v > 0 for v in pick.dims) else found.size
        return pick.as_plan(), size, f"{name}: Poly Haven model {pick.id} (CC0)"
    if _builder_only(found, holds) or found.material != item.material:
        return None, found.size, ""             # (a material asked for: the builder draws it so)
    alive = rigged(found.key) and not wants_statue(name)      # a living animal: never a statue (animals.py)
    if alive and wants_procedural(name):
        return None, found.size, ""             # the procedural animal on its rig, asked by name
    recoloured = found.color != item_color(found.key)
    # a round table is never a rectangular model: the shape asked (or the item's own) must be in its name or tags
    shape = found.shape or ("round" if found.key in STRAIGHT_OF else "")
    if library is not None and not recoloured:
        got = library.for_item(found.key, found.size, seed, name, made_of, shape, alive=alive, still=still)
        if got is not None:
            return got[0].as_plan(), got[1], ""
    if index is not None and item.asset_ok and item.terms and not recoloured:
        pick = index.model(list(item.terms), seed, named_only=True, near=item.size, shape=shape, material=made_of)
        if pick is not None:
            size = found.size
            if pick.dims and all(v > 0 for v in pick.dims):
                scale = max(found.size) / max(item.size)
                size = tuple(round(v * scale, 4) for v in pick.dims)
            return pick.as_plan(), size, ""
    if shelf is None or shape:
        return None, found.size, ""
    asked = recoloured or found.color_asked
    takes = asked and bool(getattr(WANTS.get(found.key), "recolour", ""))
    if asked and not takes:
        return None, found.size, ""
    got = shelf.for_item(found.key, found.size, seed, name, found.color if takes else None, made_of)
    if got is None:
        return None, found.size, ""
    return got[0].as_plan(), got[1], ""
