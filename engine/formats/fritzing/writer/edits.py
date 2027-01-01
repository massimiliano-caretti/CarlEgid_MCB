"""Safe edits of a sketch (properties, titles, connections, wires, notes), validated by reading back."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.parts import VIEWS, Library
from engine.formats.fritzing.sketch import (
    Container, Instance, Sketch, checks, connects_of, load_sketch, netlist,
    parse_sketch,
)
from engine.formats.fritzing.xmlsafe import FritzingError, escape, tag

from engine.formats.fritzing.writer.common import (
    MAX_OPERATIONS,
    SWAPPING_PROPERTIES,
    Splicer,
    WIRE_STYLE,
    WIRE_Z,
    _indented,
    _line_indent,
    _unit,
    append_child,
    remove_node,
)
from engine.formats.fritzing.writer.elements import (
    _float,
    _instances_node,
    _part,
    connector_layer,
    endpoint_position,
    next_index,
    next_title,
    note_lines,
    resolve_endpoint,
    wire_lines,
)


def op_set_property(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    instance = _part(sketch, op.get("part"))
    name, value = str(op.get("name") or "").strip(), str(op.get("value") if op.get("value") is not None else "")
    if not name:
        raise FritzingError("set_property needs name and value")
    splicer = Splicer(sketch.data)
    prop = next((p for p in instance.node.all("property") if p.attrs.get("name") == name), None)
    old = instance.properties.get(name)
    if prop is not None:
        start_tag = sketch.data[prop.start:prop.start_end].decode("utf-8")
        pattern = re.compile(r"(\svalue\s*=\s*)([\"'])(.*?)\2", re.DOTALL)
        if pattern.search(start_tag):
            new_tag = pattern.sub(lambda m: f'{m.group(1)}"{escape(value)}"', start_tag, count=1)
            splicer.replace(prop.start, prop.start_end, new_tag)
        elif not prop.self_closing:
            splicer.replace(prop.start_end, prop.end_start, escape(value, quote=False))
        else:
            splicer.replace(prop.start, prop.start_end, start_tag[:-2].rstrip() + f' value="{escape(value)}"/>')
    else:
        anchor = instance.node.all("property")
        line = tag("property", {"name": name, "value": value})
        if anchor:
            last = anchor[-1]
            splicer.insert(last.end, "\n" + _line_indent(sketch.data, last.start) + line)
        else:
            unit = _unit(sketch.data, instance.node)
            splicer.insert(instance.node.start_end, "\n" + _line_indent(sketch.data, instance.node.start) + unit + line)
    note = ""
    if name.lower() in SWAPPING_PROPERTIES:
        note = (f" (warning: in Fritzing '{name}' usually selects another part of the library; the file now says "
                f"{value!r} but Fritzing may keep the old part: if so change it in Fritzing's Inspector)")
    elif old is None:
        note = " (new property: Fritzing uses it only if the part defines it)"
    return splicer.apply(), f"{instance.title}: {name} {old!r} -> {value!r}{note}"


def op_set_title(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    instance = _part(sketch, op.get("part"))
    title = str(op.get("title") or "").strip()
    if not title:
        raise FritzingError("set_title needs title")
    if sketch.find(title) is not None and sketch.find(title) is not instance:
        raise FritzingError(f"another part is already titled {title!r}")
    splicer = Splicer(sketch.data)
    node = instance.node.child("title")
    if node is not None and not node.self_closing:
        splicer.replace(node.start_end, node.end_start, escape(title, quote=False))
    elif node is not None:
        splicer.replace(node.start, node.end, f"<title>{escape(title, quote=False)}</title>")
    else:
        append_child(splicer, instance.node, [f"<title>{escape(title, quote=False)}</title>"])
    return splicer.apply(), f"{instance.title or instance.index}: title -> {title!r}"


def add_connect(sketch: Sketch, instance: Instance, view: str, cid: str, target: str, target_cid: str,
                target_layer: str) -> bytes:
    """Writes <connect> on one endpoint (creating connectors / connector / connects when missing)."""
    element = instance.views[view]
    splicer = Splicer(sketch.data)
    unit = _unit(sketch.data, element)
    connect = tag("connect", {"connectorId": target_cid, "modelIndex": target, "layer": target_layer})
    layer = connector_layer(sketch, instance, view, cid)
    connector_block = [tag("connector", {"connectorId": cid, "layer": layer}, close=False),
                       unit + tag("geometry", {"x": "0", "y": "0"}), unit + "<connects>", unit * 2 + connect,
                       unit + "</connects>", "</connector>"]
    connectors = element.child("connectors")
    if connectors is None:
        append_child(splicer, element, ["<connectors>", *_indented(connector_block, unit), "</connectors>"])
        return splicer.apply()
    connector = next((c for c in connectors.all("connector") if c.attrs.get("connectorId") == cid), None)
    if connector is None:
        append_child(splicer, connectors, connector_block)
        return splicer.apply()
    connects = connector.child("connects")
    if connects is None:
        append_child(splicer, connector, ["<connects>", unit + connect, "</connects>"])
    else:
        append_child(splicer, connects, [connect])
    return splicer.apply()


def _reparse(sketch: Sketch, data: bytes) -> Sketch:
    return parse_sketch(data, sketch.name, sketch.library, sketch.bundled, sketch.fz_member)


def _shared_view(a: Instance, b: Instance, wanted: str | None) -> str:
    if wanted:
        view = str(wanted).lower().replace("view", "").strip()
        if view not in VIEWS:
            raise FritzingError(f"unknown view {wanted!r}: breadboard, schematic or pcb")
        for instance in (a, b):
            if view not in instance.views:
                raise FritzingError(f"{instance.title} is not drawn in the {view} view")
        return view
    for view in VIEWS:
        if view in a.views and view in b.views:
            return view
    raise FritzingError(f"{a.title} and {b.title} share no view")


def op_connect(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    a, ca = resolve_endpoint(sketch, op.get("from"))
    b, cb = resolve_endpoint(sketch, op.get("to"))
    if (a.index, ca) == (b.index, cb):
        raise FritzingError("a connector cannot be connected to itself")
    view = _shared_view(a, b, op.get("view"))
    nets = netlist(sketch)[view]
    if (a.index, ca) in nets.roots and nets.roots.get((a.index, ca)) == nets.roots.get((b.index, cb)):
        return sketch.data, f"{sketch.connector_label(a.index, ca)} and {sketch.connector_label(b.index, cb)} are " \
                            f"already connected in the {view} view (nothing changed)"
    la, lb = connector_layer(sketch, a, view, ca), connector_layer(sketch, b, view, cb)
    if op.get("direct"):
        data = add_connect(sketch, a, view, ca, b.index, cb, lb)
        current = _reparse(sketch, data)
        data = add_connect(current, current.by_index[b.index], view, cb, a.index, ca, la)
        return data, (f"{view}: direct connection {sketch.connector_label(a.index, ca)} - "
                      f"{sketch.connector_label(b.index, cb)}")
    wire_layer = WIRE_STYLE[view][0]
    if view == "pcb" and "copper1" in (la, lb) and "copper0" not in (la, lb):
        wire_layer = "copper1trace"
    index = str(next_index(sketch))
    title = next_title(sketch, "Wire")
    instances = _instances_node(sketch)
    unit = _unit(sketch.data, instances)
    z = max([_float(i.geometry(view).get("z")) for i in sketch.instances if i.kind == "wire" and i.home_view == view],
            default=WIRE_Z[view]) + 0.00001
    splicer = Splicer(sketch.data)
    append_child(splicer, instances, wire_lines(index, title, view, endpoint_position(a, view, ca),
                                                endpoint_position(b, view, cb), [(a.index, ca, la), (b.index, cb, lb)],
                                                z, unit, wire_layer))
    data = splicer.apply()
    for instance, cid, end in ((a, ca, "connector0"), (b, cb, "connector1")):
        current = _reparse(sketch, data)
        data = add_connect(current, current.by_index[instance.index], view, cid, index, end, wire_layer)
    kind = "wire" if view == "breadboard" else "trace"
    return data, (f"{view}: new {kind} {title} {sketch.connector_label(a.index, ca)} - "
                  f"{sketch.connector_label(b.index, cb)}")


def _wire_removal(sketch: Sketch, wire: Instance, splicer: Splicer) -> None:
    remove_node(splicer, wire.node)
    for instance in sketch.instances:
        if instance is wire:
            continue
        for element in instance.views.values():
            for _, target, _, connect in connects_of(element):
                if target == wire.index:
                    remove_node(splicer, connect)


def op_remove_wire(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    wire = _part(sketch, op.get("wire") or op.get("part"))
    if wire.kind != "wire":
        raise FritzingError(f"{wire.title} is not a wire (only wires and connections can be removed)")
    splicer = Splicer(sketch.data)
    _wire_removal(sketch, wire, splicer)
    return splicer.apply(), f"{wire.home_view or '?'}: wire {wire.title} removed"


def op_disconnect(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    a, ca = resolve_endpoint(sketch, op.get("from"))
    b, cb = resolve_endpoint(sketch, op.get("to"))
    view = _shared_view(a, b, op.get("view"))
    splicer = Splicer(sketch.data)
    removed = []
    for x, cx, y, cy in ((a, ca, b, cb), (b, cb, a, ca)):
        for cid, target, target_cid, connect in connects_of(x.views[view]):
            if cid == cx and target == y.index and target_cid == cy:
                remove_node(splicer, connect)
                removed.append("direct")
    data = splicer.apply()
    current = _reparse(sketch, data) if removed else sketch
    for title in [w.title for w in sketch.instances if w.kind == "wire" and w.home_view == view]:
        wire = current.find(title)
        if wire is None or wire.kind != "wire":
            continue
        ends = {cid: {(t, tc) for c, t, tc, _ in connects_of(wire.views[view]) if c == cid}
                for cid in ("connector0", "connector1")}
        if ((a.index, ca) in ends["connector0"] and (b.index, cb) in ends["connector1"]) or \
                ((b.index, cb) in ends["connector0"] and (a.index, ca) in ends["connector1"]):
            # one wire at a time, parsed again: a removed wire may hold a connect to the next one
            splicer = Splicer(current.data)
            _wire_removal(current, wire, splicer)
            data = splicer.apply()
            current = _reparse(current, data)
            removed.append(f"wire {wire.title}")
    label = f"{sketch.connector_label(a.index, ca)} - {sketch.connector_label(b.index, cb)}"
    if not removed:
        nets = netlist(sketch)[view]
        if nets.roots.get((a.index, ca)) is not None and nets.roots.get((a.index, ca)) == nets.roots.get((b.index, cb)):
            wires = sorted(w.title for w in sketch.instances if w.kind == "wire" and w.home_view == view)
            raise FritzingError(f"{label} are connected in the {view} view through other wires or parts, not by one wire: "
                                f"remove one of the wires on the path with remove_wire ({', '.join(wires[:20])})")
        raise FritzingError(f"{label} are not connected in the {view} view")
    return data, f"{view}: disconnected {label} ({', '.join(sorted(set(removed)))} removed)"


def op_add_note(sketch: Sketch, op: dict) -> tuple[bytes, str]:
    text = str(op.get("text") or "").strip()
    if not text:
        raise FritzingError("add_note needs text")
    view = str(op.get("view") or "breadboard").lower().replace("view", "").strip()
    if view not in VIEWS:
        raise FritzingError(f"unknown view {view!r}")
    xs = [_float(i.geometry(view).get("x")) for i in sketch.instances if i.geometry(view)]
    ys = [_float(i.geometry(view).get("y")) for i in sketch.instances if i.geometry(view)]
    instances = _instances_node(sketch)
    unit = _unit(sketch.data, instances)
    title = next_title(sketch, "Note")
    splicer = Splicer(sketch.data)
    append_child(splicer, instances, note_lines(str(next_index(sketch)), title, text, view, min(xs, default=0.0),
                                                max(ys, default=0.0) + 120, unit))
    return splicer.apply(), f"{view}: note {title} added"


OPERATIONS = {"set_property": op_set_property, "set_title": op_set_title, "connect": op_connect,
              "disconnect": op_disconnect, "remove_wire": op_remove_wire, "add_note": op_add_note}


@dataclass
class EditResult:
    data: bytes
    sketch: Sketch
    log: list[str] = field(default_factory=list)
    diff: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def net_sets(sketch: Sketch) -> dict[str, set[frozenset[str]]]:
    nets = netlist(sketch)
    return {view: {frozenset(sketch.connector_label(*e) for e in net) for net in nets[view].nets} for view in VIEWS}


def netlist_diff(before: Sketch, after: Sketch) -> list[str]:
    old, new = net_sets(before), net_sets(after)
    lines = []
    for view in VIEWS:
        for net in sorted(old[view] - new[view], key=sorted):
            lines.append(f"{view} - net {', '.join(sorted(net))}")
        for net in sorted(new[view] - old[view], key=sorted):
            lines.append(f"{view} + net {', '.join(sorted(net))}")
    return lines


def validate(before: Sketch, after: Sketch) -> tuple[list[str], list[str]]:
    """
    What the edit introduced, from the reader's checks on the result compared with the original's: errors
    (connections written on one endpoint only, connections to missing instances) and warnings (wire ends left
    unconnected, e.g. by removing one wire of a chain: legal in Fritzing, but worth saying).
    """
    old, new = checks(before), checks(after)
    errors, warnings = [], []
    for name, bucket in (("one_sided", errors), ("missing_targets", errors), ("dangling_wire_ends", warnings)):
        added = [item for item in getattr(new, name) if item not in getattr(old, name)]
        if added:
            bucket.append(f"{name.replace('_', ' ')}: " + "; ".join(added[:10]))
    return errors, warnings


def edit_sketch(sketch: Sketch, operations: list[dict]) -> EditResult:
    if not isinstance(operations, list) or not operations:
        raise FritzingError("operations must be a non-empty list")
    if len(operations) > MAX_OPERATIONS:
        raise FritzingError(f"too many operations (limit {MAX_OPERATIONS})")
    encoding = re.match(rb"<\?xml[^>]*encoding\s*=\s*[\"']([^\"']+)", sketch.data.lstrip(b"\xef\xbb\xbf"))
    if encoding and encoding.group(1).lower().replace(b"-", b"") not in (b"utf8", b"usascii", b"ascii"):
        raise FritzingError(f"only UTF-8 sketches can be edited (this one is {encoding.group(1).decode()})")
    current = sketch
    result = EditResult(sketch.data, sketch)
    for number, op in enumerate(operations, 1):
        if not isinstance(op, dict):
            raise FritzingError(f"operation {number} is not an object")
        name = str(op.get("op") or op.get("type") or "")
        handler = OPERATIONS.get(name)
        if handler is None:
            raise FritzingError(f"operation {number}: unknown op {name!r} (use {', '.join(OPERATIONS)})")
        try:
            data, line = handler(current, op)
        except FritzingError as exc:
            raise FritzingError(f"operation {number} ({name}): {exc}") from exc
        current = _reparse(current, data)
        result.log.append(line)
    result.data, result.sketch = current.data, current
    problems, warnings = validate(sketch, current)
    if problems:
        raise FritzingError("the edited sketch did not pass the checks, nothing written: " + " | ".join(problems))
    result.warnings += [f"warning: {w}" for w in warnings]
    result.diff = netlist_diff(sketch, current)
    return result


def write_container(container: Container, fz_member: str, data: bytes, target: Path) -> Path:
    """The .fzz (or bare .fz) with the new .fz bytes; every other member copied unchanged."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if container.kind == "fz":
        target.write_bytes(data)
        return target
    with zipfile.ZipFile(target, "w") as out:
        for name, info in container.infos.items():
            copy = zipfile.ZipInfo(name, date_time=info.date_time)
            copy.compress_type = info.compress_type if info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                                                                              zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA) \
                else zipfile.ZIP_DEFLATED
            copy.external_attr = info.external_attr
            out.writestr(copy, data if name == fz_member else container.members[name])
    return target


def edit_file(path: Path, operations: list[dict], target: Path, library: Library | None = None) -> EditResult:
    sketch, container = load_sketch(path, library)
    result = edit_sketch(sketch, operations)
    write_container(container, sketch.fz_member or path.name, result.data, target)
    reread, _ = load_sketch(target, library)                 # the written file, read back
    if net_sets(reread) != net_sets(result.sketch):
        raise FritzingError("the written file reads back differently: internal error")
    if container.skipped:
        result.warnings.append("not copied (links or special members): " + "; ".join(container.skipped))
    return result
