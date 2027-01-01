"""
People made with MakeHuman (MPFB2) inside Blender, light enough for a crowd (runs inside Blender only).

A TEMPLATE is one MPFB body built from a people_catalog.BodySpec: macro shape, "game_engine" rig, the lightest
body proxy (1.6k vertices; the full 13k-vertex base mesh at "high" quality), skin, eyes, eyebrows, hair, a garment
and shoes. Its clothes get our own materials (people_materials: no logos), its textures are scaled down to the
quality's size. A PERSON is the template itself (the first one) or a copy that SHARES every mesh and the armature
data (linked duplicates: no extra mesh memory) with its own pose, colours (object properties read by the
materials), size and timing.

MPFB is enabled here when Blender was started with --factory-startup (bpy.ops.preferences.addon_enable on
"bl_ext.user_default.mpfb", 0.14 s); without the extension the kit reports it and draws no people.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from . import people_materials as materials
from .people_catalog import BodySpec, PersonSpec, to_linear
from .people_mesh import chest_front, top_bottom_slots

MPFB_MODULE = "bl_ext.user_default.mpfb"
PROXY = {"male": "male1591", "female": "female1605"}       # the lightest MakeHuman body proxies (CC0)
EYES = "low-poly"


def mpfb():
    """(HumanService, TargetService, LocationService) of MPFB, enabling the extension if needed."""
    import importlib

    import bpy
    if MPFB_MODULE not in bpy.context.preferences.addons:
        try:
            bpy.ops.preferences.addon_enable(module=MPFB_MODULE)
        except (RuntimeError, ImportError, ModuleNotFoundError) as error:
            raise RuntimeError(f"MakeHuman (MPFB) is not installed in this Blender: {error}") from error
    try:
        human = importlib.import_module(MPFB_MODULE + ".services.humanservice").HumanService
        target = importlib.import_module(MPFB_MODULE + ".services.targetservice").TargetService
        location = importlib.import_module(MPFB_MODULE + ".services.locationservice").LocationService
    except (ImportError, AttributeError, TypeError) as error:
        raise RuntimeError(f"MakeHuman (MPFB) could not be loaded: {error}") from error
    return human, target, location


def data_dir() -> str:
    return mpfb()[2].get_user_data()


def available_assets() -> dict[str, set[str]]:
    """Which skins, hair, clothes, eyebrows and proxies are installed (folder names)."""
    root = data_dir()
    out = {}
    for kind in ("skins", "hair", "clothes", "eyebrows", "proxymeshes"):
        folder = os.path.join(root, kind)
        out[kind] = {n for n in os.listdir(folder) if os.path.isdir(os.path.join(folder, n))} \
            if os.path.isdir(folder) else set()
    return out


@dataclass
class Template:
    spec: BodySpec
    rig: object
    meshes: dict[str, object]                     # role -> mesh object (body, eyes, eyebrows, hair, garment, shoes)
    rest_rows: list[dict]                         # the rig at rest, for motion_retarget.TargetRest
    chest: tuple[float, float, float] | None      # front of the chest (armature space), for the bib
    build_seconds: float = 0.0
    polygons: int = 0
    sole_z: float = 0.0                           # lowest shoe point at rest (the skeleton's ground is z = 0)
    notes: list[str] = field(default_factory=list)


def _asset(root: str, kind: str, name: str, ext: str) -> str:
    return os.path.join(root, kind, name, f"{name}.{ext}")


def _rest_rows(rig) -> list[dict]:
    return [{"name": b.name, "parent": b.parent.name if b.parent else None, "head": tuple(b.head_local),
             "tail": tuple(b.tail_local), "matrix": [tuple(r[:3]) for r in b.matrix_local.to_3x3()]}
            for b in rig.data.bones]


def _garment_slots(garment, waist_z: float, top, bottom) -> list[int]:
    mesh = garment.data
    polygons = [list(p.vertices) for p in mesh.polygons]
    vertices = [tuple(v.co) for v in mesh.vertices]
    slots = top_bottom_slots(polygons, vertices, waist_z)
    garment.data.materials.clear()
    garment.data.materials.append(top)
    garment.data.materials.append(bottom)
    mesh.polygons.foreach_set("material_index", slots)
    return slots


def build_template(spec: BodySpec, quality: str, cache_dir: str, collection) -> Template:
    """One MPFB body for `spec`, light and logo-free, its objects moved into `collection`."""
    import bpy
    human, target_service, _location = mpfb()
    root = data_dir()
    started = time.perf_counter()
    before = set(bpy.data.objects)
    macro = target_service.get_default_macro_info_dict()
    macro.update(spec.macro)
    body = human.create_human(macro_detail_dict=macro, feet_on_ground=True)
    rig = human.add_builtin_rig(body, "game_engine")
    rig = rig or body.parent
    garment_subdiv = 0 if quality == "preview" else 1
    proxy = None
    if quality != "high":
        proxy = human.add_mhclo_asset(_asset(root, "proxymeshes", PROXY[spec.gender], "proxy"), body,
                                      asset_type="Proxymeshes", subdiv_levels=garment_subdiv)
    skin_type = "ENHANCED_SSS" if quality == "high" else "MAKESKIN"
    human.set_character_skin(_asset(root, "skins", spec.skin, "mhmat"), body, bodyproxy=proxy, skin_type=skin_type)
    meshes = {"body": proxy or body}
    meshes["eyes"] = human.add_mhclo_asset(_asset(root, "eyes", EYES, "mhclo"), body, asset_type="Eyes",
                                           subdiv_levels=0)
    meshes["eyebrows"] = human.add_mhclo_asset(_asset(root, "eyebrows", spec.eyebrows, "mhclo"), body,
                                               asset_type="Eyebrows", subdiv_levels=0)
    meshes["hair"] = human.add_mhclo_asset(_asset(root, "hair", spec.hair, "mhclo"), body, asset_type="Hair",
                                           subdiv_levels=0)
    meshes["garment"] = human.add_mhclo_asset(_asset(root, "clothes", spec.garment, "mhclo"), body,
                                              asset_type="Clothes", subdiv_levels=garment_subdiv)
    meshes["shoes"] = human.add_mhclo_asset(_asset(root, "clothes", spec.shoes, "mhclo"), body,
                                            asset_type="Clothes", subdiv_levels=0)
    if proxy is not None:
        bpy.data.objects.remove(body)              # the proxy carries the skin: the 19k-vertex base mesh goes
    else:
        target_service.bake_targets(body)          # no per-frame shape-key mixing
    rest = _rest_rows(rig)
    bones = {row["name"]: row for row in rest}
    waist = bones["spine_01"]["head"][2] if "spine_01" in bones else 0.95
    px = materials.TEXTURE_PX.get(quality, 1024)
    folder = os.path.join(root, "clothes", spec.garment)
    ao = os.path.join(folder, f"{spec.garment}_ao.png")
    normal = os.path.join(folder, f"{spec.garment}_normal.png")
    ao_image = materials.scaled_image(ao, px, cache_dir) if os.path.isfile(ao) else None
    normal_image = materials.scaled_image(normal, px, cache_dir, non_color=True) \
        if quality != "preview" and os.path.isfile(normal) else None
    top = materials.fabric(f"ce_top.{spec.garment}", "ce_top", ao_image, normal_image)
    bottom = materials.fabric(f"ce_bottom.{spec.garment}", "ce_bottom", ao_image, normal_image, sheen=0.04)
    slots = _garment_slots(meshes["garment"], waist, top, bottom)
    meshes["shoes"].data.materials.clear()
    meshes["shoes"].data.materials.append(materials.shoe())
    chest = None
    if "spine_03" in bones and "neck_01" in bones:
        low, high = bones["spine_03"]["head"][2] + 0.02, bones["neck_01"]["head"][2] - 0.12
        garment = meshes["garment"].data
        chest = chest_front([tuple(v.co) for v in garment.vertices], slots,
                            [list(p.vertices) for p in garment.polygons], low, max(high, low + 0.05))
    used = {slot.material for obj in meshes.values() for slot in obj.material_slots if slot.material}
    materials.downscale_material_images(used, px, cache_dir)
    for role in ("body", "hair"):
        for slot in meshes[role].material_slots:
            if slot.material and not slot.material.get("ce_tinted"):
                gain = materials.mean_brightness(slot.material) if role == "hair" else 1.0
                materials.tint(slot.material, "ce_skin" if role == "body" else "ce_hair",
                               "HAIR" if role == "hair" else "MULTIPLY", gain=1.0 / max(gain, 0.05))
                slot.material["ce_tinted"] = True
    for obj in set(bpy.data.objects) - before:
        for owner in list(obj.users_collection):
            owner.objects.unlink(obj)
        collection.objects.link(obj)
    rig.name = f"actor_{spec.key}.rig"
    for role, obj in meshes.items():
        obj.name = f"actor_{spec.key}.{role}"
    polygons = sum(len(obj.data.polygons) for obj in meshes.values())
    shoes = meshes["shoes"]
    sole = min((shoes.matrix_world @ v.co).z for v in shoes.data.vertices) - rig.matrix_world.translation.z
    return Template(spec=spec, rig=rig, meshes=meshes, rest_rows=rest, chest=chest,
                    build_seconds=time.perf_counter() - started, polygons=polygons, sole_z=sole)


def dress(meshes: dict[str, object], person: PersonSpec) -> None:
    """The person's colours (sRGB palettes -> linear), read by the shared materials through object properties."""
    for obj in meshes.values():
        obj["ce_top"] = to_linear(person.top)
        obj["ce_bottom"] = to_linear(person.bottom)
        obj["ce_shoe"] = to_linear(person.shoe)
        obj["ce_hair"] = to_linear(person.hair_tone)
        obj["ce_skin"] = [person.skin_tint] * 3


