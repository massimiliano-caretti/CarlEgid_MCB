"""
Layered raster files: the shared model, the compositor, OpenRaster (.ora) and Krita (.kra) read and written.

  OpenRaster  a zip: "mimetype" (image/openraster, first and stored), stack.xml (<image w h><stack><layer src name x y
              opacity visibility composite-op/>, nested <stack> = groups, first child = top), the layers as PNG files,
              mergedimage.png (the composite) and Thumbnails/thumbnail.png
  Krita       a zip: "mimetype" (application/x-krita), maindoc.xml (<DOC><IMAGE width height colorspacename><layers>
              <layer name filename nodetype x y opacity 0-255 visible compositeop>, a group layer holds <layers>),
              mergedimage.png and preview.png, and each paint layer as Krita's tile file under <image name>/layers/:
              a text header (VERSION 2, TILEWIDTH 64, TILEHEIGHT 64, PIXELSIZE n, DATA count) then per tile
              "x,y,LZF,size" + one flag byte (1 = LZF-compressed, 0 = raw) + the tile bytes stored channel-planar
              (all first bytes of the pixels, then all second bytes...). 8-bit RGBA is B, G, R, A in memory.
The composite of a file is its stored merged image when present, else CarlEgid's compositing of the visible pixel
layers (normal, multiply, screen, addition, darken, lighten, difference, overlay; other modes as normal, said in
the notes). Writing makes valid files of both formats from a list of layer images (the merged image and the
thumbnail are computed). Zip members go through format_safety.SafeZip (archive limits, byte caps); XML through
safe_xml (entity declarations refused).
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: model, compositing, openraster, krita. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import io
import re
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import quoteattr

from engine.formats.graphics import GraphicsError, check_pixels, check_size, guarded, limits

from engine.formats.graphics.layered.model import (
    BLEND_NAMES, COMPOSITED_BLENDS, KRA_MIME, KRA_OPS, LAYER_PIXEL_BUDGET, Layer, LayeredImage, ORA_MIME, ORA_OPS,
    PixelBudget, PixelBudgetExceeded, TILE,
)
from engine.formats.graphics.layered.compositing import (
    _blend, _to_linear, _to_srgb, composite, composite_image, flatten_groups,
)
from engine.formats.graphics.layered.openraster import (
    _float, _int, _open_zip, _png, _png_bytes, _png_size, _thumbnail, _write_zip, prepare_layers, read_ora,
    write_ora,
)
from engine.formats.graphics.layered.krita import (
    KRA_NODE_KINDS, KRA_PIXEL_FORMATS, _strip_namespaces, _tile_pixels, _uuid, decode_kra_tiles, encode_kra_tiles,
    lzf_decompress, read_kra, read_layered, write_kra,
)
