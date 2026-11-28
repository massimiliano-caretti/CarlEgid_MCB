"""
Colour palettes: Adobe Swatch Exchange (.ase), Photoshop Color Swatches (.aco), GIMP palettes (.gpl) — read, written
and drawn as a swatch image.

  .gpl  text: "GIMP Palette", optional "Name:" / "Columns:" lines, "#" comments, then "R G B<tab>name" per colour
  .aco  big-endian: version 1 block (count, then 5 x uint16 per colour: colour space, 4 components), optionally
        followed by a version 2 block that adds UTF-16 names; spaces RGB (0), HSB (1), CMYK (2), Lab (7), gray (8)
  .ase  "ASEF", version 1.0, block count, blocks of type 0xC001 (group start, named), 0xC002 (group end), 0x0001
        (colour: UTF-16 name, model "RGB " / "CMYK" / "LAB " / "Gray" as big-endian floats, global / spot / normal)
Every colour is kept with its original model and turned into sRGB for display (CMYK and Lab with plain formulas,
no ICC colour management: said in the description). Writers take sRGB colours (#rrggbb or [r, g, b]).
"""

from __future__ import annotations

import colorsys
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_size, guarded

MAX_COLOURS = 65_536


@dataclass
class Swatch:
    name: str
    rgb: tuple[int, int, int]
    model: str = "RGB"
    values: tuple = ()                 # the stored components (model units)
    kind: str = ""                     # ase: global / spot / normal
    group: str = ""


@dataclass
class Palette:
    format: str
    name: str = ""
    columns: int = 0
    swatches: list[Swatch] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _clamp(value: float) -> int:
    return max(0, min(255, int(round(value))))


def cmyk_to_rgb(c: float, m: float, y: float, k: float) -> tuple[int, int, int]:
    return (_clamp(255 * (1 - c) * (1 - k)), _clamp(255 * (1 - m) * (1 - k)), _clamp(255 * (1 - y) * (1 - k)))


