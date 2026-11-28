"""
Vegetable garden planning: bed layouts drawn to scale, crop rotation by botanical family, companion planting,
seeds and germination tests, and iCalendar files of the garden's dates.

  layout()       beds (width x length, m) with rows of a crop at the given row and plant spacing: the plant
                 positions are computed (staggered rows when asked), the plant count, the bed area; drawn as SVG
                 (1 m = scale px, a 1 m grid, labels) and as DXF R12 (metres, one layer per crop: CAD-readable)
  rotation()     a plan [{bed, year, crop}] checked against the botanical families: the same family on the same bed
                 again within gap_years is flagged (the usual guidance is a 3-4 year gap; the user's choice)
  companions()   the traditional companion / antagonist pairs, explicitly labelled as tradition with limited
                 scientific evidence, never as fact
  germination()  germination % of a test with its 95 % Wilson interval, and the seeds to sow for a target number
                 of plants
  ics()          an .ics calendar (RFC 5545) of all-day events (sowing, transplanting, pruning, harvest...)
"""

from __future__ import annotations

import math
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

from engine.domains.everyday.agriculture import AgricultureError

FAMILIES: dict[str, list[str]] = {
    "Solanaceae": ["tomato", "pomodoro", "potato", "patata", "eggplant", "aubergine", "melanzana", "pepper",
                   "peperone", "chili", "peperoncino"],
    "Brassicaceae": ["cabbage", "cavolo", "broccoli", "cauliflower", "cavolfiore", "kale", "cavolo nero", "radish",
                     "ravanello", "rocket", "rucola", "turnip", "rapa", "cime di rapa", "brussels sprouts",
                     "cavolini di bruxelles", "kohlrabi", "cavolo rapa"],
    "Cucurbitaceae": ["zucchini", "courgette", "zucchina", "cucumber", "cetriolo", "melon", "melone",
                      "watermelon", "anguria", "cocomero", "pumpkin", "zucca", "squash"],
    "Fabaceae": ["bean", "beans", "fagiolo", "fagioli", "fagiolino", "fagiolini", "pea", "peas", "pisello", "piselli",
                 "broad bean", "fava", "fave", "chickpea", "cece", "ceci", "lentil", "lenticchia", "clover",
                 "trifoglio"],
    "Apiaceae": ["carrot", "carota", "celery", "sedano", "parsley", "prezzemolo", "fennel", "finocchio", "parsnip",
                 "pastinaca", "celeriac", "sedano rapa"],
    "Amaryllidaceae": ["onion", "cipolla", "garlic", "aglio", "leek", "porro", "shallot", "scalogno", "chives",
                       "erba cipollina"],
    "Asteraceae": ["lettuce", "lattuga", "chicory", "cicoria", "radicchio", "endive", "indivia", "scarola",
                   "artichoke", "carciofo", "sunflower", "girasole"],
    "Amaranthaceae": ["beet", "beetroot", "barbabietola", "chard", "bietola", "spinach", "spinacio", "spinaci"],
    "Poaceae": ["maize", "corn", "mais", "wheat", "grano", "barley", "orzo"],
    "Lamiaceae": ["basil", "basilico", "sage", "salvia", "rosemary", "rosmarino", "mint", "menta", "thyme", "timo"],
    "Rosaceae": ["strawberry", "fragola"],
    "Asparagaceae": ["asparagus", "asparago"],
    "Caprifoliaceae": ["lamb's lettuce", "valerianella", "songino"],
}
COMPANIONS = [  # (a, b, "good" | "avoid", traditional reason)
    ("tomato", "basil", "good", "traditional pairing; basil said to deter some pests"),
    ("carrot", "onion", "good", "traditional: the smells are said to confuse carrot fly and onion fly"),
    ("maize", "bean", "good", "'three sisters' (maize, bean, squash): beans fix nitrogen, maize supports them"),
    ("maize", "squash", "good", "'three sisters': squash leaves shade the soil"),
    ("tomato", "marigold", "good", "Tagetes: some evidence against root-knot nematodes (as a cover crop)"),
    ("cabbage", "nasturtium", "good", "nasturtium as a trap crop for aphids and cabbage white caterpillars"),
    ("bean", "onion", "avoid", "traditional: alliums said to slow legumes"),
    ("pea", "garlic", "avoid", "traditional: alliums said to slow legumes"),
    ("tomato", "fennel", "avoid", "traditional: fennel said to inhibit most crops"),
    ("potato", "tomato", "avoid", "same family (Solanaceae): shared diseases such as late blight"),
]


