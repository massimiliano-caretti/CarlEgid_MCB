"""What a page draws (glyphs, runs, fills, images), the interpreter of its streams, the rewriting of removed glyphs."""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.formats.legal_documents.pdf_content.geometry import (
    CLEAR_OPERATORS, DEFAULT_WIDTH, FILL_OPERATORS, IDENTITY, MAX_FORM_DEPTH, MAX_OPERATORS, SHOW_OPERATORS,
    _number, _raw_bytes, _resolve, apply, area, bounds, mul, transform_box,
)
from engine.formats.legal_documents.pdf_content.fonts import FontInfo


# --------------------------------------------------------------------------- #
# What a page draws
# --------------------------------------------------------------------------- #

@dataclass
class Glyph:
    raw: bytes
    text: str
    box: tuple
    advance: float                  # text space advance (glyph width * size + Tc / Tw spacing) * Th
    kern: float = 0.0               # the TJ numbers just before this glyph in the original operator


@dataclass
class TextRun:
    unit: object                    # the stream unit (page or form) holding the operator
    op_index: int
    glyphs: list[Glyph]
    color: tuple | None
    render_mode: int
    font_size: float                # on the page (the matrices applied)
    hidden_layer: bool
    order: int
    font_scale: float = 0.0         # Tfs * Th of the operator (to turn a removed width into a TJ displacement)
    tail_kern: float = 0.0          # TJ numbers after the last glyph

    @property
    def text(self) -> str:
        return "".join(g.text for g in self.glyphs)

    @property
    def box(self) -> tuple:
        return bounds([(g.box[0], g.box[1]) for g in self.glyphs] + [(g.box[2], g.box[3]) for g in self.glyphs])


@dataclass
class Fill:
    box: tuple
    color: tuple | None
    order: int
    hidden_layer: bool


@dataclass
class ImageDraw:
    unit: object
    op_index: int
    box: tuple
    order: int
    name: str


@dataclass
class StreamUnit:
    """One content stream: the page's own content or a form XObject (operations parsed once, rewritten in place)."""
    key: str
    stream: object                  # the pypdf ContentStream
    owner: object                   # the page, or the form XObject stream
    is_page: bool


@dataclass
class PageScan:
    number: int
    box: tuple
    runs: list[TextRun] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    images: list[ImageDraw] = field(default_factory=list)
    units: list[StreamUnit] = field(default_factory=list)
    truncated: bool = False

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)


def _color_from(operands) -> tuple | None:
    try:
        values = [float(v) for v in operands]
    except (TypeError, ValueError):
        return None
    if len(values) == 1:
        return (values[0],) * 3
    if len(values) == 3:
        return tuple(values)
    if len(values) == 4:
        c, m, y, k = values
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def hidden_layers(reader_root) -> set:
    """Indirect references (idnum) of the optional-content groups that are OFF in the default configuration."""
    hidden = set()
    try:
        properties = reader_root.get("/OCProperties")
        if properties is None:
            return hidden
        properties = properties.get_object()
        default = properties.get("/D", {}).get_object()
        groups = [g for g in properties.get("/OCGs", []) or []]
        if str(default.get("/BaseState", "/ON")) == "/OFF":
            on = {getattr(g, "idnum", id(g)) for g in default.get("/ON", []) or []}
            hidden |= {getattr(g, "idnum", id(g)) for g in groups} - on
        for group in default.get("/OFF", []) or []:
            hidden.add(getattr(group, "idnum", id(group)))
    except Exception:                               # noqa: BLE001 - malformed optional content: nothing hidden
        return set()
    return hidden


def _ocg_hidden(reference, hidden: set) -> bool:
    """An /OC entry (a group or a membership dictionary) is hidden when its groups are OFF."""
    if reference is None:
        return False
    idnum = getattr(reference, "idnum", None)
    if idnum in hidden:
        return True
    try:
        entry = reference.get_object()
        if str(entry.get("/Type", "")) == "/OCMD":
            groups = entry.get("/OCGs")
            groups = groups.get_object() if groups is not None else []
            if not isinstance(groups, list):
                groups = [groups]
            ids = [getattr(g, "idnum", None) for g in groups]
            policy = str(entry.get("/P", "/AnyOn"))
            off = [i in hidden for i in ids]
            if not ids:
                return False
            return all(off) if policy in ("/AnyOn",) else any(off) if policy == "/AllOn" else not any(off) \
                if policy == "/AllOff" else not all(off)
    except Exception:                               # noqa: BLE001
        return False
    return False


