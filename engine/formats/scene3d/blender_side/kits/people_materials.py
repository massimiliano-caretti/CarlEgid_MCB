"""
Materials of the people (runs inside Blender; bpy is imported inside the functions).

  - fabric:   our own cloth material (colour from the object's "ce_top" / "ce_bottom" property, so one material
              serves every person wearing that garment; the garment's AO map gives the folds; never the original
              diffuse texture, some of which carry a logo);
  - shoes:    colour from "ce_shoe", a darker sole by height, a fine bump;
  - tints:    the MPFB skin and hair materials get a multiply by "ce_skin" / "ce_hair" (per-person variety);
  - textures: copies scaled down to the quality's size, cached as PNG in <job_dir>/cache/textures (made once per
              job, reused by every body that wears the same asset); the full-size originals are released.
"""

from __future__ import annotations

import hashlib
import os

TEXTURE_PX = {"preview": 512, "standard": 1024, "high": 2048}


def _bpy():
    import bpy
    return bpy


def scaled_image(path: str, max_px: int, cache_dir: str, non_color: bool = False):
    """A copy of the image at most max_px wide, cached on disk; the original when it is small enough."""
    bpy = _bpy()
    stat = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}|{stat.st_mtime_ns}|{stat.st_size}|{max_px}".encode()).hexdigest()[:12]
    stem = os.path.splitext(os.path.basename(path))[0]
    out = os.path.join(cache_dir, f"{stem}_{max_px}_{key}.png")
    if os.path.isfile(out):
        image = bpy.data.images.load(out, check_existing=True)
    else:
        image = bpy.data.images.load(path, check_existing=False)
        width, height = image.size
        if max(width, height) > max_px:
            factor = max_px / max(width, height)
            image.scale(max(1, round(width * factor)), max(1, round(height * factor)))
            os.makedirs(cache_dir, exist_ok=True)
            image.filepath_raw = out
            image.file_format = "PNG"
            image.save()
        image.name = f"ce_{stem}_{max_px}"
    if non_color:
        image.colorspace_settings.name = "Non-Color"
    return image


def downscale_material_images(materials, max_px: int, cache_dir: str) -> int:
    """Swap every big image of these materials for its cached smaller copy; returns how many were swapped."""
    bpy = _bpy()
    swapped, seen = 0, {}
    for material in materials:
        if not material or not material.use_nodes:
            continue
        for node in material.node_tree.nodes:
            image = getattr(node, "image", None)
            if node.type != "TEX_IMAGE" or image is None or not image.filepath:
                continue
            path = bpy.path.abspath(image.filepath)
            if not os.path.isfile(path):
                continue
            if path not in seen:
                non_color = image.colorspace_settings.name != "sRGB"
                seen[path] = scaled_image(path, max_px, cache_dir, non_color)
            if seen[path] is not image:
                node.image = seen[path]
                swapped += 1
                if image.users == 0:
                    bpy.data.images.remove(image)
    return swapped


def _attribute(nodes, name: str, location):
    node = nodes.new("ShaderNodeAttribute")
    node.attribute_type = "OBJECT"
    node.attribute_name = name
    node.location = location
    return node


