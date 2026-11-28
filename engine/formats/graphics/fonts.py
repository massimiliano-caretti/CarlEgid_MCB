"""
Fonts: TrueType / OpenType (.ttf / .otf), collections (.ttc / .otc), WOFF and WOFF2 — metadata, the scripts a font
covers and a sample sheet.

The tables are read in the engine (no fontTools there): the sfnt directory, `name` (family, style, version,
designer, licence...: Windows Unicode records preferred, Mac Roman otherwise), `OS/2` (weight, width, embedding
permissions fsType, vendor), `head` (units per em, dates), `maxp` (glyphs), `post` (italic angle, monospaced),
`cmap` (formats 0, 4, 6, 12, 13: the characters mapped), `fvar` (variable axes and named instances), the OpenType
layout features (GSUB / GPOS feature tags) and the colour tables (COLR / CPAL, SVG, sbix, CBDT).
WOFF 1 is turned back into an sfnt here (zlib tables, sizes checked); WOFF 2 needs Brotli and its glyph transforms,
so it is decompressed by fontTools in the agent's Python (sandboxed, no network, like carlegid_data) when the
caller gives that Python; otherwise only its header is read.
The sample sheet is drawn by Pillow (FreeType, with Raqm shaping when available): name, sizes, the alphabet, digits,
and a line for every script covered, in the font itself. A font file is never installed.
"""

from __future__ import annotations

import datetime
import io
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.graphics import GraphicsError, check_size, guarded

MAX_TABLES = 512
MAX_FONTS_IN_COLLECTION = 64
MAX_SFNT_BYTES = 256 * 1024 * 1024
WOFF2_TIMEOUT_S = 120
NAME_IDS = {0: "copyright", 1: "family", 2: "style", 3: "unique id", 4: "full name", 5: "version", 6: "PostScript name",
            7: "trademark", 8: "manufacturer", 9: "designer", 10: "description", 11: "vendor URL",
            12: "designer URL", 13: "licence", 14: "licence URL", 16: "typographic family",
            17: "typographic style", 19: "sample text"}
WEIGHTS = {100: "Thin", 200: "ExtraLight", 300: "Light", 400: "Regular", 500: "Medium", 600: "SemiBold", 700: "Bold",
           800: "ExtraBold", 900: "Black"}
WIDTHS = {1: "UltraCondensed", 2: "ExtraCondensed", 3: "Condensed", 4: "SemiCondensed", 5: "Normal",
          6: "SemiExpanded", 7: "Expanded", 8: "ExtraExpanded", 9: "UltraExpanded"}
MAC_EPOCH = datetime.datetime(1904, 1, 1, tzinfo=datetime.timezone.utc)
PANGRAM = "The quick brown fox jumps over the lazy dog"


def _span(start: int, end: int) -> range:
    return range(start, end + 1)


