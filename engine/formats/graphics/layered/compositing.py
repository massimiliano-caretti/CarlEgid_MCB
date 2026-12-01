"""CarlEgid's compositor of the visible pixel layers (blend modes, linear light, groups flattened)."""

from __future__ import annotations

from dataclasses import dataclass

from engine.formats.graphics import GraphicsError, check_pixels
from engine.formats.graphics.layered.model import COMPOSITED_BLENDS, LEGACY_SOFT_LIGHT, Layer, LayeredImage


# --------------------------------------------------------------------------- #
# Compositing
# --------------------------------------------------------------------------- #

def _blend(base, top, mode: str, clamp: bool = True):
    """Blend two float RGB arrays (0-1) with a separable mode (clamp=False: addition may exceed 1, GIMP's float)."""
    import numpy as np

    if mode == "multiply":
        return base * top
    if mode == "screen":
        return 1 - (1 - base) * (1 - top)
    if mode == "addition":
        return np.minimum(1.0, base + top) if clamp else base + top
    if mode == "darken":
        return np.minimum(base, top)
    if mode == "lighten":
        return np.maximum(base, top)
    if mode == "difference":
        return np.abs(base - top)
    if mode == "overlay":
        return np.where(base <= 0.5, 2 * base * top, 1 - 2 * (1 - base) * (1 - top))
    if mode == LEGACY_SOFT_LIGHT:
        return (1 - base) * base * top + base * (1 - (1 - base) * (1 - top))
    return top


def _to_linear(values):
    import numpy as np

    return np.where(values <= 0.04045, values / 12.92, np.power((values + 0.055) / 1.055, 2.4))


def _to_srgb(values):
    import numpy as np

    values = np.clip(values, 0.0, 1.0)
    return np.where(values <= 0.0031308, values * 12.92, 1.055 * np.power(values, 1 / 2.4) - 0.055)


@dataclass(frozen=True)
class LayerSpace:
    """How one layer is blended: the mode drawn, the blend and composite spaces (linear light or the stored
    perceptual values), and whether a blend result is clipped to 1 before compositing."""
    mode: str
    blend_linear: bool = False
    composite_linear: bool = False
    clamp: bool = True


def _premultiplied_to(canvas, linear: bool) -> None:
    """Converts a premultiplied RGBA float canvas between perceptual and linear values, in place."""
    import numpy as np

    alpha = canvas[..., 3:4]
    straight = np.where(alpha > 0, canvas[..., :3] / np.maximum(alpha, 1e-6), 0)
    canvas[..., :3] = (_to_linear(straight) if linear else _to_srgb(straight)) * alpha


def _space_blend(base, top, space: LayerSpace):
    """The blend of base and top (both in the composite space) computed in the layer's blend space."""
    if space.mode == "normal":
        return top
    if space.blend_linear == space.composite_linear:
        return _blend(base, top, space.mode, space.clamp)
    into, back = (_to_linear, _to_srgb) if space.blend_linear else (_to_srgb, _to_linear)
    return back(_blend(into(base), into(top), space.mode, space.clamp))


def composite(image: LayeredImage, layers: list[Layer] | None = None, linear: bool = False, spaces=None):
    """
    The visible pixel layers composited bottom-up onto a transparent canvas (RGBA PIL image) + notes.
    linear: blend and composite every layer in linear light instead of the stored perceptual values.
    spaces: layer -> LayerSpace, per layer (GIMP mixes legacy perceptual and 2.10+ linear modes in one file).
    """
    import numpy as np
    from PIL import Image

    check_pixels(image.width, image.height)
    canvas = np.zeros((image.height, image.width, 4), dtype=np.float32)
    canvas_linear = False
    notes: set[str] = set()
    for layer in reversed(layers if layers is not None else image.pixel_layers):
        if not layer.visible or layer.hidden_by_group or layer.image is None:
            continue
        space = spaces(layer) if spaces is not None else LayerSpace(layer.blend, linear, linear)
        if space.mode not in COMPOSITED_BLENDS:
            notes.add(f"blend mode {layer.blend} drawn as normal")
            space = LayerSpace("normal", space.blend_linear, space.composite_linear)
        if space.composite_linear != canvas_linear:
            _premultiplied_to(canvas, space.composite_linear)
            canvas_linear = space.composite_linear
        source = np.asarray(layer.image.convert("RGBA"), dtype=np.float32) / 255.0
        if canvas_linear:
            source[..., :3] = _to_linear(source[..., :3])
        left, top = max(0, layer.x), max(0, layer.y)
        right = min(image.width, layer.x + source.shape[1])
        bottom = min(image.height, layer.y + source.shape[0])
        if right <= left or bottom <= top:
            continue
        piece = source[top - layer.y:bottom - layer.y, left - layer.x:right - layer.x]
        alpha = piece[..., 3:4] * float(layer.opacity) * float(layer.group_opacity)
        region = canvas[top:bottom, left:right]
        base_alpha = region[..., 3:4]
        base_rgb = np.where(base_alpha > 0, region[..., :3] / np.maximum(base_alpha, 1e-6), 0)
        blended = _space_blend(base_rgb, piece[..., :3], space)
        # Porter-Duff source-over with the blended colour where the backdrop exists (W3C compositing model)
        mixed = (1 - base_alpha) * piece[..., :3] + base_alpha * blended
        out_alpha = alpha + base_alpha * (1 - alpha)
        region[..., :3] = alpha * mixed + (1 - alpha) * region[..., :3]
        region[..., 3:4] = out_alpha
    alpha = canvas[..., 3:4]
    canvas[..., :3] = np.where(alpha > 0, canvas[..., :3] / np.maximum(alpha, 1e-6), 0)    # premultiplied -> straight
    if canvas_linear:
        canvas[..., :3] = _to_srgb(canvas[..., :3])
    result = Image.fromarray(np.clip(canvas * 255 + 0.5, 0, 255).astype(np.uint8), "RGBA")
    return result, sorted(notes)


def flatten_groups(layers: list[Layer]) -> None:
    """Propagates the visibility and opacity of groups to their children (layers top first, groups before them)."""
    stack: list[Layer] = []
    for layer in layers:
        while stack and stack[-1].depth >= layer.depth:
            stack.pop()
        layer.hidden_by_group = any(not group.visible for group in stack)
        product = 1.0
        for group in stack:
            product *= group.opacity
        layer.group_opacity = product
        if layer.kind == "group":
            stack.append(layer)


def composite_image(image: LayeredImage):
    """(RGBA image, note): the merged image stored in the file, else CarlEgid's compositing of the layers."""
    if image.merged is not None:
        return image.merged.convert("RGBA"), f"the merged image stored in the {image.format} file"
    if not any(layer.image is not None for layer in image.pixel_layers):
        raise GraphicsError("no merged image and no layer pixels could be decoded")
    result, notes = composite(image, linear=bool(image.info.get("linear light")))    # a linear Krita document
    note = "composited by CarlEgid from the visible layers"
    return result, note + (f" ({'; '.join(notes)})" if notes else "")
