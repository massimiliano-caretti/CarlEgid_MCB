"""Nets of a Fritzing sketch per view, the differences between views, checks and the bill of materials."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from engine.formats.fritzing.parts import VIEWS, PartDef
from engine.formats.fritzing.xmlsafe import Node

from engine.formats.fritzing.sketch.model import Instance, STRIP_PIN, Sketch


# --------------------------------------------------------------------------- #
# Netlist
# --------------------------------------------------------------------------- #

class UnionFind:
    def __init__(self):
        self.parent: dict = {}

    def find(self, item):
        parent = self.parent.setdefault(item, item)
        while parent != item:
            grand = self.parent.setdefault(parent, parent)
            self.parent[item] = grand
            item, parent = parent, grand
        return item

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


@dataclass
class ViewNets:
    view: str
    nets: list[list[tuple[str, str]]]                 # each net: the part connectors (modelIndex, connectorId)
    roots: dict[tuple[str, str], tuple]               # part connector -> net root
    present: set[str]                                 # modelIndex of the parts drawn in this view
    connections: int                                  # <connect> entries seen in this view
    wires: int
    assumed_strips: list[str] = field(default_factory=list)


def connects_of(element: Node):
    """(connectorId, target modelIndex, target connectorId, connect node) of a view element."""
    connectors = element.child("connectors")
    for connector in connectors.all("connector") if connectors is not None else []:
        cid = connector.attrs.get("connectorId", "")
        connects = connector.child("connects")
        for connect in connects.all("connect") if connects is not None else []:
            yield cid, connect.attrs.get("modelIndex", ""), connect.attrs.get("connectorId", ""), connect


def _symbol_key(instance: Instance) -> str:
    module = instance.module.lower()
    if module.startswith("ground"):
        return "GND"
    for key in ("voltage", "label", "net label"):
        if instance.properties.get(key):
            return f"{key}:{instance.properties[key]}"
    return f"label:{instance.title}"


def view_nets(sketch: Sketch, view: str) -> ViewNets:
    uf = UnionFind()
    seen: dict[str, set[str]] = defaultdict(set)
    connections = wires = 0
    for instance in sketch.instances:
        element = instance.views.get(view)
        if element is None or (instance.kind == "wire" and instance.home_view != view):
            continue
        for cid, target, target_cid, _ in connects_of(element):
            other = sketch.by_index.get(target)
            if other is None or (other.kind == "wire" and other.home_view != view):
                continue
            connections += 1
            seen[instance.index].add(cid)
            seen[target].add(target_cid)
            uf.union((instance.index, cid), (target, target_cid))
        if instance.kind == "wire":
            wires += 1
            uf.union((instance.index, "connector0"), (instance.index, "connector1"))
    assumed = []
    groups: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for instance in sketch.instances:
        definition = sketch.definition(instance)
        if definition is not None:
            for bus in definition.buses:
                for member in bus[1:]:
                    uf.union((instance.index, bus[0]), (instance.index, member))
        elif instance.kind == "breadboard" and view == "breadboard":
            # No definition here: the strips of a standard breadboard, from the pin names (rails not assumed)
            strips = defaultdict(list)
            for cid in seen.get(instance.index, ()):
                match = STRIP_PIN.match(cid)
                if match:
                    strips[(match.group(1), match.group(2).upper() <= "E")].append(cid)
            for members in strips.values():
                for member in members[1:]:
                    uf.union((instance.index, members[0]), (instance.index, member))
            if strips:
                assumed.append(instance.title or instance.module)
        if instance.kind == "symbol" and view == "schematic" and instance.views.get(view) is not None:
            for cid in seen.get(instance.index, ()) or {"connector0"}:
                groups[_symbol_key(instance)].append((instance.index, cid))
    for members in groups.values():
        for member in members[1:]:
            uf.union(members[0], member)
    present = {i.index for i in sketch.instances if i.kind == "part" and view in i.views}
    endpoints: set[tuple[str, str]] = set()
    for index in present:
        endpoints |= {(index, cid) for cid in seen.get(index, ())}
        definition = sketch.definition(sketch.by_index[index])
        if definition is not None:
            endpoints |= {(index, cid) for cid in definition.connectors}
    roots = {endpoint: uf.find(endpoint) for endpoint in endpoints}
    by_root: dict[tuple, list] = defaultdict(list)
    for endpoint, root in roots.items():
        by_root[root].append(endpoint)
    nets = sorted((sorted(members, key=_endpoint_order(sketch)) for members in by_root.values() if len(members) > 1),
                  key=lambda net: _endpoint_order(sketch)(net[0]))
    return ViewNets(view, nets, roots, present, connections, wires, assumed)


def _endpoint_order(sketch: Sketch):
    def key(endpoint):
        instance = sketch.by_index.get(endpoint[0])
        title = instance.title if instance else endpoint[0]
        return (_natural(title), _natural(endpoint[1]))
    return key


def _natural(text: str):
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", text or "")]


def netlist(sketch: Sketch) -> dict[str, ViewNets]:
    return {view: view_nets(sketch, view) for view in VIEWS}


def view_differences(sketch: Sketch, nets: dict[str, ViewNets]) -> list[dict]:
    """
    For each ordered pair of views: the nets of the first that the second splits (only parts drawn in both count).
    {"connected_in", "missing_in", "net": [labels], "split": [[labels], ...]}.
    """
    found = []
    for a in VIEWS:
        for b in VIEWS:
            if a == b:
                continue
            common = nets[a].present & nets[b].present
            for net in nets[a].nets:
                members = [e for e in net if e[0] in common]
                if len(members) < 2:
                    continue
                pieces: dict = defaultdict(list)
                for endpoint in members:
                    pieces[nets[b].roots.get(endpoint, ("alone",) + endpoint)].append(endpoint)
                if len(pieces) > 1:
                    found.append({"connected_in": a, "missing_in": b,
                                  "net": [sketch.connector_label(*e) for e in members],
                                  "split": [[sketch.connector_label(*e) for e in piece] for piece in pieces.values()]})
    return found


@dataclass
class Checks:
    dangling_wire_ends: list[str] = field(default_factory=list)
    one_sided: list[str] = field(default_factory=list)
    missing_targets: list[str] = field(default_factory=list)
    unconnected: dict[str, list[str]] = field(default_factory=dict)     # part title -> connector labels
    unknown_definitions: list[str] = field(default_factory=list)


def checks(sketch: Sketch) -> Checks:
    result = Checks()
    used: set[tuple[str, str]] = set()
    for instance in sketch.instances:
        for view, element in instance.views.items():
            if instance.kind == "wire" and instance.home_view != view:
                continue
            for cid, target, target_cid, _ in connects_of(element):
                used.add((instance.index, cid))
                other = sketch.by_index.get(target)
                if other is None:
                    result.missing_targets.append(f"{instance.title or instance.index}.{cid} -> modelIndex {target} "
                                                  f"(not in the sketch) [{view}]")
                    continue
                back = other.views.get(view)
                if back is None or not any(c == target_cid and t == instance.index and tc == cid
                                           for c, t, tc, _ in connects_of(back)):
                    result.one_sided.append(f"{sketch.connector_label(instance.index, cid)} -> "
                                            f"{sketch.connector_label(target, target_cid)} [{view}]")
        if instance.kind == "wire" and instance.home_view:
            element = instance.views[instance.home_view]
            ends = {cid for cid, *_ in connects_of(element)}
            for end in ("connector0", "connector1"):
                if end not in ends:
                    result.dangling_wire_ends.append(f"{instance.title or instance.index} end {end} "
                                                     f"[{instance.home_view}]")
    for instance in sketch.parts():
        definition = sketch.definition(instance)
        if definition is None:
            if instance.module not in result.unknown_definitions:
                result.unknown_definitions.append(instance.module)
            continue
        free = [sketch.connector_label(instance.index, cid) for cid in definition.connectors
                if (instance.index, cid) not in used and not _on_used_bus(definition, instance.index, cid, used)]
        if free:
            result.unconnected[instance.title or instance.index] = free
    return result


def _on_used_bus(definition: PartDef, index: str, cid: str, used: set) -> bool:
    return any(cid in bus and any((index, m) in used for m in bus) for bus in definition.buses)


# --------------------------------------------------------------------------- #
# Bill of materials
# --------------------------------------------------------------------------- #

BOM_SKIPPED_PROPERTIES = {"family", "layer", "editable pin labels", "variant"}


def part_properties(sketch: Sketch, instance: Instance) -> dict[str, str]:
    """The definition's properties overridden by the instance's own (the values the user set)."""
    definition = sketch.definition(instance)
    merged = dict(definition.properties) if definition else {}
    merged.update(instance.properties)
    return {k: v for k, v in merged.items() if v and k.lower() not in BOM_SKIPPED_PROPERTIES}


def bom(sketch: Sketch) -> list[dict]:
    """[{count, refs, title, module, properties}] grouped by module + properties, in title order."""
    groups: dict[tuple, dict] = {}
    for instance in sketch.parts():
        properties = part_properties(sketch, instance)
        key = (instance.module, tuple(sorted(properties.items())))
        definition = sketch.definition(instance)
        row = groups.setdefault(key, {"count": 0, "refs": [], "title": (definition.title if definition else "") or instance.module,
                                      "module": instance.module, "properties": properties,
                                      "definition": "known" if definition else "not in the file"})
        row["count"] += 1
        row["refs"].append(instance.title or instance.index)
    rows = list(groups.values())
    for row in rows:
        row["refs"].sort(key=_natural)
    return sorted(rows, key=lambda r: _natural(r["refs"][0]))
