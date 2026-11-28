"""New sketches from verifiable part definitions (a template, part files or the library)."""

from __future__ import annotations

import difflib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.parts import DEFAULT_LAYER, VIEW_ELEMENT, VIEWS, Library, PartDef, parse_fzp
from engine.formats.fritzing.sketch import (
    Instance, Sketch, checks, load_sketch, netlist,
    parse_sketch, read_container,
)
from engine.formats.fritzing.xmlsafe import FritzingError, escape, tag

from engine.formats.fritzing.writer.common import DEFAULT_VERSION, PART_Z, WIRE_STYLE, WIRE_Z, _indented
from engine.formats.fritzing.writer.elements import _number, note_lines, resolve_endpoint, seen_connectors, wire_lines


# --------------------------------------------------------------------------- #
# New sketches from verifiable parts
# --------------------------------------------------------------------------- #

@dataclass
class PartSource:
    module: str
    path: str
    definition: PartDef | None
    origin: str
    properties: dict[str, str] = field(default_factory=dict)
    layers: dict[str, str] = field(default_factory=dict)
    views: list[str] = field(default_factory=list)
    connectors: set[str] = field(default_factory=set)
    bundle: dict[str, bytes] = field(default_factory=dict)       # files to put in the .fzz (custom parts)


def _svg_member_names(definition: PartDef) -> list[tuple[str, str]]:
    """(view folder, file name) of the SVGs a part definition needs."""
    found = []
    for view, info in definition.views.items():
        image = str(info.get("image") or "")
        if image:
            folder, _, name = image.replace("\\", "/").rpartition("/")
            found.append((folder.split("/")[-1] if folder else view, name))
    return found


def _bundle_from_files(fzp: Path, definition: PartDef, data: bytes, warnings: list[str]) -> dict[str, bytes]:
    bundle = {fzp.name if fzp.name.startswith("part.") else f"part.{fzp.name}": data}
    for folder, name in _svg_member_names(definition):
        candidates = [fzp.parent.parent / "svg" / fzp.parent.name / folder / name, fzp.parent / folder / name,
                      fzp.parent / name, fzp.parent / f"svg.{folder}.{name}"]
        found = next((c for c in candidates if c.is_file() and c.stat().st_size < 16 * 1024 * 1024), None)
        if found is None:
            warnings.append(f"{fzp.name}: SVG {folder}/{name} not found next to it (Fritzing needs it to draw the part)")
            continue
        bundle[f"svg.{folder}.{name}"] = found.read_bytes()
    return bundle


def catalog(template: Path | None, part_files: list[Path], library: Library | None,
            warnings: list[str]) -> tuple[dict[str, PartSource], dict[str, Instance], Sketch | None]:
    """Every part module a new sketch may use, and the template's instances by title."""
    sources: dict[str, PartSource] = {}
    template_parts: dict[str, Instance] = {}
    sketch = None
    for path in part_files:
        container = read_container(path)
        for name, data in container.members.items():
            if not name.lower().endswith(".fzp"):
                continue
            definition = parse_fzp(data, f"{path.name}:{name}")
            if container.kind == "fzpz":
                bundle = dict(container.members)
            else:
                bundle = _bundle_from_files(path, definition, data, warnings)
            sources[definition.module_id] = PartSource(definition.module_id, Path(name).name, definition,
                                                       f"part file {path.name}", bundle=bundle,
                                                       views=[v for v in VIEWS if v in definition.views] or list(VIEWS))
    if template is not None:
        sketch, container = load_sketch(template, library)
        for instance in sketch.parts():
            template_parts.setdefault(instance.title.lower(), instance)
            if instance.module in sources:
                continue
            definition = sketch.definition(instance)
            bundle = {}
            if instance.module in sketch.bundled:
                member = sketch.bundled[instance.module].source.removeprefix("bundled ")
                bundle[member] = container.members[member]
                for folder, name in _svg_member_names(sketch.bundled[instance.module]):
                    for candidate in (f"svg.{folder}.{name}", name):
                        if candidate in container.members:
                            bundle[candidate] = container.members[candidate]
                            break
            sources[instance.module] = PartSource(
                instance.module, instance.path, definition, f"template {template.name}", dict(instance.properties),
                {v: e.attrs.get("layer", "") for v, e in instance.views.items()}, list(instance.views),
                set(definition.connectors) if definition else seen_connectors(sketch, instance.module), bundle)
    return sources, template_parts, sketch