def family_of(crop: str) -> str | None:
    text = str(crop or "").strip().lower()
    for family, members in FAMILIES.items():
        if text in members or any(text.startswith(m + " ") or text == m + "s" for m in members):
            return family
    return None


def rotation(plan: list[dict], gap_years: int = 3) -> dict:
    """Flags the same family on the same bed within gap_years; unknown crops are listed (never guessed)."""
    by_bed: dict[str, list[tuple[int, str, str | None]]] = {}
    unknown = []
    for item in plan:
        crop = str(item.get("crop") or "")
        family = family_of(crop)
        if family is None:
            unknown.append(crop)
        by_bed.setdefault(str(item.get("bed")), []).append((int(item.get("year")), crop, family))
    conflicts = []
    for bed, items in by_bed.items():
        items.sort()
        for i, (year, crop, family) in enumerate(items):
            for year2, crop2, family2 in items[i + 1:]:
                if family and family == family2 and year2 - year < gap_years:
                    conflicts.append({"bed": bed, "family": family, "first": f"{year} {crop}",
                                      "again": f"{year2} {crop2}", "gap_years": year2 - year})
    return {"conflicts": conflicts, "ok": not conflicts, "gap_years_required": gap_years,
            "unknown_crops": sorted(set(unknown)),
            "families": {bed: [(y, c, f) for y, c, f in items] for bed, items in by_bed.items()},
            "note": "botanical families; the gap is the user's rule (3-4 years is the usual guidance for soil-borne "
                    "diseases of Solanaceae, Brassicaceae, Cucurbitaceae, Amaryllidaceae)"}


CANONICAL = {"pomodoro": "tomato", "pomodori": "tomato", "tomatoes": "tomato", "basilico": "basil",
             "carota": "carrot", "carote": "carrot", "carrots": "carrot", "cipolla": "onion", "cipolle": "onion",
             "onions": "onion", "mais": "maize", "corn": "maize", "fagiolo": "bean", "fagioli": "bean",
             "fagiolini": "bean", "beans": "bean", "zucca": "squash", "zucchina": "squash", "zucchine": "squash",
             "zucchini": "squash", "pumpkin": "squash", "tagete": "marigold", "tagetes": "marigold",
             "cavolo": "cabbage", "cavoli": "cabbage", "nasturzio": "nasturtium", "cappuccina": "nasturtium",
             "pisello": "pea", "piselli": "pea", "peas": "pea", "aglio": "garlic", "finocchio": "fennel",
             "patata": "potato", "patate": "potato", "potatoes": "potato"}


def companions(crops: list[str]) -> dict:
    names = {CANONICAL.get(str(c).strip().lower(), str(c).strip().lower()) for c in crops}
    rows = [{"pair": [a, b], "kind": kind, "reason": reason} for a, b, kind, reason in COMPANIONS
            if a in names and b in names]
    return {"pairs": rows, "crops_read_as": sorted(names),
            "evidence": "tradition and gardening lore, limited scientific evidence (except where the reason says "
                        "otherwise): present it as such"}