# name, core code points (coverage measured on them), sample line (None = the core letters themselves)
SCRIPTS: tuple[tuple[str, tuple[range, ...], str | None], ...] = (
    ("Latin", (_span(0x41, 0x5A), _span(0x61, 0x7A)), PANGRAM),
    ("Latin-1 accents", (_span(0xC0, 0xD6), _span(0xD8, 0xF6), _span(0xF8, 0xFF)), "àáâãäåæçèéêëìíîïñòóôõöøùúûüýÿ ÀÉÎÕÜ ß"),
    ("Latin Extended-A", (_span(0x100, 0x17F),), "ĀāĂăĄąĆćČčĎďĘęĚěğİıŁłŃńŇňŐőŒœŘřŚśŠšŤťŮůŰűŸŹźŻżŽž"),
    ("Greek", (_span(0x391, 0x3A1), _span(0x3A3, 0x3A9), _span(0x3B1, 0x3C9)), "Ξεσκεπάζω την ψυχοφθόρα βδελυγμία"),
    ("Cyrillic", (_span(0x410, 0x44F),), "Съешь же ещё этих мягких французских булок, да выпей чаю"),
    ("Armenian", (_span(0x531, 0x556), _span(0x561, 0x586)), None),
    ("Hebrew", (_span(0x5D0, 0x5EA),), "דג סקרן שט בים מאוכזב ולפתע מצא חברה"),
    ("Arabic", (_span(0x621, 0x63A), _span(0x641, 0x64A)), "نص حكيم له سر قاطع وذو شأن عظيم"),
    ("Devanagari", (_span(0x905, 0x914), _span(0x915, 0x939)), "ऋषियों को सताने वाले दुष्ट राक्षसों के राजा"),
    ("Bengali", (_span(0x985, 0x98C), _span(0x995, 0x9A8)), None),
    ("Gurmukhi", (_span(0xA05, 0xA0A), _span(0xA15, 0xA28)), None),
    ("Gujarati", (_span(0xA85, 0xA8B), _span(0xA95, 0xAA8)), None),
    ("Tamil", (_span(0xB85, 0xB8A), _span(0xB95, 0xB9A)), None),
    ("Telugu", (_span(0xC05, 0xC0C), _span(0xC15, 0xC28)), None),
    ("Kannada", (_span(0xC85, 0xC8C), _span(0xC95, 0xCA8)), None),
    ("Malayalam", (_span(0xD05, 0xD0C), _span(0xD15, 0xD28)), None),
    ("Sinhala", (_span(0xD85, 0xD96),), None),
    ("Thai", (_span(0xE01, 0xE2E),), "เป็นมนุษย์สุดประเสริฐเลิศคุณค่า"),
    ("Lao", (_span(0xE81, 0xE82), _span(0xE94, 0xE97), _span(0xE99, 0xE9F)), None),
    ("Tibetan", (_span(0xF40, 0xF47), _span(0xF49, 0xF6A)), None),
    ("Myanmar", (_span(0x1000, 0x102A),), None),
    ("Georgian", (_span(0x10D0, 0x10F0),), "სწრაფი ყავისფერი მელა"),
    ("Ethiopic", (_span(0x1200, 0x1248),), None),
    ("Khmer", (_span(0x1780, 0x17A2),), None),
    ("Hiragana", (_span(0x3041, 0x3096),), "いろはにほへと ちりぬるを わかよたれそ"),
    ("Katakana", (_span(0x30A1, 0x30FA),), "イロハニホヘト チリヌルヲ"),
    ("CJK ideographs", (_span(0x4E00, 0x4FFF),), "永和九年，岁在癸丑，暮春之初"),
    ("Hangul", (_span(0xAC00, 0xACFF),), "다람쥐 헌 쳇바퀴에 타고파"),
    ("Arrows", (_span(0x2190, 0x2199),), None),
    ("Math operators", (_span(0x2200, 0x221E),), None),
    ("Box drawing", (_span(0x2500, 0x251C),), None),
    ("Currency", (range(0x20AC, 0x20AD), range(0x24, 0x25), range(0xA3, 0xA4), range(0xA5, 0xA6), range(0x20B9, 0x20BA)),
     None),
    ("Emoji", (_span(0x1F600, 0x1F64F),), "😀😃😄😁😆😅😂🙂🙃😉😊😇"),
)
COVERED = 0.9
PARTIAL = 0.25


@dataclass
class FontInfo:
    container: str = ""                # TrueType / OpenType (CFF) / collection / WOFF / WOFF2
    outlines: str = ""                 # TrueType (glyf) / CFF / CFF2
    names: dict[str, str] = field(default_factory=dict)
    weight: int = 0
    width: int = 0
    italic: bool = False
    monospaced: bool = False
    fs_type: int = 0
    vendor: str = ""
    units_per_em: int = 0
    created: str = ""
    modified: str = ""
    glyphs: int = 0
    characters: set[int] = field(default_factory=set)
    axes: list[tuple] = field(default_factory=list)       # (tag, min, default, max)
    instances: int = 0
    features: list[str] = field(default_factory=list)
    colour: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    index: int = 0                     # position in a collection

    @property
    def display_name(self) -> str:
        return (self.names.get("full name") or " ".join(filter(None, (self.names.get("family"),
                                                                      self.names.get("style")))) or "(unnamed)")


