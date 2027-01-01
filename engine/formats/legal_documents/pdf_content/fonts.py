"""Fonts of a content stream: ToUnicode CMaps, encodings, glyph names and widths (FontInfo)."""

from __future__ import annotations

import re

from engine.formats.legal_documents.pdf_content.geometry import DEFAULT_WIDTH, _number


# --------------------------------------------------------------------------- #
# Fonts
# --------------------------------------------------------------------------- #

def _hex_bytes(text: str) -> bytes:
    text = re.sub(r"\s+", "", text)
    if len(text) % 2:
        text += "0"
    return bytes.fromhex(text)


def _utf16(data: bytes) -> str:
    try:
        return data.decode("utf-16-be")
    except UnicodeDecodeError:
        return data.decode("latin-1")


MAX_TO_UNICODE = 200_000            # codes of one ToUnicode CMap (a hostile one cannot fill the memory)


def parse_to_unicode(data: bytes) -> dict[int, str]:
    """code -> text of a ToUnicode CMap (bfchar and bfrange, bounded)."""
    text = data.decode("latin-1", errors="replace")
    mapping: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for source, target in re.findall(r"<([0-9A-Fa-f\s]+)>\s*<([0-9A-Fa-f\s]*)>", block):
            mapping[int.from_bytes(_hex_bytes(source), "big")] = _utf16(_hex_bytes(target))
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for low, high, rest in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f\s]*>|\[[^\]]*\])", block):
            lo, hi = int(low, 16), int(high, 16)
            if hi < lo or hi - lo > 65535 or len(mapping) + hi - lo > MAX_TO_UNICODE:
                continue
            if rest.startswith("["):
                for offset, target in enumerate(re.findall(r"<([0-9A-Fa-f\s]*)>", rest)):
                    mapping[lo + offset] = _utf16(_hex_bytes(target))
            else:
                start = _hex_bytes(rest[1:-1])
                base = int.from_bytes(start, "big") if start else 0
                width = max(len(start), 2, ((base + hi - lo).bit_length() + 7) // 8)   # never an OverflowError
                for offset in range(hi - lo + 1):
                    mapping[lo + offset] = _utf16((base + offset).to_bytes(width, "big"))
        if len(mapping) > MAX_TO_UNICODE:
            break
    return mapping


def _encoding_table(name: str) -> list[str] | None:
    try:
        from pypdf._codecs import charset_encoding
    except ImportError:                       # pypdf internals moved: Latin-1 is the fallback
        return None
    return charset_encoding.get(name)


def _glyph_char(name: str) -> str | None:
    try:
        from pypdf._codecs import adobe_glyphs
    except ImportError:
        return None
    found = adobe_glyphs.get(name if name.startswith("/") else "/" + name)
    if found is None and re.fullmatch(r"/?uni[0-9A-Fa-f]{4}", name):
        return chr(int(name[-4:], 16))
    return found


def _core_widths(base_font: str) -> dict[str, float] | None:
    try:
        from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
    except ImportError:
        return None
    name = base_font.lstrip("/").split("+", 1)[-1]
    aliases = {"Arial": "Helvetica", "Arial-Bold": "Helvetica-Bold", "TimesNewRoman": "Times-Roman",
               "CourierNew": "Courier"}
    metrics = CORE_FONT_METRICS.get(aliases.get(name, name))
    return dict(metrics.character_widths) if metrics is not None else None


class FontInfo:
    """Widths and text of the codes of one font resource."""

    def __init__(self, font):
        font = font.get_object() if font is not None else {}
        self.subtype = str(font.get("/Subtype", ""))
        self.two_byte = self.subtype == "/Type0"
        self.widths: dict[int, float] = {}
        self.default = DEFAULT_WIDTH
        self.scale = 1 / 1000                       # glyph space -> text space (Type3: the FontMatrix)
        self.to_unicode: dict[int, str] = {}
        self.encoding: dict[int, str] = {}
        try:
            self._load(font)
        except Exception:                           # noqa: BLE001 - a damaged font keeps the defaults
            pass

    def _load(self, font) -> None:
        unicode_stream = font.get("/ToUnicode")
        if unicode_stream is not None:
            unicode_stream = unicode_stream.get_object()
            if hasattr(unicode_stream, "get_data"):
                self.to_unicode = parse_to_unicode(unicode_stream.get_data()[:4_000_000])
        if self.two_byte:
            descendants = font.get("/DescendantFonts")
            descendant = descendants.get_object()[0].get_object() if descendants else {}
            self.default = _number(descendant.get("/DW", 1000), 1000) / 1000
            entries = list(descendant.get("/W", []) or [])
            index = 0
            while index < len(entries) and len(self.widths) < 70_000:
                first = int(_number(entries[index]))
                nxt = entries[index + 1].get_object() if index + 1 < len(entries) else None
                if isinstance(nxt, list):
                    for offset, value in enumerate(nxt):
                        self.widths[first + offset] = _number(value) / 1000
                    index += 2
                else:
                    last = int(_number(nxt))
                    value = _number(entries[index + 2]) / 1000 if index + 2 < len(entries) else self.default
                    for code in range(first, min(last, first + 65535) + 1):
                        self.widths[code] = value
                    index += 3
            return
        if self.subtype == "/Type3":
            matrix = font.get("/FontMatrix", [0.001, 0, 0, 0.001, 0, 0])
            self.scale = _number(matrix[0], 0.001)
        self._load_encoding(font)
        widths = font.get("/Widths")
        if widths is not None:
            first = int(_number(font.get("/FirstChar", 0)))
            for offset, value in enumerate(widths.get_object()):
                self.widths[first + offset] = _number(value) * self.scale
            descriptor = font.get("/FontDescriptor")
            if descriptor is not None:
                self.default = _number(descriptor.get_object().get("/MissingWidth", 0)) * self.scale or DEFAULT_WIDTH
            return
        core = _core_widths(str(font.get("/BaseFont", "")))
        if core:
            self.default = core.get("default", 500) / 1000
            for code in range(256):
                char = self.encoding.get(code, chr(code))
                if char in core:
                    self.widths[code] = core[char] / 1000

    def _load_encoding(self, font) -> None:
        encoding = font.get("/Encoding")
        encoding = encoding.get_object() if encoding is not None else None
        base_name = "/StandardEncoding" if self.subtype == "/Type1" else "/WinAnsiEncoding"
        differences = []
        if isinstance(encoding, str):
            base_name = str(encoding)
        elif encoding is not None and hasattr(encoding, "get"):
            base_name = str(encoding.get("/BaseEncoding", base_name))
            differences = list(encoding.get("/Differences", []) or [])
        table = _encoding_table(base_name)
        for code in range(256):
            self.encoding[code] = table[code] if table is not None and code < len(table) else chr(code)
        code = 0
        for item in differences:
            item = item.get_object() if hasattr(item, "get_object") else item
            if isinstance(item, (int, float)) and not isinstance(item, bool):
                code = int(item)
            else:
                char = _glyph_char(str(item))
                if char is not None and 0 <= code < 256:
                    self.encoding[code] = char
                code += 1

    def codes(self, raw: bytes) -> list[tuple[bytes, int]]:
        if self.two_byte:
            return [(raw[i:i + 2], int.from_bytes(raw[i:i + 2], "big")) for i in range(0, len(raw) - 1, 2)]
        return [(raw[i:i + 1], raw[i]) for i in range(len(raw))]

    def width(self, code: int) -> float:
        return self.widths.get(code, self.default)

    def text(self, code: int) -> str:
        if code in self.to_unicode:
            return self.to_unicode[code]
        if self.two_byte:
            return chr(code) if 32 <= code < 0xD800 else ""
        return self.encoding.get(code, chr(code))
