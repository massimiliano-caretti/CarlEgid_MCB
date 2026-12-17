"""
Small helpers the kits share (runs inside Blender; bpy is imported inside the functions): shader node trees in a few
lines, meshes from coordinate lists, fast keyframes (Blender 5 layered actions, set in bulk), tagged objects.

    mat, tree = material("Sand")                         node tree emptied, its output node: output(tree)
    noise = add(tree, "ShaderNodeTexNoise", Scale=4.0, Detail=6.0, noise_dimensions="3D")
    link(tree, noise.outputs["Fac"], bsdf.inputs["Roughness"])
    animate(obj, "location", 2, frames, values)          one fcurve, every key written at once (foreach_set)
"""

from __future__ import annotations

from typing import Iterable, Sequence

# Object custom property naming what the camera must not go through (sand, water, rocks): kit_api's "ground" tag
GROUND_TAG = "scene3d_ground"


def material(name: str):
    """A new material with an empty node tree but its Material Output (output(tree)). Returns (material, tree)."""
    import bpy

    mat = bpy.data.materials.new(name)
    if hasattr(mat, "use_nodes") and not mat.use_nodes:          # older Blender; 5.x materials always have nodes
        mat.use_nodes = True
    tree = mat.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    tree.nodes.new("ShaderNodeOutputMaterial").name = "Output"
    return mat, tree


def output(tree):
    """The Material Output node of a tree made by material()."""
    return tree.nodes["Output"]


def add(tree, kind: str, inputs: dict | None = None, **settings):
    """A node of `kind`; keyword settings: an input socket of that name gets the value, else the node's attribute."""
    node = tree.nodes.new(kind)
    for key, value in {**(inputs or {}), **settings}.items():
        socket = node.inputs.get(key) if key[:1].isupper() else None       # sockets: "Scale"; attributes: "operation"
        if socket is not None:
            socket.default_value = value
        else:
            setattr(node, key, value)
    return node


def link(tree, source, target) -> None:
    """Links two sockets; a node stands for its first output / input."""
    if hasattr(source, "outputs"):
        source = source.outputs[0]
    if hasattr(target, "inputs"):
        target = target.inputs[0]
    tree.links.new(source, target)


def math(tree, operation: str, a, b=None, clamp: bool = False):
    """A Math node: a and b are sockets or numbers. Returns its output socket."""
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = operation
    node.use_clamp = clamp
    for index, value in enumerate((a, b)):
        if value is None:
            continue
        if isinstance(value, (int, float)):
            node.inputs[index].default_value = float(value)
        else:
            link(tree, value, node.inputs[index])
    return node.outputs[0]


def mix_color(tree, factor, a, b, blend: str = "MIX"):
    """A Mix node in RGBA mode: factor / a / b are sockets or values. Returns the colour output socket."""
    node = tree.nodes.new("ShaderNodeMix")
    node.data_type = "RGBA"
    node.blend_type = blend
    for socket, value in ((node.inputs[0], factor), (node.inputs[6], a), (node.inputs[7], b)):
        if isinstance(value, (int, float, tuple, list)):
            socket.default_value = value if not isinstance(value, list) else tuple(value)
        else:
            link(tree, value, socket)
    return node.outputs[2]


def ramp(tree, factor, stops: Sequence[tuple[float, tuple]], interpolation: str = "LINEAR"):
    """A Color Ramp with these (position, rgba) stops, fed by `factor`. Returns the node."""
    node = tree.nodes.new("ShaderNodeValToRGB")
    elements = node.color_ramp.elements
    node.color_ramp.interpolation = interpolation
    while len(elements) < len(stops):
        elements.new(0.5)
    for element, (position, color) in zip(elements, stops):
        element.position = position
        element.color = color
    link(tree, factor, node.inputs[0])
    return node


def mesh_object(name: str, vertices: Sequence, faces: Sequence, collection=None, smooth: bool = True):
    """A mesh object from flat coordinate lists (vertices [(x, y, z)], faces [(i, j, k[, l])]), linked to the scene."""
    import bpy

    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(v) for v in vertices], [], [tuple(f) for f in faces])
    mesh.update()
    if smooth:
        mesh.shade_smooth()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def grid_object(name: str, xs: Sequence[float], ys: Sequence[float], height, collection=None):
    """A grid mesh over the coordinates xs x ys (any spacing), z = height(x, y); fast (numpy, foreach_set)."""
    import bpy
    import numpy as np

    nx, ny = len(xs), len(ys)
    gx, gy = np.meshgrid(np.asarray(xs, dtype=np.float64), np.asarray(ys, dtype=np.float64))
    gz = height(gx, gy)
    coords = np.stack([gx.ravel(), gy.ravel(), np.asarray(gz, dtype=np.float64).ravel()], axis=1).astype(np.float32)
    index = np.arange(nx * ny).reshape(ny, nx)
    quads = np.stack([index[:-1, :-1], index[:-1, 1:], index[1:, 1:], index[1:, :-1]], axis=-1).reshape(-1, 4)
    mesh = bpy.data.meshes.new(name)
    mesh.vertices.add(nx * ny)
    mesh.vertices.foreach_set("co", coords.ravel())
    mesh.loops.add(quads.size)
    mesh.loops.foreach_set("vertex_index", quads.ravel().astype(np.int32))
    mesh.polygons.add(len(quads))
    mesh.polygons.foreach_set("loop_start", (np.arange(len(quads)) * 4).astype(np.int32))
    mesh.update(calc_edges=True)
    mesh.validate(clean_customdata=False)
    mesh.shade_smooth()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.scene.collection).objects.link(obj)
    return obj