@dataclass
class FontFile:
    kind: str                          # sfnt | collection | woff | woff2
    fonts: list[FontInfo] = field(default_factory=list)
    sfnt: bytes = b""                  # the font data a renderer can read (WOFF unpacked; WOFF2 only when decompressed)
    notes: list[str] = field(default_factory=list)
    woff2_header: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# sfnt tables
# --------------------------------------------------------------------------- #

def _tables(data: bytes, offset: int = 0) -> dict[str, tuple[int, int]]:
    """{tag: (offset, length)} of the sfnt starting at offset."""
    version, count = struct.unpack_from(">4sH", data, offset)
    if version not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1"):
        raise GraphicsError("not a TrueType / OpenType font")
    if count > MAX_TABLES:
        raise GraphicsError("too many font tables")
    tables = {}
    for number in range(count):
        tag, _checksum, start, length = struct.unpack_from(">4sIII", data, offset + 12 + 16 * number)
        if start + length > len(data):
            raise GraphicsError(f"font table {tag!r} past the end of the file")
        tables[tag.decode("latin-1")] = (start, length)
    return tables


def _names(data: bytes, start: int, length: int) -> dict[str, str]:
    _format, count, strings = struct.unpack_from(">HHH", data, start)
    found: dict[int, tuple[int, str]] = {}
    for number in range(min(count, 4096)):
        platform, encoding, language, name_id, size, offset = struct.unpack_from(">HHHHHH", data, start + 6 + 12 * number)
        if name_id not in NAME_IDS:
            continue
        raw = data[start + strings + offset:start + strings + offset + size]
        if platform in (0, 3) and (platform == 0 or encoding in (0, 1, 10)):
            text = raw.decode("utf-16-be", errors="replace")
            rank = 3 if (platform == 3 and language == 0x409) else 2
        elif platform == 1 and encoding == 0:
            text = raw.decode("mac_roman", errors="replace")
            rank = 1 if language == 0 else 0
        else:
            continue
        if rank > found.get(name_id, (-1, ""))[0]:
            found[name_id] = (rank, " ".join(text.split())[:600])
    return {NAME_IDS[key]: value for key, (_rank, value) in sorted(found.items()) if value}


def _cmap(data: bytes, start: int, length: int, limit: int = 1_200_000) -> set[int]:
    """Code points mapped by the best Unicode subtable (full repertoire 12 / 13 first, then BMP 4, 6, 0)."""
    _version, count = struct.unpack_from(">HH", data, start)
    candidates = []
    for number in range(min(count, 256)):
        platform, encoding, offset = struct.unpack_from(">HHI", data, start + 4 + 8 * number)
        if platform == 0 or (platform == 3 and encoding in (1, 10)) or (platform == 3 and encoding == 0):
            subtable = start + offset
            fmt = struct.unpack_from(">H", data, subtable)[0]
            rank = {12: 5, 13: 4, 4: 3, 6: 2, 0: 1}.get(fmt, 0)
            if platform == 3 and encoding == 0:
                rank -= 1                       # symbol fonts: their codes live in the private area
            candidates.append((rank, subtable, fmt))
    if not candidates:
        return set()
    _rank, subtable, fmt = max(candidates)
    codes: set[int] = set()
    spanned = 0                    # code points walked: overlapping ranges of a hostile font would never end
    if fmt == 4:
        segments = struct.unpack_from(">H", data, subtable + 6)[0] // 2
        ends = struct.unpack_from(f">{segments}H", data, subtable + 14)
        starts = struct.unpack_from(f">{segments}H", data, subtable + 16 + 2 * segments)
        for first, last in zip(starts, ends):
            if first == 0xFFFF:
                continue
            spanned += max(0, last - first + 1)
            if spanned > limit:
                break
            codes.update(range(first, last + 1))
    elif fmt in (12, 13):
        groups = struct.unpack_from(">I", data, subtable + 12)[0]
        for number in range(min(groups, 200_000)):
            first, last, _glyph = struct.unpack_from(">III", data, subtable + 16 + 12 * number)
            last = min(last, 0x10FFFF)
            spanned += max(0, last - first + 1)
            if spanned > limit:
                break
            codes.update(range(first, last + 1))
    elif fmt == 6:
        first, count = struct.unpack_from(">HH", data, subtable + 6)
        codes.update(range(first, first + count))
    elif fmt == 0:
        glyphs = data[subtable + 6:subtable + 6 + 256]
        codes.update(code for code, glyph in enumerate(glyphs) if glyph)
    return codes