def layout(beds: list[dict], scale_px: float = 100.0) -> dict:
    """
    beds: [{name, width_m, length_m, x_m?, y_m?, rows: [{crop, row_spacing_m, plant_spacing_m, staggered?}]}]
    (rows run along the bed's length; several crops share the width in order).
    """
    if not beds:
        raise AgricultureError("give at least one bed: {name, width_m, length_m, rows: [{crop, row_spacing_m, "
                               "plant_spacing_m}]}")
    placed, summary, cursor_y = [], [], 0.0
    for bed in beds:
        width, length = float(bed.get("width_m") or 0), float(bed.get("length_m") or 0)
        if width <= 0 or length <= 0:
            raise AgricultureError(f"bed {bed.get('name')}: width_m and length_m must be positive")
        x0 = float(bed.get("x_m", 0.0))
        y0 = float(bed.get("y_m", cursor_y))
        cursor_y = y0 + width + 0.5
        plants, offset = [], 0.0
        counts = {}
        for group in bed.get("rows") or []:
            row_sp, plant_sp = float(group.get("row_spacing_m") or 0), float(group.get("plant_spacing_m") or 0)
            if row_sp <= 0 or plant_sp <= 0:
                raise AgricultureError("row_spacing_m and plant_spacing_m must be positive")
            band = float(group.get("band_m") or (width - offset))
            nrows = max(int(math.floor((band + 1e-9) / row_sp)), 1)
            per_row = max(int(math.floor((length + 1e-9) / plant_sp)), 1)
            margin_row = (band - (nrows - 1) * row_sp) / 2
            for r in range(nrows):
                shift = plant_sp / 2 if group.get("staggered") and r % 2 else 0.0
                count = per_row if not shift else max(int(math.floor((length - shift + 1e-9) / plant_sp)), 1)
                margin = (length - shift - (count - 1) * plant_sp) / 2
                for p in range(count):
                    plants.append((x0 + margin + shift + p * plant_sp, y0 + offset + margin_row + r * row_sp,
                                   str(group.get("crop") or "?")))
            crop_name = str(group.get("crop") or "?")
            counts[crop_name] = sum(1 for _x, _y, c in plants if c == crop_name)
            offset += band
            if offset > width + 1e-6:
                raise AgricultureError(f"bed {bed.get('name')}: the crop bands are wider than the bed")
        placed.append({"name": str(bed.get("name") or "bed"), "x": x0, "y": y0, "width": width, "length": length,
                       "plants": plants})
        summary.append({"bed": str(bed.get("name") or "bed"), "area_m2": round(width * length, 2),
                        "plants": counts})
    return {"beds": placed, "summary": summary, "scale_px_per_m": scale_px}


PALETTE = ("#2e7d32", "#c62828", "#f9a825", "#6a1b9a", "#1565c0", "#ef6c00", "#00838f", "#5d4037")


