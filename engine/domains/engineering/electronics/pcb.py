"""
PCBs: kicad-cli command lines and reports, a fab rule check of a board, an enclosure for a board.

  kicad_command     erc / drc (JSON reports), gerbers, drill (Excellon), pos (pick-and-place CSV), step (3D model),
                    render (PNG, KiCad 9+), bom (CSV), spice netlist, schematic PDF — outputs only in a new folder
  parse_report      ERC / DRC JSON: violations by severity and type, unconnected items, schematic parity
  fab_check         the board's smallest track, via / pad drill, annular ring, size and layer count against a fab
                    profile (the user's fab's numbers, or a typical low-cost 2-layer profile clearly labelled)
  enclosure         an open box + lid with standoffs at the board's mounting holes, for 3D printing (STL written
                    through engine/formats/mesh3d; the Digital Fabrication agent prints it)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.domains.engineering.electronics import ElectronicsError

# A typical low-cost 2-layer service; ALWAYS shown as "typical": the user's fab publishes its own numbers
TYPICAL_FAB = {"name": "typical low-cost 2-layer service (check your fab's capabilities page)",
               "min_track_mm": 0.127, "min_clearance_mm": 0.127, "min_drill_mm": 0.3, "min_via_diameter_mm": 0.45,
               "min_annular_ring_mm": 0.13, "min_board_mm": 6.0, "max_board_mm": 500.0, "max_layers": 32}
KICAD_ACTIONS = ("erc", "drc", "gerbers", "drill", "pos", "step", "render", "bom", "spice_netlist", "schematic_pdf")


def kicad_command(cli: str, action: str, source: Path, out: Path, **options) -> list[str]:
    """The kicad-cli command of an action; `out` is a new file (reports, pos, step, png, csv) or folder."""
    if action == "erc":
        return [cli, "sch", "erc", "--format", "json", "--severity-all", "-o", str(out), str(source)]
    if action == "drc":
        command = [cli, "pcb", "drc", "--format", "json", "--severity-all", "-o", str(out)]
        if options.get("schematic_parity"):
            command.append("--schematic-parity")
        return command + [str(source)]
    if action == "gerbers":
        return [cli, "pcb", "export", "gerbers", "-o", str(out) + "/", str(source)]
    if action == "drill":
        return [cli, "pcb", "export", "drill", "--format", "excellon", "--excellon-separate-th", "-o", str(out) + "/",
                str(source)]
    if action == "pos":
        return [cli, "pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "-o", str(out),
                str(source)]
    if action == "step":
        return [cli, "pcb", "export", "step", "-o", str(out), str(source)]
    if action == "render":
        side = str(options.get("side") or "top")
        if side not in ("top", "bottom", "front", "back", "left", "right"):
            raise ElectronicsError("side: top, bottom, front, back, left, right")
        return [cli, "pcb", "render", "--side", side, "--quality", "basic", "-o", str(out), str(source)]
    if action == "bom":
        return [cli, "sch", "export", "bom", "-o", str(out), str(source)]
    if action == "spice_netlist":
        return [cli, "sch", "export", "netlist", "--format", "spice", "-o", str(out), str(source)]
    if action == "schematic_pdf":
        return [cli, "sch", "export", "pdf", "-o", str(out), str(source)]
    raise ElectronicsError("kicad action: " + ", ".join(KICAD_ACTIONS))


def parse_report(text: str) -> dict:
    """ERC / DRC JSON (KiCad 8+): counts by severity and type, the first violations with their items."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ElectronicsError(f"the KiCad report is not JSON ({exc})") from exc
    violations = list(data.get("violations", []))
    for sheet in data.get("sheets", []):
        for violation in sheet.get("violations", []):
            violations.append({**violation, "sheet": sheet.get("path", "")})
    by_severity: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for violation in violations:
        by_severity[violation.get("severity", "?")] = by_severity.get(violation.get("severity", "?"), 0) + 1
        by_type[violation.get("type", "?")] = by_type.get(violation.get("type", "?"), 0) + 1

    def short(item: dict) -> dict:
        return {"severity": item.get("severity", ""), "type": item.get("type", ""),
                "description": item.get("description", ""),
                "items": [i.get("description", "") for i in item.get("items", [])][:4],
                **({"sheet": item["sheet"]} if item.get("sheet") else {})}

    ordered = sorted(violations, key=lambda v: {"error": 0, "warning": 1}.get(v.get("severity"), 2))
    return {"source": data.get("source", ""), "kicad_version": data.get("kicad_version", ""),
            "violations": len(violations), "by_severity": by_severity, "by_type": by_type,
            "first": [short(v) for v in ordered[:40]],
            "unconnected_items": len(data.get("unconnected_items", [])),
            "schematic_parity": len(data.get("schematic_parity", [])),
            "clean": not violations and not data.get("unconnected_items")}