def _features(data: bytes, start: int) -> list[str]:
    """Feature tags of a GSUB / GPOS table."""
    feature_list = struct.unpack_from(">H", data, start + 6)[0]
    base = start + feature_list
    count = struct.unpack_from(">H", data, base)[0]
    return [data[base + 2 + 6 * i:base + 6 + 6 * i].decode("latin-1") for i in range(min(count, 2000))]


def _fixed(value: int) -> float:
    return value / 65536


def _date(seconds: int) -> str:
    try:
        return (MAC_EPOCH + datetime.timedelta(seconds=seconds)).date().isoformat() if seconds > 0 else ""
    except OverflowError:
        return ""


def read_sfnt(data: bytes, offset: int = 0, index: int = 0) -> FontInfo:
    tables = _tables(data, offset)
    info = FontInfo(index=index, tables=sorted(tables))
    version = data[offset:offset + 4]
    info.outlines = "CFF2" if "CFF2" in tables else "CFF" if "CFF " in tables or version == b"OTTO" else \
        "TrueType" if "glyf" in tables else "bitmap only" if ("EBDT" in tables or "CBDT" in tables) else "unknown"
    info.container = "OpenType (CFF)" if info.outlines.startswith("CFF") else "TrueType"
    if "name" in tables:
        info.names = _names(data, *tables["name"])
    if "OS/2" in tables:
        start, length = tables["OS/2"]
        if length >= 68:
            info.weight, info.width, info.fs_type = struct.unpack_from(">HHH", data, start + 4)
            info.vendor = data[start + 58:start + 62].decode("latin-1").strip()
            selection = struct.unpack_from(">H", data, start + 62)[0]
            info.italic = bool(selection & 0x1)
    if "head" in tables:
        start, _length = tables["head"]
        info.units_per_em = struct.unpack_from(">H", data, start + 18)[0]
        created, modified = struct.unpack_from(">qq", data, start + 20)
        info.created, info.modified = _date(created), _date(modified)
        if not info.italic:
            info.italic = bool(struct.unpack_from(">H", data, start + 44)[0] & 0x2)
    if "maxp" in tables:
        info.glyphs = struct.unpack_from(">H", data, tables["maxp"][0] + 4)[0]
    if "post" in tables:
        start, _length = tables["post"]
        info.monospaced = struct.unpack_from(">I", data, start + 12)[0] != 0
    if "cmap" in tables:
        info.characters = _cmap(data, *tables["cmap"])
    if "fvar" in tables:
        start, _length = tables["fvar"]
        axes_offset, _reserved, axis_count, axis_size, instances = struct.unpack_from(">HHHHH", data, start + 4)
        for number in range(min(axis_count, 64)):
            tag, low, default, high = struct.unpack_from(">4siii", data, start + axes_offset + axis_size * number)
            info.axes.append((tag.decode("latin-1"), _fixed(low), _fixed(default), _fixed(high)))
        info.instances = instances
    features: list[str] = []
    for table in ("GSUB", "GPOS"):
        if table in tables:
            try:
                features += [tag.strip() for tag in _features(data, tables[table][0])]
            except struct.error:
                continue
    info.features = sorted(set(features))
    info.colour = [name.strip() for name in ("COLR", "SVG ", "sbix", "CBDT") if name in tables]
    return info


# --------------------------------------------------------------------------- #
# Containers: collections, WOFF, WOFF2
# --------------------------------------------------------------------------- #