def write_svg(plan: dict, target: Path, title: str = "Garden layout") -> Path:
    s = float(plan["scale_px_per_m"])
    beds = plan["beds"]
    width = max(b["x"] + b["length"] for b in beds) * s + 80
    height = max(b["y"] + b["width"] for b in beds) * s + 100
    colours, parts = {}, []
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" height="{height:.0f}" '
                 f'viewBox="0 0 {width:.0f} {height:.0f}" font-family="sans-serif" font-size="12">')
    parts.append(f'<rect width="100%" height="100%" fill="white"/><text x="20" y="22" font-size="16">'
                 f'{escape(title)} (1 m = {s:g} px, grid 1 m)</text>')
    ox, oy = 40, 50
    for gx in range(int(width // s) + 1):
        parts.append(f'<line x1="{ox + gx * s:.1f}" y1="{oy}" x2="{ox + gx * s:.1f}" y2="{height - 30:.1f}" '
                     'stroke="#eee"/>')
    for gy in range(int(height // s) + 1):
        parts.append(f'<line x1="{ox}" y1="{oy + gy * s:.1f}" x2="{width - 20:.1f}" y2="{oy + gy * s:.1f}" '
                     'stroke="#eee"/>')
    for bed in beds:
        parts.append(f'<rect x="{ox + bed["x"] * s:.1f}" y="{oy + bed["y"] * s:.1f}" width="{bed["length"] * s:.1f}" '
                     f'height="{bed["width"] * s:.1f}" fill="#efe6d8" stroke="#795548" stroke-width="2"/>')
        parts.append(f'<text x="{ox + bed["x"] * s + 4:.1f}" y="{oy + bed["y"] * s - 4:.1f}">{escape(bed["name"])} '
                     f'({bed["length"]:g} x {bed["width"]:g} m)</text>')
        for x, y, crop in bed["plants"]:
            colour = colours.setdefault(crop, PALETTE[len(colours) % len(PALETTE)])
            parts.append(f'<circle cx="{ox + x * s:.1f}" cy="{oy + y * s:.1f}" r="{max(s * 0.06, 2):.1f}" '
                         f'fill="{colour}"/>')
    legend_y = height - 12
    for i, (crop, colour) in enumerate(colours.items()):
        parts.append(f'<circle cx="{ox + i * 130}" cy="{legend_y - 4}" r="5" fill="{colour}"/>'
                     f'<text x="{ox + i * 130 + 10}" y="{legend_y}">{escape(crop)}</text>')
    parts.append("</svg>")
    target.write_text("\n".join(parts), encoding="utf-8")
    return target


def write_dxf(plan: dict, target: Path) -> Path:
    """DXF R12 (ASCII), units metres: beds as closed polylines (layer BEDS), plants as circles (one layer per crop)."""
    out = ["0", "SECTION", "2", "HEADER", "9", "$INSUNITS", "70", "6", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]

    def layer(name):
        return "".join(ch if ch.isalnum() else "_" for ch in name.upper())[:31] or "PLANTS"

    for bed in plan["beds"]:
        x, y, w, l = bed["x"], -bed["y"], bed["width"], bed["length"]
        out += ["0", "POLYLINE", "8", "BEDS", "66", "1", "70", "1"]
        for px, py in ((x, y), (x + l, y), (x + l, y - w), (x, y - w)):
            out += ["0", "VERTEX", "8", "BEDS", "10", f"{px:.4f}", "20", f"{py:.4f}", "30", "0.0"]
        out += ["0", "SEQEND", "8", "BEDS"]
        out += ["0", "TEXT", "8", "LABELS", "10", f"{x:.4f}", "20", f"{y + 0.1:.4f}", "30", "0.0", "40", "0.15",
                "1", bed["name"]]
        for px, py, crop in bed["plants"]:
            out += ["0", "CIRCLE", "8", layer(crop), "10", f"{px:.4f}", "20", f"{-py:.4f}", "30", "0.0", "40", "0.05"]
    out += ["0", "ENDSEC", "0", "EOF"]
    target.write_text("\n".join(out) + "\n", encoding="ascii", errors="replace")
    return target


def germination(sown: int, germinated: int, target_plants: int | None = None, field_factor: float = 1.0) -> dict:
    """Germination % with the 95 % Wilson interval; seeds needed for a target number of plants."""
    n, k = int(sown), int(germinated)
    if n <= 0 or not 0 <= k <= n:
        raise AgricultureError("sown > 0 and 0 <= germinated <= sown")
    p = k / n
    z = 1.959964
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    result = {"germination_percent": round(p * 100, 1), "ci95_percent": [round((centre - half) * 100, 1),
                                                                         round((centre + half) * 100, 1)],
              "method": "Wilson score interval (95 %)"}
    if target_plants:
        if p == 0:
            raise AgricultureError("no seed germinated: the lot is not usable")
        seeds = math.ceil(int(target_plants) / (p * float(field_factor)))
        result.update({"seeds_to_sow": seeds, "target_plants": int(target_plants), "field_factor": field_factor})
    return result


def ics(events: list[dict], target: Path, calendar_name: str = "CarlEgid garden") -> Path:
    """All-day events {date, title, description?, end_date?} as an RFC 5545 calendar."""
    def text(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//CarlEgid//Agriculture//EN", f"X-WR-CALNAME:{text(calendar_name)}"]
    for event in events:
        start = date.fromisoformat(str(event["date"])[:10])
        end = date.fromisoformat(str(event.get("end_date") or event["date"])[:10])
        lines += ["BEGIN:VEVENT", f"UID:{uuid.uuid4()}@carlegid", f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end + timedelta(days=1):%Y%m%d}",
                  f"SUMMARY:{text(event.get('title') or 'garden')}"]
        if event.get("description"):
            lines.append(f"DESCRIPTION:{text(event['description'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    target.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return target