# --------------------------------------------------------------------------- #
# Fab rule check
# --------------------------------------------------------------------------- #

def fab_check(board, profile: dict | None = None) -> dict:
    """board: engine.formats.cad.kicad.Board. The smallest features of the board against the fab profile."""
    rules = {**TYPICAL_FAB, **(profile or {})}
    tracks = [segment[4] for segment in board.segments if segment[4] > 0]
    tracks += [arc[1] for arc in board.arcs if arc[1] > 0]
    via_drills = [via[3] for via in board.vias if via[3] > 0]
    via_sizes = [via[2] for via in board.vias if via[2] > 0]
    pad_drills, rings = [], []
    for footprint in board.footprints:
        for pad in footprint.pads:
            if pad.drill > 0:
                pad_drills.append(pad.drill)
                if pad.kind == "thru_hole":
                    rings.append((min(pad.w, pad.h) - pad.drill) / 2)
    rings += [(size - drill) / 2 for size, drill in zip(via_sizes, via_drills)]
    width, height = board.outline_box().size
    measured = {"min_track_mm": min(tracks) if tracks else None,
                "min_via_drill_mm": min(via_drills) if via_drills else None,
                "min_via_diameter_mm": min(via_sizes) if via_sizes else None,
                "min_pad_drill_mm": min(pad_drills) if pad_drills else None,
                "min_annular_ring_mm": round(min(rings), 4) if rings else None,
                "board_mm": [round(width, 3), round(height, 3)] if width else None,
                "copper_layers": len(board.copper_layers())}
    problems = []

    def below(value, limit, text):
        if value is not None and value < limit - 1e-9:
            problems.append(f"{text}: {value:g} mm < {limit:g} mm")

    below(measured["min_track_mm"], rules["min_track_mm"], "track narrower than the fab's minimum")
    below(measured["min_via_drill_mm"], rules["min_drill_mm"], "via drill smaller than the fab's minimum")
    below(measured["min_pad_drill_mm"], rules["min_drill_mm"], "pad drill smaller than the fab's minimum")
    below(measured["min_via_diameter_mm"], rules["min_via_diameter_mm"], "via smaller than the fab's minimum")
    below(measured["min_annular_ring_mm"], rules["min_annular_ring_mm"], "annular ring thinner than the fab's minimum")
    if measured["board_mm"]:
        if min(measured["board_mm"]) < rules["min_board_mm"]:
            problems.append(f"board smaller than {rules['min_board_mm']} mm on one side")
        if max(measured["board_mm"]) > rules["max_board_mm"]:
            problems.append(f"board larger than {rules['max_board_mm']} mm")
    else:
        problems.append("no board outline on Edge.Cuts: the fab cannot cut the board")
    if measured["copper_layers"] > rules["max_layers"]:
        problems.append(f"{measured['copper_layers']} copper layers: more than the fab's {rules['max_layers']}")
    return {"profile": rules, "measured": measured, "problems": problems, "ok": not problems,
            "note": "clearances between copper are checked by KiCad's DRC (elx_pcb drc) with the fab's rules set "
                    "in the board setup"}


# --------------------------------------------------------------------------- #
# Enclosure
# --------------------------------------------------------------------------- #

MOUNTING = re.compile(r"mountinghole|mounting_hole|mount", re.I)


def mounting_holes(board) -> list[tuple[float, float, float]]:
    """(x, y, drill) of the mounting holes, relative to the board outline's lower-left corner."""
    box = board.outline_box()
    if box.empty:
        raise ElectronicsError("the board has no outline (Edge.Cuts): give the board size instead")
    holes = []
    for footprint in board.footprints:
        if MOUNTING.search(footprint.lib) or footprint.ref.upper().startswith("H"):
            drills = [pad.drill for pad in footprint.pads if pad.drill > 0]
            if drills:
                x, y = footprint.at[0], footprint.at[1]
                holes.append((round(x - box.xmin, 3), round(box.ymax - y, 3), max(drills)))
    return holes


METRIC_SCREWS = (1.6, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0)


def _screw_size(hole: float) -> float:
    """The metric screw of a clearance hole (about 0.2 mm larger): the nearest standard size, so a 2.7 mm hole is
    M2.5, never round()'s banker's M2 (review 2026-10-29)."""
    return min(METRIC_SCREWS, key=lambda size: abs(size - (hole - 0.2)))


