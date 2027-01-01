"""The shared model of layered images (Layer, LayeredImage), the blend-mode names and the pixel budget."""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.formats.graphics import GraphicsError, limits


TILE = 64
ORA_MIME = b"image/openraster"
KRA_MIME = b"application/x-krita"
# GIMP's legacy soft light, also what its legacy "overlay" (GIMP 2.8 and earlier) really draws: the Pegtop soft light
# (b^2 (1 - 2t) + 2bt), which Krita draws as soft_light_pegtop_delphi (T44: equal to GIMP's export)
LEGACY_SOFT_LIGHT = "GIMP legacy soft light"
BLEND_NAMES = {   # OpenRaster composite-op / Krita compositeop / GIMP mode -> CarlEgid's name
    "svg:src-over": "normal", "normal": "normal", "svg:multiply": "multiply", "multiply": "multiply",
    "svg:screen": "screen", "screen": "screen", "svg:plus": "addition", "add": "addition", "addition": "addition",
    "svg:darken": "darken", "darken": "darken", "svg:lighten": "lighten", "lighten": "lighten",
    "svg:difference": "difference", "diff": "difference", "difference": "difference", "svg:overlay": "overlay",
    "overlay": "overlay", "svg:color-dodge": "color dodge", "dodge": "color dodge", "svg:color-burn": "color burn",
    "burn": "color burn", "svg:hard-light": "hard light", "hard_light": "hard light", "svg:soft-light": "soft light",
    "soft_light": "soft light", "svg:hue": "hue", "hue": "hue", "svg:saturation": "saturation", "saturation": "saturation",
    "svg:color": "color", "color": "color", "svg:luminosity": "luminosity", "luminize": "luminosity",
    "svg:exclusion": "exclusion", "exclusion": "exclusion", "erase": "erase", "svg:dst-out": "erase",
    "soft_light_pegtop_delphi": LEGACY_SOFT_LIGHT, "krita:soft_light_pegtop_delphi": LEGACY_SOFT_LIGHT,
}
ORA_OPS = {"normal": "svg:src-over", "multiply": "svg:multiply", "screen": "svg:screen", "addition": "svg:plus",
           "darken": "svg:darken", "lighten": "svg:lighten", "difference": "svg:difference", "overlay": "svg:overlay",
           "color dodge": "svg:color-dodge", "color burn": "svg:color-burn", "hard light": "svg:hard-light",
           "soft light": "svg:soft-light", "hue": "svg:hue", "saturation": "svg:saturation", "color": "svg:color",
           "luminosity": "svg:luminosity", "exclusion": "svg:exclusion",
           # Krita reads its own ops in OpenRaster ("krita:<id>"); other readers draw an unknown op as normal
           LEGACY_SOFT_LIGHT: "krita:soft_light_pegtop_delphi"}
KRA_OPS = {"normal": "normal", "multiply": "multiply", "screen": "screen", "addition": "add", "darken": "darken",
           "lighten": "lighten", "difference": "diff", "overlay": "overlay", "color dodge": "dodge",
           "color burn": "burn", "hard light": "hard_light", "soft light": "soft_light", "hue": "hue",
           "saturation": "saturation", "color": "color", "luminosity": "luminize", "exclusion": "exclusion",
           LEGACY_SOFT_LIGHT: "soft_light_pegtop_delphi"}
# A Krita document in linear light (16-bit integer, the linear sRGB profile Krita ships): GIMP 2.10+ layer modes
# composite in linear light, and Krita composites in its document's colour space
KRA_LINEAR_SPACE, KRA_LINEAR_PROFILE = "RGBA16", "sRGB-elle-V2-g10.icc"
COMPOSITED_BLENDS = {"normal", "multiply", "screen", "addition", "darken", "lighten", "difference", "overlay",
                     LEGACY_SOFT_LIGHT}
LAYER_PIXEL_BUDGET = 4      # pixels the layers of one file decode together, in multiples of graphics.max_megapixels


class PixelBudgetExceeded(GraphicsError):
    """The layers decoded so far used the file's pixel budget: the remaining ones are listed, not decoded."""


class PixelBudget:
    """
    The pixels all the layers of one file may decode together. Each layer is checked against the per-image limit,
    but hundreds of large layers (or many layers pointing at the same compressed data) would exhaust the memory.
    """

    def __init__(self, total: int | None = None):
        self.left = total if total is not None else limits().max_pixels * LAYER_PIXEL_BUDGET

    def take(self, width: int, height: int, what: str) -> None:
        pixels = max(0, int(width)) * max(0, int(height))
        if pixels > self.left:
            raise PixelBudgetExceeded(f"{what} not decoded: the layers of this file together exceed "
                                      f"{LAYER_PIXEL_BUDGET} x the {limits().max_megapixels} MP pixel limit")
        self.left -= pixels


@dataclass
class Layer:
    name: str
    kind: str = "paint"                 # paint | group | vector | text | fill | filter | file | clone | other
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    opacity: float = 1.0                # 0-1
    visible: bool = True
    blend: str = "normal"
    depth: int = 0                      # nesting level (0 = top level)
    source: str = ""                    # member of the zip / offset in the file
    hidden_by_group: bool = False
    group_opacity: float = 1.0          # product of the opacities of the enclosing groups
    linear: bool = False                # a GIMP 2.10+ layer mode (composited in linear light: xcf.gimp_space)
    extra: dict = field(default_factory=dict)
    image: object = None                # PIL RGBA image once decoded


@dataclass
class LayeredImage:
    format: str
    width: int
    height: int
    layers: list[Layer] = field(default_factory=list)     # top first, groups before their children
    merged: object = None                                  # PIL image stored in the file, when any
    info: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def pixel_layers(self) -> list[Layer]:
        return [layer for layer in self.layers if layer.kind != "group"]
