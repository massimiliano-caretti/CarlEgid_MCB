"""
An XCF's layers written for Krita (convert_graphic xcf -> kra / ora, T44): GIMP's blend modes kept the way Krita
draws them.

GIMP draws each layer in its own spaces (xcf.gimp_space): legacy modes blend and composite in perceptual values,
2.10+ modes composite in linear light (screen / overlay / difference blend in perceptual values first, addition is
not clipped). Krita blends and composites every layer in its document's colour space. So:
  - the legacy overlay / soft light is written as Krita's Pegtop soft light (soft_light_pegtop_delphi; in OpenRaster
    "krita:soft_light_pegtop_delphi", which other OpenRaster readers draw as normal);
  - a .kra is an 8-bit sRGB document or a 16-bit linear-light one (KRA_LINEAR_SPACE), whichever Krita renders closer
    to GIMP, judged by CarlEgid's compositor (equal to GIMP's export within 2 levels) on the layers written: legacy
    layers only stay sRGB, 2.10+ layers that all blend in linear light go linear without the comparison;
  - an .ora is always 8-bit sRGB (OpenRaster has no colour space);
  - the merged image stored in the file is GIMP's rendering of the layers;
  - layers Krita still draws differently (more than TOLERANCE levels) are named in a note with the difference.
Measured against GIMP 3.2.8's and Krita 5.2.11's own exports: tests/integration/test_realfile_graphics.py,
docs/research/2026-12-01-tools_formats-xcf-krita-blend-modes.md.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.formats.graphics.layered.compositing import LayerSpace, composite
from engine.formats.graphics.layered.model import COMPOSITED_BLENDS, LEGACY_SOFT_LIGHT, Layer, LayeredImage
from engine.formats.graphics.xcf import gimp_space

TOLERANCE = 2                 # levels: CarlEgid's compositor equals GIMP's export within 2
MAX_NAMED = 8


@dataclass
class KritaPlan:
    linear: bool = False                  # a 16-bit linear-light .kra
    merged: object = None                 # GIMP's rendering of the layers (the file's merged image)
    difference: int = 0                   # Krita's rendering against GIMP's, in levels (CarlEgid's compositor)
    notes: list[str] = field(default_factory=list)


def _krita_space(linear: bool):
    return lambda layer: LayerSpace(gimp_space(layer).mode, linear, linear)


def _drawn_like_gimp(layer: Layer, linear: bool) -> bool:
    gimp = gimp_space(layer)
    if gimp.mode == "normal":
        bands = layer.image.getbands()
        opaque = layer.opacity >= 1 and ("A" not in bands or layer.image.getchannel("A").getextrema()[0] == 255)
        return opaque or gimp.composite_linear == linear       # an opaque normal layer covers in any space
    clipped = gimp.clamp or gimp.mode != "addition"          # only an addition goes past 1 (Krita's integers clip)
    return gimp.blend_linear == linear and gimp.composite_linear == linear and clipped


def _difference(first, second) -> tuple[int, float]:
    import numpy as np

    values = np.abs(np.asarray(first, dtype=np.int16) - np.asarray(second, dtype=np.int16))
    return int(values.max()), float(values.mean())


def plan_for_krita(width: int, height: int, layers: list[Layer], fmt: str) -> KritaPlan:
    """
    The document space and notes for these XCF layers (top first, flat, visibility and group opacity folded in);
    each layer's blend becomes the mode GIMP really draws (the legacy overlay: LEGACY_SOFT_LIGHT).
    """
    for layer in layers:
        layer.blend = gimp_space(layer).mode
    image = LayeredImage("XCF", width, height, layers)
    shown = [layer for layer in layers if layer.visible and layer.image is not None]
    gimp, _ = composite(image, layers, spaces=gimp_space)
    plan = KritaPlan(merged=gimp)
    rendered = {}

    def krita(linear: bool):
        if linear not in rendered:
            rendered[linear] = composite(image, layers, spaces=_krita_space(linear))[0]
        return rendered[linear]

    if fmt == "kra" and any(layer.linear for layer in shown):
        if all(_drawn_like_gimp(layer, True) for layer in shown):
            plan.linear = True
        else:
            plan.linear = _difference(krita(True), gimp) < _difference(krita(False), gimp)
    plan.difference = _difference(krita(plan.linear), gimp)[0]
    unchecked = sorted({layer.blend for layer in shown if layer.blend not in COMPOSITED_BLENDS})
    if plan.difference > TOLERANCE:
        names = [layer.name or "?" for layer in shown if not _drawn_like_gimp(layer, plan.linear)]
        plan.notes.append(f"Krita draws {len(names)} layer(s) differently from GIMP, up to {plan.difference} levels "
                          "(GIMP blends and composites each layer in its own colour space, Krita every layer in the "
                          f"document's): {', '.join(names[:MAX_NAMED])}" + (" ..." if len(names) > MAX_NAMED else ""))
    if unchecked:
        plan.notes.append(f"Not compared with GIMP (modes CarlEgid does not composite): {', '.join(unchecked)}")
    if fmt == "ora" and any(layer.blend == LEGACY_SOFT_LIGHT for layer in shown):
        plan.notes.append("GIMP's legacy overlay / soft light is written as Krita's Pegtop soft light "
                          "(krita:soft_light_pegtop_delphi): other OpenRaster readers draw it as normal")
    return plan
