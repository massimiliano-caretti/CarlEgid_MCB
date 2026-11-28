"""Fritzing sketches and parts in words, and the netlist as a dict or as text."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from engine.formats.fritzing.parts import VIEWS, Library, PartDef

from engine.formats.fritzing.sketch.model import PART_SUFFIXES, Sketch, load_parts, load_sketch, read_container
from engine.formats.fritzing.sketch.netlist import bom, checks, netlist, view_differences


# --------------------------------------------------------------------------- #
# Descriptions
# --------------------------------------------------------------------------- #

MAX_LISTED = 40


def _clip(items: list[str], limit: int = MAX_LISTED) -> list[str]:
    return items[:limit] + ([f"... and {len(items) - limit} more"] if len(items) > limit else [])


def net_line(sketch: Sketch, net: list[tuple[str, str]]) -> str:
    return ", ".join(sketch.connector_label(*e) for e in net)


def describe_sketch(sketch: Sketch, title: str = "") -> str:
    nets = netlist(sketch)
    found = checks(sketch)
    counts = Counter(i.kind for i in sketch.instances)
    lines = [f"Fritzing sketch {title or sketch.name}" + (f" (saved by Fritzing {sketch.version})" if sketch.version else "")]
    lines.append(f"{counts['part']} parts, {counts['wire']} wires, {counts['note']} notes"
                 + (f", {counts['breadboard']} breadboards" if counts["breadboard"] else "")
                 + (f", {counts['symbol']} schematic symbols/net labels" if counts["symbol"] else "")
                 + (f", {counts['board']} PCB boards" if counts["board"] else ""))
    rows = bom(sketch)
    lines.append(f"\nParts list (BOM, {len(rows)} lines):")
    for row in rows[:MAX_LISTED]:
        properties = ", ".join(f"{k} {v}" for k, v in list(row["properties"].items())[:6])
        lines.append(f"- {row['count']}x {row['title']} [{row['module']}] {', '.join(row['refs'][:12])}"
                     + (f": {properties}" if properties else ""))
    if len(rows) > MAX_LISTED:
        lines.append(f"... and {len(rows) - MAX_LISTED} more lines")
    for kind, label in (("board", "PCB boards"), ("breadboard", "Breadboards")):
        items = [f"{i.title or i.index} [{i.module}]" for i in sketch.instances if i.kind == kind]
        if items:
            lines.append(f"{label}: " + ", ".join(_clip(items, 10)))
    lines.append("\nNetlist per view (computed from the connections; wires, part buses and net labels followed):")
    for view in VIEWS:
        current = nets[view]
        header = (f"{view}: {len(current.nets)} nets, {current.wires} wires/traces, {current.connections} connection "
                  f"entries")
        lines.append(header)
        for number, net in enumerate(current.nets[:MAX_LISTED], 1):
            lines.append(f"  N{number}: {net_line(sketch, net)}")
        if len(current.nets) > MAX_LISTED:
            lines.append(f"  ... and {len(current.nets) - MAX_LISTED} more nets")
        if current.assumed_strips:
            lines.append(f"  (strips of {', '.join(current.assumed_strips)} ASSUMED from the pin names: the breadboard's "
                         "definition is not in the file; power rails not followed)")
    differences = view_differences(sketch, nets)
    lines.append("\nDifferences between views:")
    if not differences:
        lines.append("none: every view connects the same parts' pins (among the parts drawn in both).")
    else:
        lines.append("(connected in one view, not in another: Fritzing shows them as dashed ratsnest lines still to "
                     "route; a mistake when the views were meant to match)")
        empty = {d["missing_in"] for d in differences if not nets[d["missing_in"]].connections}
        for view in sorted(empty):
            source = sorted({d["connected_in"] for d in differences if d["missing_in"] == view})
            pending = {frozenset(d["net"]) for d in differences if d["missing_in"] == view}
            lines.append(f"- {view}: nothing connected/routed yet ({len(pending)} nets of {', '.join(source)} "
                         "still to route)")
        listed = [d for d in differences if d["missing_in"] not in empty]
        for item in listed[:MAX_LISTED]:
            pieces = " | ".join(", ".join(piece) for piece in item["split"])
            lines.append(f"- connected in {item['connected_in']}, NOT in {item['missing_in']}: {pieces}")
        if len(listed) > MAX_LISTED:
            lines.append(f"... and {len(listed) - MAX_LISTED} more")
    problems = []
    if found.dangling_wire_ends:
        problems.append("wire ends connected to nothing: " + "; ".join(_clip(found.dangling_wire_ends, 15)))
    if found.one_sided:
        problems.append("one-sided connections (written on one endpoint only; Fritzing may drop them): "
                        + "; ".join(_clip(found.one_sided, 15)))
    if found.missing_targets:
        problems.append("connections to missing instances: " + "; ".join(_clip(found.missing_targets, 15)))
    problems += sketch.problems
    if problems:
        lines.append("\nProblems found:")
        lines += [f"- {p}" for p in problems]
    if found.unconnected:
        lines.append("\nUnconnected pins (from the part definitions):")
        for part, pins in list(found.unconnected.items())[:MAX_LISTED]:
            lines.append(f"- {part}: " + ", ".join(_clip(pins, 20)))
    if found.unknown_definitions:
        where = (f"not found in the parts library ({', '.join(str(f) for f in sketch.library.folders)})"
                 if sketch.library and sketch.library.folders else
                 "no Fritzing parts library on this computer (setting fritzing.parts_dir)")
        lines.append(f"\nPart definitions not in the file (core parts live in Fritzing's library; {where}): "
                     + ", ".join(_clip(found.unknown_definitions, 20))
                     + ". For these parts pin names, internal buses and unconnected pins are unknown.")
    notes = [i for i in sketch.instances if i.kind == "note" and i.text]
    if notes:
        lines.append("\nNotes:")
        lines += [f"- {n.title or 'note'} [{', '.join(n.views) or '-'}]: {n.text[:600]}" for n in notes[:20]]
    if sketch.bundled:
        lines.append("\nCustom parts included in the file:")
        for part in sketch.bundled.values():
            lines.append("- " + part_summary(part))
    programs = sketch.root.child("programs")
    if programs is not None and programs.children:
        lines.append("Programs: " + ", ".join(p.text.strip() or p.attrs.get("language", "") for p in programs.children[:10]))
    if sketch.other_files:
        lines.append("Other files in the .fzz: " + ", ".join(_clip(sketch.other_files, 15)))
    return "\n".join(lines)


def part_summary(part: PartDef, connectors: int = 40) -> str:
    names = [c.id + (f" ({c.name})" if c.name and c.name != c.id else "") for c in part.connectors.values()]
    properties = ", ".join(f"{k} {v}" for k, v in list(part.properties.items())[:8])
    views = ", ".join(f"{v}: {d.get('image') or '-'}" for v, d in part.views.items())
    return (f"{part.title or part.module_id} [moduleId {part.module_id}]" + (f" - {properties}" if properties else "")
            + f"; {len(part.connectors)} connectors: " + ", ".join(_clip(names, connectors))
            + (f"; buses: {len(part.buses)}" if part.buses else "") + (f"; views: {views}" if views else ""))


def describe_parts(path: Path, parts: list[PartDef], svgs: int = 0) -> str:
    lines = [f"Fritzing part file {path.name}: {len(parts)} part definition(s)" + (f", {svgs} SVG files" if svgs else "")]
    for part in parts:
        lines.append("- " + part_summary(part, 80))
        if part.description:
            lines.append(f"  description: {part.description[:400]}")
    return "\n".join(lines)


def describe_file(path: Path, library: Library | None = None) -> tuple[str, Sketch | None]:
    """The description of any Fritzing file, and its sketch (None for a part file)."""
    if path.suffix.lower() in PART_SUFFIXES:
        container = read_container(path)
        parts = load_parts(path)
        svgs = sum(1 for n in container.members if n.lower().endswith(".svg"))
        return describe_parts(path, parts, svgs), None
    sketch, _ = load_sketch(path, library)
    return describe_sketch(sketch, path.name), sketch


def short_description(path: Path) -> str:
    """One line for an uploaded attachment."""
    if path.suffix.lower() in PART_SUFFIXES:
        parts = load_parts(path)
        return f"Fritzing part: {', '.join((p.title or p.module_id) for p in parts[:3])}; " \
               f"{sum(len(p.connectors) for p in parts)} connectors"
    sketch, _ = load_sketch(path)
    nets = netlist(sketch)
    counts = Counter(i.kind for i in sketch.instances)
    differences = view_differences(sketch, nets)
    return (f"Fritzing sketch: {counts['part']} parts, {counts['wire']} wires; nets breadboard "
            f"{len(nets['breadboard'].nets)}, schematic {len(nets['schematic'].nets)}, pcb {len(nets['pcb'].nets)}"
            + (f"; {len(differences)} differences between views" if differences else "")
            + (f"; {len(sketch.bundled)} custom parts" if sketch.bundled else ""))


def netlist_dict(sketch: Sketch) -> dict:
    nets = netlist(sketch)

    def endpoint(e):
        instance = sketch.by_index.get(e[0])
        definition = sketch.definition(instance) if instance else None
        found = definition.connectors.get(e[1]) if definition else None
        return {"part": instance.title if instance else e[0], "model_index": e[0], "connector": e[1],
                "name": found.name if found else ""}

    return {"sketch": sketch.name, "fritzing_version": sketch.version,
            "views": {view: [{"net": n, "connectors": [endpoint(e) for e in net]}
                             for n, net in enumerate(nets[view].nets, 1)] for view in VIEWS},
            "differences": view_differences(sketch, nets)}


def netlist_text(sketch: Sketch) -> str:
    nets = netlist(sketch)
    lines = [f"Netlist of {sketch.name} (computed by CarlEgid from the sketch's connections)"]
    for view in VIEWS:
        lines.append(f"\n[{view}] {len(nets[view].nets)} nets")
        lines += [f"N{n}: {net_line(sketch, net)}" for n, net in enumerate(nets[view].nets, 1)]
    differences = view_differences(sketch, nets)
    if differences:
        lines.append("\n[differences between views]")
        lines += [f"connected in {d['connected_in']}, not in {d['missing_in']}: "
                  + " | ".join(", ".join(p) for p in d["split"]) for d in differences]
    return "\n".join(lines) + "\n"