def woff_to_sfnt(data: bytes) -> bytes:
    """A WOFF 1 file turned back into the sfnt it wraps (zlib-compressed tables inflated, sizes checked)."""
    signature, flavor, _length, count, _reserved, total = struct.unpack_from(">4sIIHHI", data, 0)
    if signature != b"wOFF":
        raise GraphicsError("not a WOFF file")
    if count > MAX_TABLES or total > MAX_SFNT_BYTES:
        raise GraphicsError("WOFF too large")
    entries = []
    unpacked = 0
    for number in range(count):
        tag, offset, compressed, original, checksum = struct.unpack_from(">4sIIII", data, 44 + 20 * number)
        if offset + compressed > len(data):
            raise GraphicsError("WOFF table past the end of the file")
        unpacked += original
        if unpacked > MAX_SFNT_BYTES:                # the tables together, not only each one
            raise GraphicsError("WOFF too large")
        raw = data[offset:offset + compressed]
        if compressed < original:
            inflater = zlib.decompressobj()
            raw = inflater.decompress(raw, original)
        if len(raw) != original:
            raise GraphicsError(f"WOFF table {tag!r} has the wrong size")
        entries.append((tag, checksum, raw))
    entries.sort(key=lambda item: item[0])
    power = 1
    while power * 2 <= count:
        power *= 2
    head = struct.pack(">IHHHH", flavor, count, power * 16, max(0, (power.bit_length() - 1)), count * 16 - power * 16)
    directory, body = [], []
    offset = 12 + 16 * count
    for tag, checksum, raw in entries:
        directory.append(struct.pack(">4sIII", tag, checksum, offset, len(raw)))
        padding = (4 - len(raw) % 4) % 4
        body += [raw, b"\x00" * padding]
        offset += len(raw) + padding
    return head + b"".join(directory) + b"".join(body)


WOFF2_SCRIPT = (
    "import sys\n"
    "from fontTools.ttLib import woff2\n"
    "with open(sys.argv[1], 'rb') as source, open(sys.argv[2], 'wb') as target:\n"
    "    woff2.decompress(source, target)\n"
)


def woff2_to_sfnt(path: Path, python: str | Path) -> bytes:
    """A WOFF2 decompressed by fontTools in the agent's Python (sandboxed: no network, writes only its folder)."""
    import tempfile

    from engine.formats.common.programs import ConversionFailed, run_program

    with tempfile.TemporaryDirectory(prefix="carlegid-woff2-") as folder:
        work = Path(folder)
        target = work / "font.ttf"
        try:
            run_program([str(python), "-I", "-c", WOFF2_SCRIPT, str(Path(path).resolve()), str(target)], work,
                        timeout_s=WOFF2_TIMEOUT_S, readable=[Path(path).resolve()],
                        max_output_bytes=MAX_SFNT_BYTES)
        except ConversionFailed as exc:
            text = str(exc)
            if "No module named" in text:
                raise GraphicsError("reading WOFF2 needs fontTools and brotli in the agent's Python "
                                    "(pip install fonttools brotli there)") from exc
            raise GraphicsError(f"WOFF2 not decompressed: {text[-300:]}") from exc
        if not target.is_file():
            raise GraphicsError("WOFF2 not decompressed")
        check_size(target, MAX_SFNT_BYTES)
        return target.read_bytes()


@guarded
def read_font(path: Path, python: str | Path | None = None) -> FontFile:
    """The font file's fonts (a collection has several); WOFF2 is decompressed when the agent's Python is given."""
    check_size(path)
    data = Path(path).read_bytes()
    signature = data[:4]
    if signature == b"wOFF":
        sfnt = woff_to_sfnt(data)
        font = FontFile("woff", [read_sfnt(sfnt)], sfnt)
        font.fonts[0].container = f"WOFF ({font.fonts[0].container})"
        return font
    if signature == b"wOF2":
        _sig, flavor, _length, count, _reserved, total = struct.unpack_from(">4sIIHHI", data, 0)
        header = {"flavour": "CFF" if flavor == 0x4F54544F else "TrueType" if flavor in (0x00010000, 0x74727565)
                  else "collection" if flavor == 0x74746366 else hex(flavor), "tables": count, "sfnt bytes": total}
        if python is None:
            return FontFile("woff2", [], b"", ["the tables of a WOFF2 are read through fontTools in the agent's "
                                                "Python (inspect_file reads them)"], header)
        sfnt = woff2_to_sfnt(path, python)
        inner = read_font_bytes(sfnt)
        inner.kind = "woff2"
        inner.woff2_header = header
        for info in inner.fonts:
            info.container = f"WOFF2 ({info.container})"
        return inner
    return read_font_bytes(data)