def lab_to_rgb(lightness: float, a: float, b: float) -> tuple[int, int, int]:
    """CIE Lab (D50 as Photoshop / ASE use it, adapted to D65) -> sRGB."""
    fy = (lightness + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200

    def inverse(t):
        return t ** 3 if t ** 3 > 0.008856 else (t - 16 / 116) / 7.787

    x, y, z = 0.9642 * inverse(fx), 1.0 * inverse(fy), 0.8249 * inverse(fz)
    # Bradford D50 -> D65, then XYZ -> linear sRGB
    x, y, z = (0.9555766 * x - 0.0230393 * y + 0.0631636 * z, -0.0282895 * x + 1.0099416 * y + 0.0210077 * z,
               0.0122982 * x - 0.0204830 * y + 1.3299098 * z)
    linear = (3.2404542 * x - 1.5371385 * y - 0.4985314 * z, -0.9692660 * x + 1.8760108 * y + 0.0415560 * z,
              0.0556434 * x - 0.2040259 * y + 1.0572252 * z)
    return tuple(_clamp(255 * (12.92 * c if c <= 0.0031308 else 1.055 * max(c, 0) ** (1 / 2.4) - 0.055))
                 for c in linear)


def parse_colour(value) -> tuple[int, int, int]:
    """#rgb / #rrggbb / [r, g, b] / a colour name -> (r, g, b)."""
    from PIL import ImageColor

    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return tuple(_clamp(float(v)) for v in value[:3])
    try:
        return ImageColor.getrgb(str(value).strip())[:3]
    except ValueError:
        raise GraphicsError(f"{value!r} is not a colour (#rrggbb, [r, g, b] or a name)") from None


def hex_of(rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


# --------------------------------------------------------------------------- #
# GIMP .gpl
# --------------------------------------------------------------------------- #

def read_gpl(data: bytes) -> Palette:
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if not lines or not lines[0].strip().startswith("GIMP Palette"):
        raise GraphicsError("not a GIMP palette (first line is not \"GIMP Palette\")")
    palette = Palette("GIMP palette")
    for line in lines[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.lower().startswith("name:"):
            palette.name = stripped[5:].strip()
            continue
        if stripped.lower().startswith("columns:"):
            palette.columns = int(re.sub(r"\D", "", stripped) or 0)
            continue
        match = re.match(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s*(.*)$", line)
        if not match:
            palette.notes.append(f"line not understood: {stripped[:60]}")
            continue
        rgb = tuple(_clamp(int(match.group(i))) for i in (1, 2, 3))
        palette.swatches.append(Swatch(match.group(4).strip(), rgb, "RGB", rgb))
        if len(palette.swatches) > MAX_COLOURS:
            raise GraphicsError("too many colours")
    return palette


def write_gpl(palette: Palette) -> bytes:
    lines = ["GIMP Palette", f"Name: {palette.name or 'Palette'}"]
    if palette.columns:
        lines.append(f"Columns: {palette.columns}")
    lines.append("#")
    for swatch in palette.swatches:
        name = swatch.name.replace("\n", " ") or hex_of(swatch.rgb)
        lines.append("{:3d} {:3d} {:3d}\t{}".format(*swatch.rgb, name))
    return ("\n".join(lines) + "\n").encode("utf-8")


# --------------------------------------------------------------------------- #
# Photoshop .aco
# --------------------------------------------------------------------------- #

ACO_SPACES = {0: "RGB", 1: "HSB", 2: "CMYK", 7: "Lab", 8: "Gray"}


def _aco_colour(space: int, w: int, x: int, y: int, z: int) -> tuple[tuple[int, int, int], str, tuple]:
    if space == 0:
        return (w >> 8, x >> 8, y >> 8), "RGB", (w >> 8, x >> 8, y >> 8)
    if space == 1:
        r, g, b = colorsys.hsv_to_rgb(w / 65535, x / 65535, y / 65535)
        return (_clamp(r * 255), _clamp(g * 255), _clamp(b * 255)), "HSB", (w * 360 / 65535, x / 655.35, y / 655.35)
    if space == 2:                             # 0 = 100% ink in Photoshop's CMYK words
        c, m, ye, k = (1 - v / 65535 for v in (w, x, y, z))
        return cmyk_to_rgb(c, m, ye, k), "CMYK", tuple(round(v * 100, 1) for v in (c, m, ye, k))
    if space == 7:
        lightness = w / 100
        a = (x - 65536 if x > 32767 else x) / 100
        b = (y - 65536 if y > 32767 else y) / 100
        return lab_to_rgb(lightness, a, b), "Lab", (lightness, a, b)
    if space == 8:
        gray = _clamp(255 * (1 - w / 10000))
        return (gray, gray, gray), "Gray", (round(w / 100, 1),)
    raise GraphicsError(f"Photoshop colour space {space} is not supported")


def read_aco(data: bytes) -> Palette:
    palette = Palette("Photoshop swatches (.aco)")
    version, count = struct.unpack_from(">HH", data, 0)
    if version not in (1, 2) or count > MAX_COLOURS:
        raise GraphicsError("not a Photoshop .aco file")
    offset = 4
    swatches = []
    if version == 1:
        for _ in range(count):
            space, w, x, y, z = struct.unpack_from(">5H", data, offset)
            offset += 10
            rgb, model, values = _aco_colour(space, w, x, y, z)
            swatches.append(Swatch("", rgb, model, values))
        if offset + 4 <= len(data):
            version, count = struct.unpack_from(">HH", data, offset)
            offset += 4
            if version != 2:
                version = 1
    if version == 2:                        # names (and the same colours again)
        named = []
        for _ in range(min(count, MAX_COLOURS)):
            space, w, x, y, z = struct.unpack_from(">5H", data, offset)
            offset += 10
            length = struct.unpack_from(">I", data, offset)[0]
            offset += 4
            name = data[offset:offset + 2 * length].decode("utf-16-be", errors="replace").rstrip("\x00")
            offset += 2 * length
            rgb, model, values = _aco_colour(space, w, x, y, z)
            named.append(Swatch(name, rgb, model, values))
        swatches = named
    palette.swatches = swatches
    return palette


def write_aco(palette: Palette) -> bytes:
    """Version 1 + version 2 blocks (names), RGB colours."""
    count = len(palette.swatches)
    first = struct.pack(">HH", 1, count) + b"".join(
        struct.pack(">5H", 0, s.rgb[0] * 257, s.rgb[1] * 257, s.rgb[2] * 257, 0) for s in palette.swatches)
    second = struct.pack(">HH", 2, count)
    for swatch in palette.swatches:
        name = (swatch.name or hex_of(swatch.rgb))[:200]
        encoded = name.encode("utf-16-be") + b"\x00\x00"
        second += struct.pack(">5H", 0, swatch.rgb[0] * 257, swatch.rgb[1] * 257, swatch.rgb[2] * 257, 0)
        second += struct.pack(">I", len(encoded) // 2) + encoded
    return first + second


# --------------------------------------------------------------------------- #
# Adobe Swatch Exchange .ase
# --------------------------------------------------------------------------- #

ASE_KINDS = {0: "global", 1: "spot", 2: "normal"}


def _ase_name(data: bytes, offset: int) -> tuple[str, int]:
    length = struct.unpack_from(">H", data, offset)[0]
    raw = data[offset + 2:offset + 2 + 2 * length]
    return raw.decode("utf-16-be", errors="replace").rstrip("\x00"), offset + 2 + 2 * length


def read_ase(data: bytes) -> Palette:
    if data[:4] != b"ASEF":
        raise GraphicsError("not an Adobe Swatch Exchange file")
    major, minor, count = struct.unpack_from(">HHI", data, 4)
    if count > MAX_COLOURS * 2:
        raise GraphicsError("too many ASE blocks")
    palette = Palette(f"Adobe Swatch Exchange {major}.{minor}")
    offset = 12
    group = ""
    for _ in range(count):
        kind, length = struct.unpack_from(">HI", data, offset)
        body = offset + 6
        offset = body + length
        if offset > len(data):
            raise GraphicsError("ASE block past the end of the file")
        if kind == 0xC001:
            group, _end = _ase_name(data, body) if length else ("", body)
            palette.groups.append(group)
        elif kind == 0xC002:
            group = ""
        elif kind == 0x0001:
            name, position = _ase_name(data, body)
            model = data[position:position + 4].decode("ascii", errors="replace")
            position += 4
            components = {"RGB ": 3, "CMYK": 4, "LAB ": 3, "Gray": 1}.get(model)
            if components is None:
                palette.notes.append(f"colour model {model!r} skipped")
                continue
            values = struct.unpack_from(f">{components}f", data, position)
            colour_kind = struct.unpack_from(">H", data, position + 4 * components)[0]
            if model == "RGB ":
                rgb = tuple(_clamp(v * 255) for v in values)
            elif model == "CMYK":
                rgb = cmyk_to_rgb(*values)
            elif model == "LAB ":
                rgb = lab_to_rgb(values[0] * 100, values[1], values[2])
            else:
                rgb = (_clamp(values[0] * 255),) * 3
            palette.swatches.append(Swatch(name, rgb, model.strip(), tuple(round(v, 4) for v in values),
                                           ASE_KINDS.get(colour_kind, ""), group))
    return palette


def write_ase(palette: Palette) -> bytes:
    blocks = []

    def name_bytes(text: str) -> bytes:
        encoded = text[:200].encode("utf-16-be") + b"\x00\x00"
        return struct.pack(">H", len(encoded) // 2) + encoded

    groups: dict[str, list[Swatch]] = {}
    for swatch in palette.swatches:
        groups.setdefault(swatch.group, []).append(swatch)
    for group, swatches in groups.items():
        if group:
            payload = name_bytes(group)
            blocks.append(struct.pack(">HI", 0xC001, len(payload)) + payload)
        for swatch in swatches:
            payload = (name_bytes(swatch.name or hex_of(swatch.rgb)) + b"RGB "
                       + struct.pack(">3fH", *(v / 255 for v in swatch.rgb), 2))
            blocks.append(struct.pack(">HI", 0x0001, len(payload)) + payload)
        if group:
            blocks.append(struct.pack(">HI", 0xC002, 0))
    return b"ASEF" + struct.pack(">HHI", 1, 0, len(blocks)) + b"".join(blocks)


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #

READERS = {".gpl": read_gpl, ".aco": read_aco, ".ase": read_ase}
WRITERS = {"gpl": write_gpl, "aco": write_aco, "ase": write_ase}


@guarded
def read_palette(path: Path) -> Palette:
    check_size(path, 64 * 1024 * 1024)
    suffix = Path(path).suffix.lower()
    if suffix not in READERS:
        raise GraphicsError(f"{suffix} is not a palette format")
    palette = READERS[suffix](Path(path).read_bytes())
    if not palette.name:
        palette.name = Path(path).stem
    return palette


def palette_from_colours(colours: list, name: str = "Palette", names: list | None = None) -> Palette:
    if not isinstance(colours, list) or not colours:
        raise GraphicsError("colours: a non-empty list (#rrggbb, [r, g, b] or names)")
    if len(colours) > MAX_COLOURS:
        raise GraphicsError(f"at most {MAX_COLOURS} colours")
    palette = Palette("palette", name)
    for index, colour in enumerate(colours):
        label = ""
        if isinstance(colour, dict):
            label = str(colour.get("name") or "")
            colour = colour.get("color") or colour.get("colour") or colour.get("hex") or colour.get("rgb")
        if names and index < len(names):
            label = str(names[index])
        rgb = parse_colour(colour)
        palette.swatches.append(Swatch(label, rgb, "RGB", rgb))
    return palette


def palette_from_image(image, count: int = 16, name: str = "Palette") -> Palette:
    """The image's dominant colours (median cut), most frequent first."""
    count = max(2, min(256, int(count)))
    small = image.convert("RGB")
    small.thumbnail((512, 512))
    quantized = small.quantize(colors=count)
    colours = quantized.getpalette()[:3 * count]
    usage = sorted(quantized.getcolors(), reverse=True)
    palette = Palette("palette", name)
    for _amount, index in usage:
        rgb = tuple(colours[3 * index:3 * index + 3])
        palette.swatches.append(Swatch(hex_of(rgb), rgb, "RGB", rgb))
    return palette


def write_palette(palette: Palette, fmt: str) -> bytes:
    if fmt not in WRITERS:
        raise GraphicsError(f"palette formats: {', '.join(WRITERS)}")
    return WRITERS[fmt](palette)


def describe(path: Path, palette: Palette) -> str:
    models = sorted({s.model for s in palette.swatches})
    lines = [f"{palette.format} {Path(path).name}: \"{palette.name}\", {len(palette.swatches)} colours"
             + (f" in {len(palette.groups)} groups" if palette.groups else "")
             + (f", {palette.columns} columns" if palette.columns else "") + f" (models: {', '.join(models) or '-'})."]
    for swatch in palette.swatches[:300]:
        stored = "" if swatch.model == "RGB" else f" ({swatch.model} {', '.join(f'{v:g}' for v in swatch.values)})"
        extra = f" [{swatch.kind}]" if swatch.kind and swatch.kind != "normal" else ""
        group = f" <{swatch.group}>" if swatch.group else ""
        lines.append(f"  {hex_of(swatch.rgb)} {swatch.name}{stored}{extra}{group}")
    if len(palette.swatches) > 300:
        lines.append(f"  ... {len(palette.swatches) - 300} more")
    if any(s.model in ("CMYK", "Lab") for s in palette.swatches):
        lines.append("CMYK / Lab colours are shown in sRGB with plain formulas (no ICC colour management).")
    lines += palette.notes[:10]
    return "\n".join(lines)


def short_description(path: Path) -> str:
    palette = read_palette(path)
    shown = " ".join(hex_of(s.rgb) for s in palette.swatches[:8])
    return f"{palette.format}, {len(palette.swatches)} colours: {shown}" + (" ..." if len(palette.swatches) > 8 else "")


def swatch_image(palette: Palette, cell: int = 64, columns: int = 0):
    """The palette as an image: a grid of swatches with their hex code."""
    from PIL import Image, ImageDraw

    from engine.formats.graphics.raster import font

    count = max(1, len(palette.swatches))
    columns = max(1, min(count, int(columns or palette.columns or min(12, count))))   # "Columns:" comes from the file
    rows = (count + columns - 1) // columns
    label = 16
    image = Image.new("RGB", (columns * cell, rows * (cell + label)), "white")
    draw = ImageDraw.Draw(image)
    face = font(11)
    for index, swatch in enumerate(palette.swatches):
        x, y = (index % columns) * cell, (index // columns) * (cell + label)
        draw.rectangle((x + 2, y + 2, x + cell - 3, y + cell - 3), fill=swatch.rgb, outline=(200, 200, 200))
        draw.text((x + 3, y + cell), hex_of(swatch.rgb), fill=(60, 60, 60), font=face)
    return image