class Interpreter:
    """Walks the content of one page (and its forms) and records runs, fills and images."""

    def __init__(self, pdf, hidden: set, max_operators: int = MAX_OPERATORS):
        self.pdf = pdf
        self.hidden = hidden
        self.max_operators = max_operators
        self.fonts: dict[int, FontInfo] = {}
        self.units: dict[str, StreamUnit] = {}

    def font(self, resource) -> FontInfo:
        key = getattr(resource, "idnum", None) or id(resource)
        if key not in self.fonts:
            self.fonts[key] = FontInfo(resource)
        return self.fonts[key]

    def scan_page(self, page, number: int) -> PageScan:
        from pypdf.generic import ContentStream

        box = tuple(float(v) for v in (page.cropbox if "/CropBox" in page else page.mediabox))
        scan = PageScan(number, (min(box[0], box[2]), min(box[1], box[3]), max(box[0], box[2]), max(box[1], box[3])))
        contents = page.get_contents()
        if contents is None:
            return scan
        if not isinstance(contents, ContentStream):
            contents = ContentStream(contents, self.pdf)
        unit = StreamUnit(f"page{number}", contents, page, True)
        scan.units.append(unit)
        self._order = 0
        self._run(unit, page.get("/Resources"), IDENTITY, scan, 0, False)
        return scan

    def _form_unit(self, xobject, scan: PageScan) -> StreamUnit | None:
        from pypdf.generic import ContentStream

        key = f"form{getattr(xobject, 'idnum', id(xobject))}"
        if key in self.units:
            unit = self.units[key]
        else:
            stream = xobject.get_object()
            try:
                unit = StreamUnit(key, ContentStream(stream, self.pdf), stream, False)
            except Exception:                       # noqa: BLE001 - an unreadable form is skipped
                return None
            self.units[key] = unit
        if unit not in scan.units:
            scan.units.append(unit)
        return unit

    def _run(self, unit: StreamUnit, resources, ctm: tuple, scan: PageScan, depth: int, hidden_parent: bool) -> None:
        resources = _resolve(resources) or {}
        fonts = _resolve(resources.get("/Font")) or {}
        xobjects = _resolve(resources.get("/XObject")) or {}
        properties = _resolve(resources.get("/Properties")) or {}
        state = {"ctm": ctm, "fill": (0.0, 0.0, 0.0), "fill_components": 1, "font": None, "size": 0.0, "Tc": 0.0,
                 "Tw": 0.0, "Th": 1.0, "TL": 0.0, "Tr": 0, "Ts": 0.0}
        stack: list[dict] = []
        marked: list[bool] = []
        path: list[tuple] = []
        rects: list[tuple] = []          # the path's rectangles (a path of rectangles only fills each one)
        curves = False
        tm = tlm = IDENTITY
        operations = unit.stream.operations
        if len(operations) > self.max_operators:
            scan.truncated = True
            operations = operations[: self.max_operators]
        for index, (operands, operator) in enumerate(operations):
            hidden_now = hidden_parent or any(marked)
            if operator == b"q":
                stack.append(dict(state))
            elif operator == b"Q":
                if stack:
                    state = stack.pop()
            elif operator == b"cm" and len(operands) == 6:
                state["ctm"] = mul(tuple(_number(v) for v in operands), state["ctm"])
            elif operator in (b"g", b"rg", b"k"):
                state["fill"] = _color_from(operands)
            elif operator in (b"sc", b"scn"):
                state["fill"] = _color_from(operands) if operands and not str(operands[-1]).startswith("/") else None
            elif operator == b"cs" and operands:
                state["fill"] = (0.0, 0.0, 0.0) if str(operands[0]) != "/Pattern" else None
            elif operator == b"re" and len(operands) == 4:
                x, y, w, h = (_number(v) for v in operands)
                corners = [apply(state["ctm"], x, y), apply(state["ctm"], x + w, y + h),
                           apply(state["ctm"], x + w, y), apply(state["ctm"], x, y + h)]
                path += corners
                rects.append(bounds(corners))
            elif operator in (b"m", b"l") and len(operands) == 2:
                path.append(apply(state["ctm"], _number(operands[0]), _number(operands[1])))
                curves = True
            elif operator in (b"c", b"v", b"y") and len(operands) >= 4:
                values = [_number(v) for v in operands]
                path += [apply(state["ctm"], values[i], values[i + 1]) for i in range(0, len(values) - 1, 2)]
                curves = True
            elif operator in FILL_OPERATORS:
                boxes = rects if rects and not curves else [bounds(path)] if len(path) >= 3 else []
                order = self._next()
                scan.fills += [Fill(box, state["fill"], order, hidden_now) for box in boxes if area(box) > 0]
                path, rects, curves = [], [], False
            elif operator in CLEAR_OPERATORS:
                path, rects, curves = [], [], False
            elif operator == b"BT":
                tm = tlm = IDENTITY
            elif operator == b"Tf" and len(operands) == 2:
                state["font"] = fonts.get(operands[0]) if hasattr(fonts, "get") else None
                state["size"] = _number(operands[1])
            elif operator in (b"Tc", b"Tw", b"TL", b"Ts") and operands:
                state[operator.decode()] = _number(operands[0])
            elif operator == b"Tz" and operands:
                state["Th"] = _number(operands[0], 100) / 100
            elif operator == b"Tr" and operands:
                state["Tr"] = int(_number(operands[0]))
            elif operator in (b"Td", b"TD") and len(operands) == 2:
                tx, ty = _number(operands[0]), _number(operands[1])
                if operator == b"TD":
                    state["TL"] = -ty
                tlm = mul((1, 0, 0, 1, tx, ty), tlm)
                tm = tlm
            elif operator == b"Tm" and len(operands) == 6:
                tlm = tm = tuple(_number(v) for v in operands)
            elif operator == b"T*":
                tlm = mul((1, 0, 0, 1, 0, -state["TL"]), tlm)
                tm = tlm
            elif operator in SHOW_OPERATORS:
                if operator in (b"'", b'"'):
                    if operator == b'"' and len(operands) == 3:
                        state["Tw"], state["Tc"] = _number(operands[0]), _number(operands[1])
                    tlm = mul((1, 0, 0, 1, 0, -state["TL"]), tlm)
                    tm = tlm
                tm = self._show(unit, index, operator, operands, state, tm, scan, hidden_now)
            elif operator == b"BDC" and operands:
                tag, props = operands[0], operands[1] if len(operands) > 1 else None
                hide = False
                if str(tag) == "/OC" and props is not None:
                    reference = properties.get(props) if isinstance(props, str) and hasattr(properties, "get") else props
                    hide = _ocg_hidden(reference, self.hidden)
                marked.append(hide)
            elif operator == b"BMC":
                marked.append(False)
            elif operator == b"EMC":
                if marked:
                    marked.pop()
            elif operator == b"Do" and operands and hasattr(xobjects, "get"):
                reference = xobjects.get(operands[0])
                if reference is None:
                    continue
                xobject = reference.get_object()
                subtype = str(xobject.get("/Subtype", ""))
                if subtype == "/Image":
                    box = transform_box(state["ctm"], 0, 0, 1, 1)
                    scan.images.append(ImageDraw(unit, index, box, self._next(), str(operands[0])))
                elif subtype == "/Form" and depth < MAX_FORM_DEPTH:
                    form_unit = self._form_unit(reference, scan)
                    if form_unit is None:
                        continue
                    matrix = tuple(_number(v) for v in xobject.get("/Matrix", IDENTITY))
                    hide = hidden_now or _ocg_hidden(xobject.get("/OC"), self.hidden)
                    self._run(form_unit, xobject.get("/Resources") or resources, mul(matrix, state["ctm"]), scan,
                              depth + 1, hide)
            elif operator == b"INLINE IMAGE":
                scan.images.append(ImageDraw(unit, index, transform_box(state["ctm"], 0, 0, 1, 1), self._next(),
                                             "inline image"))

    def _next(self) -> int:
        self._order += 1
        return self._order

    def _show(self, unit, index, operator, operands, state, tm, scan: PageScan, hidden: bool) -> tuple:
        font = self.font(state["font"]) if state["font"] is not None else FontInfo(None)
        size, th, tc, tw, ts = state["size"], state["Th"], state["Tc"], state["Tw"], state["Ts"]
        items = operands[0] if operator == b"TJ" and operands else operands[-1:] if operands else []
        if operator != b"TJ":
            items = [items[0]] if items else []
        glyphs: list[Glyph] = []
        render = mul((size * th, 0, 0, size, 0, ts), state["ctm"])
        kern = 0.0
        for item in items:
            if isinstance(item, (int, float)) or (hasattr(item, "as_numeric") and not isinstance(item, (str, bytes))):
                kern += _number(item)
                tm = mul((1, 0, 0, 1, -_number(item) / 1000 * size * th, 0), tm)
                continue
            for raw, code in font.codes(_raw_bytes(item)):
                width = font.width(code)
                spacing = tc + (tw if len(raw) == 1 and code == 32 else 0.0)
                advance = (width * size + spacing) * th
                matrix = mul(mul((size * th, 0, 0, size, 0, ts), tm), state["ctm"]) if size else mul(tm, state["ctm"])
                box = transform_box(matrix, 0, -0.2, width if width > 0 else DEFAULT_WIDTH, 0.8)
                glyphs.append(Glyph(raw, font.text(code), box, advance, kern))
                kern = 0.0
                tm = mul((1, 0, 0, 1, advance, 0), tm)
        if glyphs:
            scale = abs(render[3]) if abs(render[3]) > 0 else abs(render[0])
            scan.runs.append(TextRun(unit, index, glyphs, state["fill"], state["Tr"], scale, hidden, self._next(),
                                     size * th, kern))
        return tm