def _library_source(library: Library, module: str) -> PartSource | None:
    definition = library.get(module)
    if definition is None:
        return None
    path = library.files[module]
    bundle = {}
    if path.parent.name == "user":          # the user's own parts exist only on this computer: bundled like custom ones
        bundle = _bundle_from_files(path, definition, path.read_bytes(), [])
    return PartSource(module, str(path), definition, f"parts library {path.parent}", bundle=bundle,
                      views=[v for v in VIEWS if v in definition.views] or list(VIEWS))


def _suggestions(text: str, sources: dict[str, PartSource], library: Library | None) -> str:
    names = list(sources) + (list(library.files) if library else [])
    titles = {} if library is None else {t.lower(): m for m, t in library.titles.items()}
    close = difflib.get_close_matches(text, names, n=3, cutoff=0.6)
    close += [titles[t] for t in difflib.get_close_matches(text.lower(), list(titles), n=3, cutoff=0.5)
              if titles[t] not in close]
    return f" (did you mean {', '.join(close[:4])}?)" if close else ""


@dataclass
class Created:
    sketch: Sketch
    files: dict[str, bytes]
    fz_name: str
    log: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def create_sketch(spec: dict, name: str, template: Path | None = None, part_files: list[Path] | None = None,
                  library: Library | None = None) -> Created:
    warnings: list[str] = []
    sources, template_parts, template_sketch = catalog(template, list(part_files or []), library, warnings)
    parts = spec.get("parts")
    if not isinstance(parts, list) or not parts:
        raise FritzingError("parts must be a non-empty list of {ref, module | from, properties}")
    resolved: list[tuple[str, PartSource, dict[str, str]]] = []
    unknown = []
    refs = set()
    for number, part in enumerate(parts, 1):
        if not isinstance(part, dict):
            raise FritzingError(f"part {number} is not an object")
        ref = str(part.get("ref") or part.get("title") or "").strip()
        if not ref or ref.lower() in refs or "." in ref:
            raise FritzingError(f"part {number}: a unique ref without dots is needed (e.g. R1)")
        refs.add(ref.lower())
        properties: dict[str, str] = {}
        source = None
        if part.get("from"):
            instance = template_parts.get(str(part["from"]).strip().lower())
            if instance is None:
                raise FritzingError(f"part {ref}: the template has no part titled {part['from']!r}"
                                    if template_sketch else f"part {ref}: 'from' needs a template sketch")
            source = sources[instance.module]
            properties.update(instance.properties)
        else:
            module = str(part.get("module") or "").strip()
            source = sources.get(module) or (_library_source(library, module) if library and module else None)
            if source is None:
                unknown.append(f"{ref}: {module or '(no module)'}{_suggestions(module, sources, library)}")
                continue
            sources.setdefault(module, source)
        for key, value in (part.get("properties") or {}).items():
            properties[str(key)] = str(value)
        resolved.append((ref, source, properties))
    if unknown:
        where = []
        if template_sketch is not None:
            where.append(f"template parts: {', '.join(sorted({s.module for s in sources.values()})[:30])}")
        if library and library.folders:
            where.append(f"parts library: {', '.join(str(f) for f in library.folders)}")
        raise FritzingError(
            "these parts cannot be verified, so no sketch was written (a wrong moduleIdRef makes Fritzing drop the "
            "part): " + "; ".join(unknown) + ". Usable parts come from a template sketch (template), part files "
            "(.fzp/.fzpz in part_files) or Fritzing's parts library on this computer (setting fritzing.parts_dir, "
            "e.g. the fritzing-parts folder)" + (" - " + "; ".join(where) if where else ": none is available now"))
    version = template_sketch.version if template_sketch is not None and template_sketch.version else DEFAULT_VERSION
    unit = "    "
    columns = max(1, int(len(resolved) ** 0.5 + 0.999))
    spacing = {"breadboard": 160.0, "schematic": 180.0, "pcb": 110.0}
    index = 5001
    indexes: dict[str, str] = {}
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', tag("module", {"fritzingVersion": version}, close=False)]
    if spec.get("title"):
        lines.append(unit + f"<title>{escape(str(spec['title']), quote=False)}</title>")
    lines.append(unit + "<instances>")
    body: dict[str, list[str]] = {}
    positions: dict[str, dict[str, tuple[float, float]]] = {}
    for n, (ref, source, properties) in enumerate(resolved):
        indexes[ref.lower()] = str(index)
        index += 1
        positions[ref.lower()] = {view: (60 + (n % columns) * spacing[view], 60 + (n // columns) * spacing[view])
                                  for view in VIEWS}
    # Connections: endpoints resolved against the parts' known connectors
    shared_connects: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
    wires: list[list[str]] = []
    log = []

    def endpoint(text) -> tuple[str, PartSource, str]:
        raw = str(text).strip()
        for i in range(len(raw) - 1, 0, -1):
            if raw[i] != "." or raw[:i].lower() not in indexes:
                continue
            ref, connector = raw[:i].lower(), raw[i + 1:]
            source = next(s for r, s, _ in resolved if r.lower() == ref)
            if source.definition is not None:
                found = source.definition.connector(connector)
                if found is None:
                    names = ", ".join(c.id + (f" ({c.name})" if c.name else "")
                                      for c in list(source.definition.connectors.values())[:40])
                    raise FritzingError(f"{raw}: no such connector; {source.module} has {names}")
                return ref, source, found.id
            if connector in source.connectors:
                return ref, source, connector
            raise FritzingError(f"{raw}: connector not verifiable (the template uses only "
                                f"{', '.join(sorted(source.connectors)) or 'none'} of {source.module})")
        raise FritzingError(f"connection endpoint {raw!r}: use REF.connector with a ref of parts")

    wire_index = 9001
    for number, item in enumerate(spec.get("connections") or [], 1):
        ends = [item.get("from"), item.get("to")] if isinstance(item, dict) else list(item) if isinstance(item, list) else []
        if len(ends) != 2:
            raise FritzingError(f"connection {number}: give [\"R1.connector0\", \"LED1.anode\"] or {{from, to}}")
        (ra, sa, ca), (rb, sb, cb) = endpoint(ends[0]), endpoint(ends[1])
        view = next((v for v in VIEWS if v in sa.views and v in sb.views), None)
        if view is None:
            raise FritzingError(f"connection {number}: the two parts share no view")
        la = sa.layers.get(view) or (sa.definition.layer(view) if sa.definition else DEFAULT_LAYER[view])
        lb = sb.layers.get(view) or (sb.definition.layer(view) if sb.definition else DEFAULT_LAYER[view])
        wire = str(wire_index)
        wire_index += 1
        wire_layer = WIRE_STYLE[view][0]
        wires.append(wire_lines(wire, f"Wire{len(wires) + 1}", view, positions[ra][view], positions[rb][view],
                                [(indexes[ra], ca, la), (indexes[rb], cb, lb)], WIRE_Z[view] + len(wires) * 0.00001,
                                unit))
        shared_connects.setdefault((ra, view), []).append((ca, wire, "connector0", wire_layer))
        shared_connects.setdefault((rb, view), []).append((cb, wire, "connector1", wire_layer))
        log.append(f"{view}: wire {ends[0]} - {ends[1]}")
    for ref, source, properties in resolved:
        key = ref.lower()
        part_lines = [tag("instance", {"moduleIdRef": source.module, "modelIndex": indexes[key], "path": source.path},
                          close=False)]
        part_lines += [unit + tag("property", {"name": k, "value": v}) for k, v in properties.items()]
        part_lines += [unit + f"<title>{escape(ref, quote=False)}</title>", unit + "<views>"]
        for view in source.views or VIEWS:
            if view not in VIEWS:
                continue
            layer = source.layers.get(view) or (source.definition.layer(view) if source.definition else DEFAULT_LAYER[view])
            x, y = positions[key][view]
            part_lines.append(unit * 2 + tag(VIEW_ELEMENT[view], {"layer": layer}, close=False))
            part_lines.append(unit * 3 + tag("geometry", {"z": _number(PART_Z[view] + len(body) * 0.0001),
                                                          "x": _number(x), "y": _number(y)}))
            connects = shared_connects.get((key, view), [])
            if connects:
                part_lines.append(unit * 3 + "<connectors>")
                by_connector: dict[str, list] = {}
                for cid, wire, end, wire_layer in connects:
                    by_connector.setdefault(cid, []).append((wire, end, wire_layer))
                for cid, items in by_connector.items():
                    part_lines += [unit * 4 + tag("connector", {"connectorId": cid, "layer": layer}, close=False),
                                   unit * 5 + tag("geometry", {"x": "0", "y": "0"}), unit * 5 + "<connects>"]
                    part_lines += [unit * 6 + tag("connect", {"connectorId": end, "modelIndex": wire, "layer": wl})
                                   for wire, end, wl in items]
                    part_lines += [unit * 5 + "</connects>", unit * 4 + "</connector>"]
                part_lines.append(unit * 3 + "</connectors>")
            part_lines.append(unit * 2 + f"</{VIEW_ELEMENT[view]}>")
        part_lines += [unit + "</views>", "</instance>"]
        body[key] = part_lines
    for part_lines in body.values():
        lines += _indented(part_lines, unit, 2)
    for wire in wires:
        lines += _indented(wire, unit, 2)
    for n, text in enumerate(spec.get("notes") or [], 1):
        lines += _indented(note_lines(str(index + 5000 + n), f"Note{n}", str(text), "breadboard", 60,
                                      60 + (len(resolved) // columns + 1) * spacing["breadboard"], unit), unit, 2)
    lines += [unit + "</instances>", "</module>", ""]
    data = "\n".join(lines).encode("utf-8")
    bundled = {s.module: s.definition for s in sources.values() if s.bundle and s.definition is not None}
    fz_name = f"{name}.fz"
    sketch = parse_sketch(data, fz_name, library, bundled, fz_name)
    # Fill the definitions known only through the template (core parts it holds no .fzp for) and read the result back
    for _, source, _ in resolved:
        if source.definition is not None:
            sketch.defs.setdefault(source.module, source.definition)
    found = checks(sketch)
    if found.one_sided or found.missing_targets or found.dangling_wire_ends:
        raise FritzingError("internal error: the generated sketch does not pass the reader's checks")
    nets = netlist(sketch)
    for line in log:
        view = line.split(":", 1)[0]
        a, b = line.split(": wire ", 1)[1].split(" - ")
        ia, ca = resolve_endpoint(sketch, a)
        ib, cb = resolve_endpoint(sketch, b)
        if nets[view].roots.get((ia.index, ca)) != nets[view].roots.get((ib.index, cb)):
            raise FritzingError(f"internal error: {a} - {b} not connected in the generated sketch")
    files = {fz_name: data}
    used_modules = {s.module for _, s, _ in resolved}
    for source in sources.values():
        if source.module in used_modules:
            files.update(source.bundle)
    origins = sorted({f"{s.module} ({s.origin})" for _, s, _ in resolved})
    return Created(sketch, files, fz_name, ["parts: " + ", ".join(origins)] + log, warnings)


def write_created(created: Created, target: Path) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in created.files.items():
            out.writestr(name, data)
    return target