def make_person(template: Template, person: PersonSpec, collection, reuse: bool) -> tuple[object, dict]:
    """(rig, meshes) of one person: the template's own objects when reuse is True, else linked copies of them."""
    if reuse:
        rig, meshes = template.rig, dict(template.meshes)
    else:
        rig = template.rig.copy()                   # shares the armature data; its own pose and animation
        rig.animation_data_clear()
        collection.objects.link(rig)
        meshes = {}
        for role, source in template.meshes.items():
            obj = source.copy()                     # shares the mesh data and the materials
            collection.objects.link(obj)
            obj.parent = rig
            for modifier in obj.modifiers:
                if modifier.type == "ARMATURE":
                    modifier.object = rig
            meshes[role] = obj
    rig.name = f"actor_{person.index:02d}_{person.kind}.rig"
    for role, obj in meshes.items():
        obj.name = f"actor_{person.index:02d}_{person.kind}.{role}"
    rig.scale = (person.scale,) * 3
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
    dress(meshes, person)
    return rig, meshes


def add_bib(rig, chest: tuple[float, float, float], number: str, collection, materials_cache: dict) -> list:
    """A race bib (white plane + black number) on the chest, carried by the upper spine bone."""
    import bpy
    from mathutils import Matrix, Vector
    bone = rig.data.bones.get("spine_03")
    if bone is None or not number:
        return []
    if "bib_mesh" not in materials_cache:
        mesh = bpy.data.meshes.new("ce_bib")
        w, h = 0.11, 0.085
        mesh.from_pydata([(-w, 0, -h), (w, 0, -h), (w, 0, h), (-w, 0, h)], [], [(0, 1, 2, 3)])
        mesh.materials.append(materials.plain("ce_bib_paper", (0.92, 0.92, 0.9), roughness=0.85))
        materials_cache["bib_mesh"] = mesh
        materials_cache["bib_ink"] = materials.plain("ce_bib_ink", (0.02, 0.02, 0.02), roughness=0.6)
    bib = bpy.data.objects.new(f"{rig.name[:-4]}.bib", materials_cache["bib_mesh"])
    collection.objects.link(bib)
    text_data = bpy.data.curves.new(f"{rig.name[:-4]}.bibtext", "FONT")
    text_data.body = number
    text_data.size = 0.075
    text_data.align_x, text_data.align_y = "CENTER", "CENTER"
    text_data.materials.append(materials_cache["bib_ink"])
    text = bpy.data.objects.new(f"{rig.name[:-4]}.bibnumber", text_data)
    collection.objects.link(text)
    text.parent = bib
    text.rotation_euler = (1.5708, 0.0, 0.0)        # standing in the bib's plane, readable from the front (-Y)
    text.location = (0.0, -0.002, -0.005)
    world = Matrix.Translation(Vector((chest[0], chest[1] - 0.012, chest[2])))
    tail = bone.matrix_local @ Matrix.Translation(Vector((0.0, bone.length, 0.0)))
    bib.parent = rig
    bib.parent_type = "BONE"
    bib.parent_bone = bone.name
    bib.matrix_parent_inverse = tail.inverted()
    bib.matrix_basis = world
    return [bib, text]
