"""Fritzing sketches read into a model: the .fzz / .fz containers, part instances, wires and views."""

from __future__ import annotations

import html
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.parts import VIEW_TAGS, Library, PartDef, parse_fzp
from engine.formats.common.budget import check_size
from engine.formats.fritzing.xmlsafe import FritzingError, Node, parse


SKETCH_SUFFIXES = (".fzz", ".fz")
PART_SUFFIXES = (".fzp", ".fzpz")
FRITZING_SUFFIXES = SKETCH_SUFFIXES + PART_SUFFIXES
MAX_FILE_BYTES = 128 * 1024 * 1024
WIRE_MODULE = "WireModuleID"
NOTE_MODULE = "NoteModuleID"
SYMBOL_MODULE = re.compile(r"^(Ground|Power|PowerLabel|NetLabel|LeftNetLabel)ModuleID$|netlabel", re.IGNORECASE)
OTHER_MODULE = re.compile(r"ruler|logo|schematicframe|^frame|^hole", re.IGNORECASE)
BOARD_MODULE = re.compile(r"pcbmoduleid$", re.IGNORECASE)
VIA_MODULE = re.compile(r"^via", re.IGNORECASE)
STRIP_PIN = re.compile(r"^pin(\d+)([A-Ja-j])$")
# wireFlags (Fritzing's ViewGeometry): ratsnest lines are computed, never saved, but old files may hold them
PCB_TRACE_FLAG, RATSNEST_FLAG, SCHEMATIC_TRACE_FLAG = 4, 16, 128


def is_fritzing_file(path: Path) -> bool:
    return path.suffix.lower() in FRITZING_SUFFIXES


# --------------------------------------------------------------------------- #
# Containers
# --------------------------------------------------------------------------- #

@dataclass
class Container:
    path: Path
    kind: str                                         # fzz | fz | fzp | fzpz
    members: dict[str, bytes] = field(default_factory=dict)
    infos: dict[str, zipfile.ZipInfo] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def _limits():
    from engine.formats.common.budget import FileBudget

    return FileBudget(max_members=4000, max_member_bytes=64 * 1024 * 1024, max_total_bytes=256 * 1024 * 1024)


def read_zip(path: Path) -> Container:
    """Every regular member of a Fritzing zip, in memory, within the archive limits (FritzingError otherwise)."""
    from engine.formats.common.budget import ArchiveError, check_listing, member_target, read_capped, zip_members

    limits = _limits()
    container = Container(path, path.suffix.lower().lstrip("."))
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            members = zip_members(infos)
            check_listing(members, path.stat().st_size, limits)
            total = 0
            for info, member in zip(infos, members):
                if member.kind == "dir":
                    continue
                member_target(Path("/fritzing-archive"), info.filename)       # zip-slip names refused
                if member.kind != "file":
                    container.skipped.append(f"{info.filename}: link or special file not read")
                    continue
                with archive.open(info) as handle:
                    data = read_capped(handle, limits.max_member_bytes, FritzingError, f"member too large: {info.filename}")
                total += len(data)
                if total > limits.max_total_bytes:
                    raise FritzingError("contents too large")
                container.members[info.filename] = data
                container.infos[info.filename] = info
    except ArchiveError as exc:
        raise FritzingError(f"archive refused: {exc}") from exc
    except (zipfile.BadZipFile, OSError, EOFError, NotImplementedError, RuntimeError) as exc:
        raise FritzingError(f"cannot read the zip: {type(exc).__name__}: {exc}") from exc
    return container


def read_container(path: Path) -> Container:
    check_size(path, MAX_FILE_BYTES, FritzingError, "file too large ({size:,} bytes, limit {limit:,})")
    suffix = path.suffix.lower()
    if suffix in (".fzz", ".fzpz"):
        return read_zip(path)
    container = Container(path, suffix.lstrip("."))
    container.members[path.name] = path.read_bytes()
    return container


# --------------------------------------------------------------------------- #
# The sketch model
# --------------------------------------------------------------------------- #

@dataclass(eq=False)
class Instance:
    index: str
    module: str
    path: str
    title: str
    node: Node
    kind: str                                         # part | wire | note | symbol | via | breadboard | board | other
    properties: dict[str, str] = field(default_factory=dict)
    views: dict[str, Node] = field(default_factory=dict)
    home_view: str | None = None                      # wires: the one view they belong to
    text: str = ""                                    # notes: their text (HTML stripped)

    def geometry(self, view: str) -> dict[str, str]:
        element = self.views.get(view)
        found = element.child("geometry") if element is not None else None
        return found.attrs if found is not None else {}


def note_text(raw: str) -> str:
    text = re.sub(r"(?is)<(head|style)\b.*?</\1>", " ", raw)
    text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n", text)).strip()


def _kind(module: str, views: dict[str, Node]) -> str:
    if module == WIRE_MODULE:
        return "wire"
    if module == NOTE_MODULE:
        return "note"
    if SYMBOL_MODULE.search(module):
        return "symbol"
    if VIA_MODULE.search(module):
        return "via"
    if OTHER_MODULE.search(module):
        return "other"
    if BOARD_MODULE.search(module):
        return "board"
    if "breadboard" in module.lower() and set(views) <= {"breadboard"}:
        return "breadboard"
    return "part"