def enclosure_plan(width: float, depth: float, height_above: float, wall: float = 2.0, floor: float = 2.0,
                   clearance: float = 1.0, standoff: float = 5.0, holes: list | None = None) -> dict:
    """Sizes of a box for a board of width x depth (mm) with `height_above` mm of components on it."""
    if min(width, depth) <= 0 or height_above < 0:
        raise ElectronicsError("board size must be positive")
    inner = (width + 2 * clearance, depth + 2 * clearance)
    inner_height = standoff + 1.6 + height_above + 2.0
    outer = (inner[0] + 2 * wall, inner[1] + 2 * wall, inner_height + floor)
    posts = []
    for x, y, drill in holes or []:
        screw = drill if drill > 0 else 3.2
        posts.append({"x": round(wall + clearance + x, 3), "y": round(wall + clearance + y, 3),
                      "outer_diameter": round(max(screw * 2.2, 5.0), 2),
                      "pilot_hole": round(max(screw - 0.6, 1.5), 2), "for_screw": f"M{_screw_size(screw):g}"})
    return {"board_mm": [width, depth], "inner_mm": [round(inner[0], 2), round(inner[1], 2), round(inner_height, 2)],
            "outer_mm": [round(v, 2) for v in outer], "wall_mm": wall, "floor_mm": floor, "clearance_mm": clearance,
            "standoff_mm": standoff, "posts": posts, "lid_mm": [round(outer[0], 2), round(outer[1], 2), floor],
            "notes": ["pilot holes for self-tapping screws into the plastic; heat-set inserts need the insert's "
                      "own hole size", "openings for connectors (USB, power, sensors) are cut by the user's "
                      "design tools: list them with their positions"]}


def enclosure_model(plan: dict, segments: int = 32):
    """engine.formats.mesh3d Model: floor, four walls, posts, and the lid placed next to the box (separate parts)."""
    from engine.formats.mesh3d.mesh import Model, as_part
    from engine.formats.mesh3d.primitives import box, cylinder

    ox, oy, oz = plan["outer_mm"]
    wall, floor = plan["wall_mm"], plan["floor_mm"]
    parts = []

    def placed(name, shape, x, y, z):
        vertices, faces = shape
        vertices = vertices.copy()
        mins = vertices.min(axis=0)
        vertices -= mins
        vertices[:, 0] += x
        vertices[:, 1] += y
        vertices[:, 2] += z
        parts.append(as_part(name, vertices, faces))

    placed("floor", box(ox, oy, floor), 0, 0, 0)
    placed("wall_front", box(ox, wall, oz - floor), 0, 0, floor)
    placed("wall_back", box(ox, wall, oz - floor), 0, oy - wall, floor)
    placed("wall_left", box(wall, oy - 2 * wall, oz - floor), 0, wall, floor)
    placed("wall_right", box(wall, oy - 2 * wall, oz - floor), ox - wall, wall, floor)
    for index, post in enumerate(plan["posts"], 1):
        radius = post["outer_diameter"] / 2
        placed(f"post_{index}", cylinder(radius, plan["standoff_mm"], segments), post["x"] - radius,
               post["y"] - radius, floor)
    placed("lid", box(ox, oy, plan["lid_mm"][2]), ox + 10, 0, 0)
    gap, lip_height = 0.2, 3.0                         # the lip sits inside the walls with this gap on each side
    placed("lid_lip", box(ox - 2 * wall - 2 * gap, oy - 2 * wall - 2 * gap, lip_height), ox + 10 + wall + gap,
           wall + gap, plan["lid_mm"][2])
    return Model(parts=parts, units="mm", notes=[f"lid lip {lip_height:g} mm high with a {gap:g} mm gap to the walls "
                                                 "on each side (a snug fit: scale it for your printer); posts are "
                                                 "solid: drill or print the pilot holes in the slicer (modifier) or "
                                                 "after printing"])


def board_size(board) -> tuple[float, float]:
    box = board.outline_box()
    if box.empty:
        raise ElectronicsError("the board has no outline (Edge.Cuts)")
    width, height = box.size
    return round(width, 3), round(height, 3)


def tallest_component_guess(board) -> float:
    """A conservative height from the footprint libraries (THT electrolytics, headers, USB) when none is given."""
    tall = 0.0
    for footprint in board.footprints:
        lib = footprint.lib.lower()
        if "cp_radial" in lib or "electrolytic" in lib:
            match = re.search(r"_h(\d+(?:\.\d+)?)mm|l(\d+(?:\.\d+)?)mm", lib)
            tall = max(tall, float(next(g for g in match.groups() if g)) if match else 13.0)
        elif "pinheader" in lib or "pinsocket" in lib:
            tall = max(tall, 8.5)
        elif "usb" in lib:
            tall = max(tall, 4.0)
        elif "relay" in lib:
            tall = max(tall, 15.5)
    return tall or 10.0