def collection(name: str):
    """A new collection under the scene's, for one kit's objects."""
    import bpy

    found = bpy.data.collections.new(name)
    bpy.context.scene.collection.children.link(found)
    return found


def animate(id_block, data_path: str, index: int, frames: Iterable[float], values: Iterable[float],
            interpolation: str = "BEZIER") -> None:
    """One fcurve of `id_block` with a key at every (frame, value), written in bulk (Blender 5 layered actions)."""
    import bpy

    frames, values = list(frames), list(values)
    data = id_block.animation_data or id_block.animation_data_create()
    action = data.action
    if action is None:
        action = bpy.data.actions.new(f"{id_block.name}_action")
        slot = action.slots.new(id_type=id_block.id_type, name=id_block.name)
        action.layers.new("Layer").strips.new(type="KEYFRAME")
        data.action = action
        data.action_slot = slot
    strip = action.layers[0].strips[0]
    bag = strip.channelbag(data.action_slot, ensure=True)
    curve = bag.fcurves.find(data_path, index=index) or bag.fcurves.new(data_path, index=index)
    curve.keyframe_points.add(len(frames))
    flat = [number for pair in zip(frames, values) for number in pair]
    curve.keyframe_points.foreach_set("co", flat)
    kinds = {"CONSTANT": 0, "LINEAR": 1, "BEZIER": 2}
    curve.keyframe_points.foreach_set("interpolation", [kinds.get(interpolation, 2)] * len(frames))
    if interpolation == "LINEAR":
        curve.extrapolation = "LINEAR"
    curve.update()


def tag_ground(obj) -> None:
    """Marks an object the camera must stay above (camera kit: ray casts down onto tagged objects)."""
    obj[GROUND_TAG] = True


HAZE_GROUP = "Scene3D Haze"


def haze_group():
    """
    The shared aerial-perspective group: Shader in -> the shader mixed towards the haze colour with the distance from
    the camera (1 - exp(-d / visibility)). Made once; the sky kit sets its colour and visibility (nodes "HazeColor",
    "Visibility"), so a material made before the sky follows it. Far sand and sea melt into the horizon like air does,
    at the cost of a few nodes (no volume).
    """
    import bpy

    group = bpy.data.node_groups.get(HAZE_GROUP)
    if group is not None:
        return group
    group = bpy.data.node_groups.new(HAZE_GROUP, "ShaderNodeTree")
    group.interface.new_socket("Shader", in_out="INPUT", socket_type="NodeSocketShader")
    group.interface.new_socket("Shader", in_out="OUTPUT", socket_type="NodeSocketShader")
    inside = group.nodes.new("NodeGroupInput")
    outside = group.nodes.new("NodeGroupOutput")
    camera = group.nodes.new("ShaderNodeCameraData")
    visibility = group.nodes.new("ShaderNodeValue")
    visibility.name = "Visibility"
    visibility.outputs[0].default_value = 2500.0
    color = group.nodes.new("ShaderNodeRGB")
    color.name = "HazeColor"
    color.outputs[0].default_value = (0.62, 0.72, 0.85, 1.0)
    strength = group.nodes.new("ShaderNodeValue")
    strength.name = "HazeStrength"
    strength.outputs[0].default_value = 1.0
    ratio = math(group, "DIVIDE", camera.outputs["View Distance"], visibility.outputs[0])
    factor = math(group, "SUBTRACT", 1.0, math(group, "EXPONENT", math(group, "MULTIPLY", ratio, -1.0)), clamp=True)
    emission = group.nodes.new("ShaderNodeEmission")
    link(group, color.outputs[0], emission.inputs["Color"])
    link(group, strength.outputs[0], emission.inputs["Strength"])
    mix = group.nodes.new("ShaderNodeMixShader")
    link(group, factor, mix.inputs[0])
    link(group, inside.outputs[0], mix.inputs[1])
    link(group, emission.outputs[0], mix.inputs[2])
    link(group, mix.outputs[0], outside.inputs[0])
    return group


def hazed(tree, shader_socket):
    """The shader socket through the shared haze group (aerial perspective). Returns the group node's output.

    The haze is an emission, and Cycles would put every triangle of every hazed material in its light tree: 9 million
    emitters for a forest, 9 s of light-tree building a frame. The haze lights nothing, so a material whose own
    shader has no emission is not sampled as a light (glows and lamps keep their sampling)."""
    node = tree.nodes.new("ShaderNodeGroup")
    node.node_tree = haze_group()
    link(tree, shader_socket, node.inputs[0])
    if not _emits(tree):
        _not_a_light(tree)
    return node.outputs[0]


def _emits(tree) -> bool:
    """True when the material's own nodes give light: an Emission node or a Principled BSDF with emission."""
    for node in tree.nodes:
        if node.type == "EMISSION":
            return True
        if node.type == "BSDF_PRINCIPLED":
            strength = node.inputs.get("Emission Strength")
            color = node.inputs.get("Emission Color")
            if strength is not None and (strength.is_linked or strength.default_value > 0.0) and (
                    color is None or color.is_linked or any(c > 0.0 for c in color.default_value[:3])):
                return True
    return False


def _not_a_light(tree) -> None:
    """The material owning this node tree is never sampled as a light by Cycles."""
    import bpy

    for material in bpy.data.materials:
        if material.node_tree == tree:
            material.cycles.emission_sampling = "NONE"
            return