def read_font_bytes(data: bytes) -> FontFile:
    if data[:4] == b"ttcf":
        count = struct.unpack_from(">I", data, 8)[0]
        if count == 0 or count > MAX_FONTS_IN_COLLECTION:
            raise GraphicsError(f"font collection with {count} fonts")
        offsets = struct.unpack_from(f">{count}I", data, 12)
        font = FontFile("collection", [read_sfnt(data, offset, index) for index, offset in enumerate(offsets)], data)
        for info in font.fonts:
            info.container = f"collection ({info.container})"
        return font
    return FontFile("sfnt", [read_sfnt(data)], data)


# --------------------------------------------------------------------------- #
# Descriptions
# --------------------------------------------------------------------------- #

def coverage(characters: set[int]) -> list[tuple[str, float, str | None]]:
    """(script, share of its core characters mapped, sample) for the scripts at least partly covered."""
    found = []
    for name, spans, sample in SCRIPTS:
        core = [code for span in spans for code in span]
        share = sum(1 for code in core if code in characters) / len(core)
        if share >= PARTIAL:
            if sample is None:
                sample = "".join(chr(code) for code in core if code in characters)[:48]
            found.append((name, share, sample))
    return found


def embedding_text(fs_type: int) -> str:
    """OS/2 fsType: what the licence lets documents do with the embedded font."""
    level = fs_type & 0x000F
    text = {0: "installable (no embedding restriction)", 2: "restricted: must not be embedded",
            4: "preview & print embedding", 8: "editable embedding"}.get(level, f"fsType {fs_type}")
    if fs_type & 0x0100:
        text += ", no subsetting"
    if fs_type & 0x0200:
        text += ", bitmap embedding only"
    return text


def describe_font(info: FontInfo) -> list[str]:
    weight = WEIGHTS.get(round(info.weight / 100) * 100, str(info.weight)) if info.weight else ""
    style = ", ".join(filter(None, [weight, WIDTHS.get(info.width, "") if info.width not in (0, 5) else "",
                                    "italic" if info.italic else "", "monospaced" if info.monospaced else ""]))
    lines = [f"{info.display_name}: {info.container}, {info.outlines} outlines, {info.glyphs} glyphs, "
             f"{len(info.characters)} characters mapped" + (f", {style}" if style else "")
             + (f", {info.units_per_em} units per em" if info.units_per_em else "")]
    for key in ("family", "style", "typographic family", "typographic style", "version", "PostScript name",
                "designer", "manufacturer", "copyright", "trademark", "licence", "licence URL", "vendor URL",
                "description", "sample text"):
        if info.names.get(key):
            lines.append(f"  {key}: {info.names[key][:300]}")
    if info.vendor:
        lines.append(f"  vendor id: {info.vendor}")
    if info.created or info.modified:
        lines.append(f"  created {info.created or '?'}, modified {info.modified or '?'}")
    lines.append(f"  embedding: {embedding_text(info.fs_type)}")
    if info.axes:
        axes = ", ".join(f"{tag} {low:g}-{high:g} (default {default:g})" for tag, low, default, high in info.axes)
        lines.append(f"  variable font: axes {axes}; {info.instances} named instances")
    if info.features:
        lines.append("  OpenType features: " + " ".join(info.features[:60]))
    if info.colour:
        lines.append("  colour glyphs: " + ", ".join(info.colour))
    covered = coverage(info.characters)
    if covered:
        lines.append("  scripts: " + ", ".join(f"{name}{'' if share >= COVERED else f' (partial, {share:.0%})'}"
                                               for name, share, _sample in covered))
    else:
        lines.append("  scripts: none of the common scripts (a symbol or icon font?)")
    return lines