def fabric(name: str, prop: str, ao_image=None, normal_image=None, sheen: float = 0.08, roughness: float = 0.78):
    """A cloth material whose colour is the object's `prop` (r, g, b) darkened in the folds by the AO map."""
    bpy = _bpy()
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    colour = _attribute(nodes, prop, (-700, 300))
    shade = colour.outputs["Color"]
    if ao_image is not None:
        tex = nodes.new("ShaderNodeTexImage")
        tex.image, tex.location = ao_image, (-700, 0)
        mix = nodes.new("ShaderNodeMix")
        mix.data_type, mix.blend_type, mix.location = "RGBA", "MULTIPLY", (-400, 200)
        mix.inputs["Factor"].default_value = 0.85
        links.new(colour.outputs["Color"], mix.inputs["A"])
        links.new(tex.outputs["Color"], mix.inputs["B"])
        shade = mix.outputs["Result"]
    links.new(shade, bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = roughness
    if "Specular IOR Level" in bsdf.inputs:           # cloth reflects little: dark tights stay dark
        bsdf.inputs["Specular IOR Level"].default_value = 0.2
    if "Sheen Weight" in bsdf.inputs:                # a little: a white sheen turns dark tights grey
        bsdf.inputs["Sheen Weight"].default_value = sheen
        links.new(shade, bsdf.inputs["Sheen Tint"])
    if normal_image is not None:
        tex = nodes.new("ShaderNodeTexImage")
        tex.image, tex.location = normal_image, (-700, -300)
        normal = nodes.new("ShaderNodeNormalMap")
        normal.location = (-400, -300)
        normal.inputs["Strength"].default_value = 0.8
        links.new(tex.outputs["Color"], normal.inputs["Color"])
        links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
    return material


def shoe(name: str = "ce_shoe"):
    """Running-shoe material: the object's "ce_shoe" colour, a dark sole (by the undeformed height: "Generated"
    coordinates, so the sole stays the sole when the foot lifts), a fine bump."""
    bpy = _bpy()
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = nodes.get("Principled BSDF")
    colour = _attribute(nodes, "ce_shoe", (-800, 300))
    coords = nodes.new("ShaderNodeTexCoord")
    coords.location = (-1000, 0)
    split = nodes.new("ShaderNodeSeparateXYZ")
    split.location = (-800, 0)
    links.new(coords.outputs["Generated"], split.inputs["Vector"])
    ramp = nodes.new("ShaderNodeMapRange")
    ramp.location = (-600, 0)
    ramp.inputs["From Min"].default_value, ramp.inputs["From Max"].default_value = 0.13, 0.19
    links.new(split.outputs["Z"], ramp.inputs["Value"])
    mix = nodes.new("ShaderNodeMix")
    mix.data_type, mix.location = "RGBA", (-400, 200)
    mix.inputs["A"].default_value = (0.03, 0.03, 0.035, 1.0)
    links.new(ramp.outputs["Result"], mix.inputs["Factor"])
    links.new(colour.outputs["Color"], mix.inputs["B"])
    links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 0.55
    noise = nodes.new("ShaderNodeTexNoise")
    noise.location = (-600, -300)
    noise.inputs["Scale"].default_value = 400.0
    bump = nodes.new("ShaderNodeBump")
    bump.location = (-300, -300)
    bump.inputs["Strength"].default_value = 0.15
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    return material


def mean_brightness(material) -> float:
    """Average brightness of the material's first image where it is opaque (alpha > 0.5); 0.5 when unknown."""
    import numpy
    for node in material.node_tree.nodes if material and material.use_nodes else ():
        image = getattr(node, "image", None)
        if node.type == "TEX_IMAGE" and image is not None and image.size[0] > 0:
            pixels = numpy.empty(image.size[0] * image.size[1] * 4, dtype=numpy.float32)
            image.pixels.foreach_get(pixels)
            rgba = pixels.reshape(-1, 4)
            solid = rgba[rgba[:, 3] > 0.5]
            if len(solid):
                return float((solid[:, :3] @ numpy.array([0.2126, 0.7152, 0.0722], dtype=numpy.float32)).mean())
    return 0.5


def tint(material, prop: str, mode: str = "MULTIPLY", factor: float = 1.0, gain: float = 1.0) -> bool:
    """Put a multiply by the object's `prop` colour between the material's base-colour source and its BSDF.

    For hair (mode "HAIR"): the texture's brightness / its mean (gain) times the tone, so dark and blond hair come
    from one texture with the strands' contrast kept."""
    if not material or not material.use_nodes:
        return False
    nodes, links = material.node_tree.nodes, material.node_tree.links
    bsdf = next((n for n in nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None or not bsdf.inputs["Base Color"].links:
        return False
    source = bsdf.inputs["Base Color"].links[0].from_socket
    colour = _attribute(nodes, prop, (bsdf.location[0] - 500, bsdf.location[1] + 300))
    mix = nodes.new("ShaderNodeMix")
    mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
    mix.location = (bsdf.location[0] - 250, bsdf.location[1] + 200)
    mix.inputs["Factor"].default_value = factor
    if mode == "HAIR":
        grey = nodes.new("ShaderNodeRGBToBW")
        grey.location = (bsdf.location[0] - 500, bsdf.location[1] + 100)
        scale = nodes.new("ShaderNodeMath")
        scale.operation, scale.location = "MULTIPLY", (bsdf.location[0] - 380, bsdf.location[1] + 100)
        scale.inputs[1].default_value = max(0.5, min(gain, 12.0))
        links.new(source, grey.inputs["Color"])
        links.new(grey.outputs["Val"], scale.inputs[0])
        links.new(scale.outputs["Value"], mix.inputs["A"])
    else:
        links.new(source, mix.inputs["A"])
    links.new(colour.outputs["Color"], mix.inputs["B"])
    links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    return True


def plain(name: str, colour, roughness: float = 0.5, metallic: float = 0.0, coat: float = 0.0):
    """A one-colour principled material (bike parts, the race bib)."""
    bpy = _bpy()
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*colour[:3], 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    if coat and "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = coat
    material.diffuse_color = (*colour[:3], 1.0)
    return material


def colour_attribute_material(name: str, prop: str, roughness: float = 0.4, metallic: float = 0.0,
                              coat: float = 0.0):
    """A material whose colour is the object's `prop` (the bike frames: one material, many paints)."""
    bpy = _bpy()
    material = bpy.data.materials.get(name)
    if material:
        return material
    material = plain(name, (0.5, 0.5, 0.5), roughness, metallic, coat)
    nodes, links = material.node_tree.nodes, material.node_tree.links
    colour = _attribute(nodes, prop, (-400, 200))
    links.new(colour.outputs["Color"], nodes.get("Principled BSDF").inputs["Base Color"])
    return material