def _wire_home(views: dict[str, Node]) -> str | None:
    if len(views) == 1:
        return next(iter(views))
    for view, element in views.items():
        geometry = element.child("geometry")
        try:
            flags = int((geometry.attrs if geometry is not None else {}).get("wireFlags", "0") or 0)
        except ValueError:
            flags = 0
        if flags & RATSNEST_FLAG:
            return None
        if flags & SCHEMATIC_TRACE_FLAG:
            return "schematic"
        if flags & PCB_TRACE_FLAG:
            return "pcb"
        return "breadboard" if "breadboard" in views else view
    return None


@dataclass
class Sketch:
    name: str
    data: bytes                                       # the .fz bytes as read
    root: Node
    fz_member: str = ""                               # name of the .fz inside the .fzz ("" = a bare .fz)
    instances: list[Instance] = field(default_factory=list)
    by_index: dict[str, Instance] = field(default_factory=dict)
    bundled: dict[str, PartDef] = field(default_factory=dict)       # moduleId -> definition bundled in the .fzz
    defs: dict[str, PartDef] = field(default_factory=dict)          # every definition known (bundled + library)
    library: Library | None = None
    other_files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)               # read problems (bad bundled parts...)

    @property
    def version(self) -> str:
        return self.root.attrs.get("fritzingVersion", "")

    def find(self, text: str) -> Instance | None:
        """An instance by title (case-insensitive) or modelIndex."""
        key = str(text).strip()
        if key in self.by_index:
            return self.by_index[key]
        matches = [i for i in self.instances if i.title.lower() == key.lower()]
        return matches[0] if len(matches) == 1 else None

    def definition(self, instance: Instance) -> PartDef | None:
        return self.defs.get(instance.module)

    def parts(self) -> list[Instance]:
        return [i for i in self.instances if i.kind == "part"]

    def connector_label(self, index: str, cid: str) -> str:
        instance = self.by_index.get(index)
        if instance is None:
            return f"#{index}.{cid}"
        definition = self.definition(instance)
        found = definition.connectors.get(cid) if definition else None
        name = found.name if found and found.name and found.name != cid else ""
        return f"{instance.title or instance.module}.{cid}" + (f" ({name})" if name else "")


def parse_sketch(data: bytes, name: str, library: Library | None = None, bundled: dict[str, PartDef] | None = None,
                 fz_member: str = "") -> Sketch:
    root = parse(data, "sketch")
    if root.tag != "module":
        raise FritzingError("not a Fritzing sketch (the root element is not <module>)")
    sketch = Sketch(name, data, root, fz_member=fz_member, bundled=dict(bundled or {}), library=library)
    container = root.child("instances")
    for node in container.all("instance") if container is not None else []:
        index = node.attrs.get("modelIndex", "")
        module = node.attrs.get("moduleIdRef", "")
        views: dict[str, Node] = {}
        holder = node.child("views")
        for element in holder.children if holder is not None else []:
            if element.tag in VIEW_TAGS:
                views[VIEW_TAGS[element.tag]] = element
        properties = {p.attrs.get("name", ""): p.attrs.get("value", p.text.strip()) for p in node.all("property")
                      if p.attrs.get("name")}
        instance = Instance(index, module, node.attrs.get("path", ""), node.child_text("title"), node,
                            _kind(module, views), properties, views)
        if instance.kind == "wire":
            instance.home_view = _wire_home(views)
        if instance.kind == "note":
            instance.text = note_text(node.child_text("text"))
        sketch.instances.append(instance)
        if index:
            sketch.by_index.setdefault(index, instance)
    sketch.defs = dict(sketch.bundled)
    if library is not None:
        for module in {i.module for i in sketch.instances if i.kind in ("part", "breadboard", "symbol")}:
            if module not in sketch.defs:
                found = library.get(module)
                if found is not None:
                    sketch.defs[module] = found
    return sketch


def load_sketch(path: Path, library: Library | None = None) -> tuple[Sketch, Container]:
    """The sketch of a .fzz / .fz with its bundled part definitions (FritzingError when it cannot be read)."""
    container = read_container(path)
    bundled: dict[str, PartDef] = {}
    problems = []
    if container.kind == "fz":
        fz_name, fz_member = path.name, ""
    else:
        sketches = [n for n in container.members if n.lower().endswith(".fz")]
        if not sketches:
            raise FritzingError("no .fz sketch inside the .fzz")
        fz_name = fz_member = sketches[0]
        for name, data in container.members.items():
            if name.lower().endswith(".fzp"):
                try:
                    part = parse_fzp(data, f"bundled {name}")
                    bundled[part.module_id] = part
                except FritzingError as exc:
                    problems.append(f"bundled part {name} not read: {exc}")
    sketch = parse_sketch(container.members[fz_name], fz_name, library, bundled, fz_member)
    sketch.problems += problems + container.skipped
    sketch.other_files = [n for n in container.members if n != fz_member and not n.lower().endswith((".fzp", ".svg"))]
    return sketch, container


def load_parts(path: Path) -> list[PartDef]:
    container = read_container(path)
    found = []
    for name, data in container.members.items():
        if name.lower().endswith(".fzp"):
            found.append(parse_fzp(data, f"{path.name}:{name}" if container.kind == "fzpz" else str(path)))
    if not found:
        raise FritzingError("no .fzp part definition in the file")
    return found