def describe(path: Path, font: FontFile) -> str:
    head = {"collection": f"Font collection {Path(path).name}: {len(font.fonts)} fonts",
            "woff": f"WOFF web font {Path(path).name}", "woff2": f"WOFF2 web font {Path(path).name}",
            "sfnt": f"Font file {Path(path).name}"}[font.kind]
    lines = [head + "."]
    if font.woff2_header and not font.fonts:
        header = font.woff2_header
        lines.append(f"Flavour {header['flavour']}, {header['tables']} tables, {header['sfnt bytes']:,} bytes unpacked.")
    for info in font.fonts[:MAX_FONTS_IN_COLLECTION]:
        lines += describe_font(info)
    lines += font.notes
    return "\n".join(lines)


def short_description(path: Path) -> str:
    font = read_font(path)
    if not font.fonts:
        return f"WOFF2 web font, {font.woff2_header.get('flavour', '')} flavour, {font.woff2_header.get('tables')} tables"
    info = font.fonts[0]
    scripts = [name for name, share, _ in coverage(info.characters) if share >= COVERED]
    more = f" (+{len(font.fonts) - 1} more fonts)" if len(font.fonts) > 1 else ""
    return (f"font {info.display_name}{more}, {info.container}, {info.glyphs} glyphs"
            + (f", scripts: {', '.join(scripts[:8])}" if scripts else "")
            + (", variable" if info.axes else ""))


# --------------------------------------------------------------------------- #
# Sample sheet
# --------------------------------------------------------------------------- #

SHEET_WIDTH = 1400
MARGIN = 40


def sample_sheet(font: FontFile, index: int = 0, text: str = "", width: int = SHEET_WIDTH):
    """An RGB image: the font's name and data, the pangram at several sizes, alphabet, digits, every covered script."""
    from PIL import Image, ImageDraw, ImageFont

    from engine.formats.graphics.raster import font as ui_font

    if not font.sfnt:
        raise GraphicsError("this font's outlines are not available (WOFF2 without fontTools in the agent's Python)")
    if not 0 <= index < max(1, len(font.fonts)):
        raise GraphicsError(f"the collection has {len(font.fonts)} fonts (index 0-{len(font.fonts) - 1})")
    info = font.fonts[index] if font.fonts else FontInfo()

    def face(size: int):
        try:
            return ImageFont.truetype(io.BytesIO(font.sfnt), size, index=index if font.kind == "collection" else 0)
        except OSError as exc:
            raise GraphicsError(f"the font cannot be drawn: {exc}") from exc

    rows: list[tuple[str, int, bool]] = []          # (text, size, in the font itself)
    rows.append((info.display_name, 30, False))
    data_line = f"{info.container} · {info.glyphs} glyphs · {len(info.characters)} characters"
    if info.names.get("version"):
        data_line += f" · {info.names['version'][:60]}"
    rows.append((data_line, 16, False))
    sample = text or info.names.get("sample text") or PANGRAM
    for size in (12, 18, 24, 36, 48, 72):
        rows.append((sample, size, True))
    rows.append(("ABCDEFGHIJKLMNOPQRSTUVWXYZ", 32, True))
    rows.append(("abcdefghijklmnopqrstuvwxyz", 32, True))
    rows.append(("0123456789 .,:;!?&@#%()[]{}+-=*/\"'«»€$£", 32, True))
    for name, share, script_sample in coverage(info.characters):
        if name in ("Latin",) or not script_sample:
            continue
        rows.append((f"{name}{'' if share >= COVERED else ' (partial)'}", 14, False))
        rows.append((script_sample, 30, True))
    height = MARGIN * 2 + sum(int(size * 1.6) + 6 for _text, size, _own in rows)
    sheet = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(sheet)
    y = MARGIN
    for line, size, own in rows:
        typeface = face(size) if own else ui_font(size, bold=size >= 30)
        draw.text((MARGIN, y), line, fill=(20, 20, 20) if own else (90, 90, 110), font=typeface)
        y += int(size * 1.6) + 6
        if size == 16 and not own:
            draw.line((MARGIN, y - 4, width - MARGIN, y - 4), fill=(200, 200, 210), width=1)
    return sheet