def scan_document(pdf, pages, max_operators: int = MAX_OPERATORS) -> tuple[list[PageScan], Interpreter]:
    root = pdf.trailer["/Root"].get_object() if hasattr(pdf, "trailer") else pdf._root_object
    interpreter = Interpreter(pdf, hidden_layers(root), max_operators)
    scans = []
    for number, page in enumerate(pages, 1):
        try:
            scans.append(interpreter.scan_page(page, number))
        except Exception:                            # noqa: BLE001 - a damaged page is reported empty
            scans.append(PageScan(number, (0, 0, 0, 0), truncated=True))
    return scans, interpreter


# --------------------------------------------------------------------------- #
# Rewriting: removed glyphs become displacements of the same width
# --------------------------------------------------------------------------- #

def _tj_array(run: TextRun, removed: set[int]):
    """The TJ operand of a run with the removed glyphs replaced by displacements (the layout stays the same)."""
    from pypdf.generic import ArrayObject, ByteStringObject, FloatObject

    parts = ArrayObject()
    pending = b""
    shift = 0.0
    scale = run.font_scale or 1.0
    for index, glyph in enumerate(run.glyphs):
        shift += glyph.kern                 # the original kerning before the glyph is kept
        if index in removed:
            if pending:
                parts.append(ByteStringObject(pending))
                pending = b""
            shift += -glyph.advance * 1000 / scale
        else:
            if shift:
                if pending:
                    parts.append(ByteStringObject(pending))
                    pending = b""
                parts.append(FloatObject(round(shift, 4)))
                shift = 0.0
            pending += glyph.raw
    if pending:
        parts.append(ByteStringObject(pending))
    shift += run.tail_kern
    if shift:
        parts.append(FloatObject(round(shift, 4)))
    return parts


def rewrite_unit(unit: StreamUnit, runs: list[TextRun], removed: dict[tuple[int, int], set[int]],
                 drop_ops: set[int]) -> int:
    """Rewrites one stream: glyphs removed from their operators, whole operators dropped. Returns glyphs removed.

    A Tj / TJ keeps its total advance (numbers in a TJ, with Tc / Tw spacing folded in), so the text after a removed
    word stays where it was; ' and " keep their line move (T*, and the spacing settings of ")."""
    by_op = {run.op_index: run for run in runs if run.unit is unit}
    operations = unit.stream.operations
    new_operations = []
    count = 0
    for index, (operands, operator) in enumerate(operations):
        if index in drop_ops:
            continue
        key = (id(unit), index)
        if key not in removed or index not in by_op:
            new_operations.append((operands, operator))
            continue
        run = by_op[index]
        gone = removed[key]
        count += len(gone)
        if operator == b'"' and len(operands) == 3:
            new_operations.append(([operands[0]], b"Tw"))
            new_operations.append(([operands[1]], b"Tc"))
        if operator in (b"'", b'"'):
            new_operations.append(([], b"T*"))
        new_operations.append(([_tj_array(run, gone)], b"TJ"))
    unit.stream.operations = new_operations
    return count
