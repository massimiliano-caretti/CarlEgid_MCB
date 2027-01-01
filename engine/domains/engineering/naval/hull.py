"""
Hull forms as OFFSETS: half-breadths y[i, j] of station x[i] (metres from the aft end, increasing forward) at
waterline height z[j] (metres above the baseline, increasing upward). Every other computation reads a hull in this
form, which is also the naval architect's offsets table (CSV in and out).

A hull comes from:
  - a parametric generator: "box" (barge), "parametric" (generalised Wigley: y = B/2 (1 - |xi|^p)(1 - zeta^q) below
    the design draft, wall-sided above; p = q = 2 is the Wigley hull, whose exact hydrostatics are known), "chine"
    (hard-chine V hull of motor boats and RIBs: deadrise aft and at the bow, rising forefoot, elliptic entry, flare);
  - an offsets table written in the request ({"x": [...], "z": [...], "y": [[...] per station]} or rows [x, z, y]);
  - an offsets CSV file (wide: a header row of station x, then rows "z, y1, y2..."; or long: columns x, z, y).
Multihulls: "demihulls": 2 with "spacing" (centreline to centreline) places two identical hulls side by side.

A section is the closed polygon starboard keel -> deck, then port deck -> keel (anticlockwise in y right, z up); a
half-breadth of 0 means no hull at that height (keel rising forward, stem). The top waterline is taken as the
watertight deck / sheer: the stability computations assume the hull watertight up to it.
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from engine.domains.engineering.mechanics import units
from engine.domains.engineering.naval import NavalError

MAX_STATIONS, MAX_LEVELS = 400, 400


@dataclass
class Hull:
    x: np.ndarray                       # stations (m), ascending
    z: np.ndarray                       # waterline heights (m), ascending
    y: np.ndarray                       # half-breadths (m), shape (len(x), len(z))
    centres: tuple[float, ...] = (0.0,)  # transverse position of each demihull's centreline (m)
    name: str = "hull"
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.x = np.asarray(self.x, dtype=float)
        self.z = np.asarray(self.z, dtype=float)
        self.y = np.nan_to_num(np.asarray(self.y, dtype=float), nan=0.0)
        if self.x.ndim != 1 or self.z.ndim != 1 or self.y.shape != (self.x.size, self.z.size):
            raise NavalError(f"offsets shape mismatch: {self.x.size} stations x {self.z.size} waterlines, "
                             f"half-breadths {self.y.shape}")
        if self.x.size < 3 or self.z.size < 2:
            raise NavalError("at least 3 stations and 2 waterlines are needed")
        if self.x.size > MAX_STATIONS or self.z.size > MAX_LEVELS:
            raise NavalError(f"too many offsets (at most {MAX_STATIONS} stations x {MAX_LEVELS} waterlines)")
        if np.any(np.diff(self.x) <= 0) or np.any(np.diff(self.z) <= 0):
            raise NavalError("stations and waterlines must be strictly increasing")
        if np.any(self.y < 0):
            raise NavalError("half-breadths must be >= 0 (give the starboard side)")

    @property
    def length(self) -> float:
        return float(self.x[-1] - self.x[0])

    @property
    def midship(self) -> float:
        return float(self.x[0] + self.x[-1]) / 2

    @property
    def depth(self) -> float:
        return float(self.z[-1])

    def halfbreadth(self, i: int, height: float) -> float:
        """Half-breadth of station i at a height (linear between waterlines; 0 below the lowest, the deck value above
        the top waterline)."""
        if height <= self.z[0]:
            return 0.0 if height < self.z[0] else float(self.y[i, 0])
        return float(np.interp(height, self.z, self.y[i]))

    def section(self, i: int) -> list[np.ndarray]:
        """The closed section polygon(s) of station i, one per demihull, as (k, 2) arrays of (y, z)."""
        half = self.y[i]
        starboard = np.column_stack([half, self.z])
        port = np.column_stack([-half[::-1], self.z[::-1]])
        polygon = np.vstack([starboard, port])
        return [polygon + np.array([centre, 0.0]) for centre in self.centres]

    def with_stations(self, extra: list[float]) -> "Hull":
        """The same hull with stations added (half-breadths interpolated linearly along the length)."""
        points = sorted({float(v) for v in extra if self.x[0] < v < self.x[-1]} - {float(v) for v in self.x})
        if not points:
            return self
        x = np.sort(np.concatenate([self.x, points]))
        y = np.column_stack([np.interp(x, self.x, self.y[:, j]) for j in range(self.z.size)])
        return Hull(x, self.z, y, self.centres, self.name, list(self.notes))

    def offsets_rows(self) -> list[list[Any]]:
        """The offsets table, wide form: header "z \\ x" + stations, then one row per waterline (metres)."""
        rows: list[list[Any]] = [["z \\ x (m)"] + [round(float(v), 4) for v in self.x]]
        for j, height in enumerate(self.z):
            rows.append([round(float(height), 4)] + [round(float(self.y[i, j]), 4) for i in range(self.x.size)])
        return rows

    def summary(self) -> dict:
        overall = 2 * float(self.y.max()) + (max(self.centres) - min(self.centres))
        return {"name": self.name, "stations": int(self.x.size), "waterlines": int(self.z.size),
                "length_m": self.length, "max_beam_m": overall, "depth_m": self.depth,
                "demihulls": len(self.centres), "notes": list(self.notes)}


# --------------------------------------------------------------------------- #
# Builders
# --------------------------------------------------------------------------- #

def _length(spec: dict, key: str, default: Any = None, required: bool = True) -> float:
    value = spec.get(key, default)
    if value is None:
        if required:
            raise NavalError(f"hull: {key} is required")
        return float("nan")
    number = units.q(value, "length", key)
    if number <= 0:
        raise NavalError(f"hull: {key} must be positive")
    return number


def _angle(spec: dict, key: str, default: float) -> float:
    return units.q(spec.get(key, f"{default} deg"), "angle", key)


def _grid(spec: dict, stations: int = 41, levels: int = 41) -> tuple[int, int]:
    n = int(spec.get("stations") or stations)
    m = int(spec.get("waterlines") or levels)
    if n < 3 or m < 2 or n > MAX_STATIONS or m > MAX_LEVELS:
        raise NavalError(f"stations 3..{MAX_STATIONS}, waterlines 2..{MAX_LEVELS}")
    return n, m


def _centres(spec: dict) -> tuple[float, ...]:
    count = int(spec.get("demihulls") or 1)
    if count == 1:
        return (0.0,)
    if count != 2:
        raise NavalError("demihulls: 1 (monohull) or 2 (catamaran); trimarans: give the offsets of each hull "
                         "and combine the results")
    spacing = _length(spec, "spacing")
    return (-spacing / 2, spacing / 2)


def box(spec: dict) -> Hull:
    length, beam, depth = _length(spec, "length"), _length(spec, "beam"), _length(spec, "depth")
    n, m = _grid(spec, 21, 21)
    x, z = np.linspace(0, length, n), np.linspace(0, depth, m)
    return Hull(x, z, np.full((n, m), beam / 2), _centres(spec), str(spec.get("name") or "box barge"))


def parametric(spec: dict) -> Hull:
    """Generalised Wigley hull: y = B/2 (1 - |xi|^p)(1 - zeta^q), xi = 2x/L - 1, zeta = (T - z)/T below the draft."""
    length, beam, draft = _length(spec, "length"), _length(spec, "beam"), _length(spec, "draft")
    depth = _length(spec, "depth", 2 * draft)
    if depth <= draft:
        raise NavalError("hull: depth must exceed the design draft")
    p_aft = float(spec.get("p_aft", spec.get("p", 2)))
    p_fwd = float(spec.get("p_fwd", spec.get("p", 2)))
    q = float(spec.get("q", 2))
    if min(p_aft, p_fwd, q) <= 0.2 or max(p_aft, p_fwd, q) > 20:
        raise NavalError("hull: the exponents p and q must be between 0.2 and 20")
    n, m = _grid(spec)
    x = np.linspace(0, length, n)
    below = np.linspace(0, draft, max(2, int(round(m * draft / depth))))
    z = np.concatenate([below, np.linspace(draft, depth, max(2, m - below.size + 1))[1:]])
    xi = 2 * x / length - 1
    plan = np.where(xi < 0, 1 - np.abs(xi) ** p_aft, 1 - np.abs(xi) ** p_fwd)
    zeta = np.clip((draft - z) / draft, 0, 1)
    shape = 1 - zeta ** q
    y = beam / 2 * np.outer(np.clip(plan, 0, None), shape)
    name = "Wigley hull" if p_aft == p_fwd == q == 2 else "parametric hull"
    return Hull(x, z, y, _centres(spec), str(spec.get("name") or name))


def chine(spec: dict) -> Hull:
    """Hard-chine V hull: constant chine beam aft, elliptic entry, keel rising in the forefoot, deadrise varying
    linearly from the transom to the bow, sides with flare."""
    length, beam, depth = _length(spec, "length"), _length(spec, "chine_beam", spec.get("beam")), _length(spec,
                                                                                                         "depth")
    beta_aft, beta_bow = _angle(spec, "deadrise_aft", 18), _angle(spec, "deadrise_bow", 40)
    flare = _angle(spec, "flare", 0)
    rise = units.q(spec.get("keel_rise_bow", 0.5 * depth), "length", "keel_rise_bow")
    entry, forefoot = float(spec.get("entry_start", 0.5)), float(spec.get("forefoot_start", 0.6))
    if not (0 <= entry < 1 and 0 <= forefoot < 1):
        raise NavalError("hull: entry_start and forefoot_start are fractions of the length from the transom (0..1)")
    if not (0 <= beta_aft < math.radians(60) and 0 <= beta_bow < math.radians(75)):
        raise NavalError("hull: deadrise between 0 and 60 deg aft, 75 deg at the bow")
    n, m = _grid(spec, 41, 81)
    x, z = np.linspace(0, length, n), np.linspace(0, depth, m)
    y = np.zeros((n, m))
    highest = 0.0
    for i, xv in enumerate(x):
        f = xv / length
        half = beam / 2 if f <= entry else beam / 2 * math.sqrt(max(0.0, 1 - ((f - entry) / (1 - entry)) ** 2))
        keel = 0.0 if f <= forefoot else rise * ((f - forefoot) / (1 - forefoot)) ** 2
        beta = beta_aft + (beta_bow - beta_aft) * f
        knuckle = keel + half * math.tan(beta)
        highest = max(highest, knuckle if half > 0 else keel)
        for j, height in enumerate(z):
            if height < keel:
                continue
            if height <= knuckle and beta > 1e-9:
                y[i, j] = min(half, (height - keel) / math.tan(beta))
            else:
                y[i, j] = half + (height - knuckle) * math.tan(flare)
    hull = Hull(x, z, y, _centres(spec), str(spec.get("name") or "hard-chine hull"))
    if highest >= depth:
        hull.notes.append("the chine (or the stem) rises above the deck somewhere: increase the depth or reduce the "
                          "deadrise / keel rise")
    return hull


def from_table(table: Any, unit: str = "m", name: str = "offsets") -> Hull:
    """An offsets table: {"x", "z", "y"} (y one row per station) or rows [[x, z, y], ...]."""
    factor = units.q(f"1 {unit}", "length")
    if isinstance(table, dict):
        try:
            x, z, y = (np.asarray(table[k], dtype=float) for k in ("x", "z", "y"))
        except KeyError as exc:
            raise NavalError(f"offsets: missing {exc} (give x stations, z waterlines, y half-breadths)") from None
        return Hull(x * factor, z * factor, y * factor, name=name)
    rows = np.asarray(table, dtype=float)
    if rows.ndim != 2 or rows.shape[1] != 3:
        raise NavalError("offsets rows must be [x, z, y] triples")
    return _from_long(rows * factor, name)


def _from_long(rows: np.ndarray, name: str) -> Hull:
    x = np.unique(rows[:, 0])
    z = np.unique(rows[:, 1])
    y = np.full((x.size, z.size), np.nan)
    for xv, zv, yv in rows:
        y[np.searchsorted(x, xv), np.searchsorted(z, zv)] = yv
    hull = Hull(x, z, np.nan_to_num(y, nan=0.0), name=name)
    if np.isnan(y).any():
        hull.notes.append(f"{int(np.isnan(y).sum())} missing offsets taken as 0 (no hull at that point)")
    return hull


def _number(text: str) -> float | None:
    text = text.strip().replace(" ", "")
    if not text or text in ("-", "—"):
        return None
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def read_offsets_csv(text: str, unit: str = "m", name: str = "offsets") -> Hull:
    """Offsets CSV (comma, semicolon or tab separated), wide or long form; empty cells = no hull (0)."""
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [row for row in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in row)]
    except csv.Error as exc:                     # a field over the csv limit, a NUL byte...
        raise NavalError(f"offsets CSV: unreadable ({exc})") from None
    if len(rows) < 3:
        raise NavalError("offsets CSV: too few rows")
    factor = units.q(f"1 {unit}", "length")
    header = [cell.strip().lower() for cell in rows[0]]
    if len(header) >= 3 and header[0].startswith(("x", "station")) and header[1].startswith(("z", "wl", "water",
                                                                                            "height")):
        long_rows = []
        for row in rows[1:]:
            values = [_number(cell) for cell in row[:3]]
            if values[0] is None or values[1] is None:
                continue
            long_rows.append([values[0], values[1], values[2] or 0.0])
        return _from_long(np.asarray(long_rows) * factor, name)
    stations = [_number(cell) for cell in rows[0][1:]]
    if not stations or any(v is None for v in stations):
        raise NavalError("offsets CSV: the first row must hold the station positions x (after a first label cell), "
                         "or use the long form with columns x, z, y")
    levels, matrix = [], []
    for row in rows[1:]:
        height = _number(row[0]) if row else None
        if height is None:
            continue
        values = [_number(cell) for cell in row[1:len(stations) + 1]]
        values += [None] * (len(stations) - len(values))
        levels.append(height)
        matrix.append([0.0 if v is None else v for v in values])
    order = np.argsort(levels)
    y = np.asarray(matrix)[order].T
    return Hull(np.asarray(stations) * factor, np.asarray(levels)[order] * factor, y * factor, name=name)


def write_offsets_csv(hull: Hull) -> str:
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(hull.offsets_rows())
    return buffer.getvalue()


def lines_plan(hull: Hull, buttocks: list[float] | None = None, waterlines: list[float] | None = None) -> dict:
    """The three views of the lines plan as polylines (metres): body plan (one section curve per station, y >= 0),
    half-breadth plan (one waterline curve per height, x vs y), profile (buttocks: for each offset y_b, the lowest
    height where the hull reaches it, x vs z; plus the keel / rabbet line and the sheer)."""
    heights = list(waterlines) if waterlines else [float(v) for v in hull.z[1:]]
    widest = float(hull.y.max())
    offsets = list(buttocks) if buttocks else [widest * f for f in (0.25, 0.5, 0.75)]
    sections = []
    for i, xv in enumerate(hull.x):
        wet = np.nonzero(hull.y[i] > 0)[0]
        start = max(int(wet[0]) - 1, 0) if wet.size else hull.z.size - 1
        sections.append({"x": float(xv), "points": [[float(hull.y[i, j]), float(hull.z[j])]
                                                    for j in range(start, hull.z.size)]})
    plan = []
    for height in heights:
        plan.append({"z": float(height), "points": [[float(xv), hull.halfbreadth(i, float(height))]
                                                     for i, xv in enumerate(hull.x)]})
    profile = []
    for offset in offsets:
        points = []
        for i, xv in enumerate(hull.x):
            row = hull.y[i]
            above = np.nonzero(row >= offset)[0]
            if above.size == 0:
                continue
            j = int(above[0])
            if j == 0:
                height = float(hull.z[0])
            else:
                y0, y1 = row[j - 1], row[j]
                height = float(hull.z[j - 1] + (offset - y0) / (y1 - y0) * (hull.z[j] - hull.z[j - 1])) \
                    if y1 != y0 else float(hull.z[j])
            points.append([float(xv), height])
        profile.append({"y": float(offset), "points": points})
    keel = []
    for i, xv in enumerate(hull.x):
        wet = np.nonzero(hull.y[i] > 0)[0]
        if wet.size:
            keel.append([float(xv), float(hull.z[max(int(wet[0]) - 1, 0)])])
    return {"sections": sections, "waterlines": plan, "buttocks": profile, "keel": keel,
            "sheer": [[float(xv), hull.depth] for xv in hull.x]}


BUILDERS = {"box": box, "parametric": parametric, "wigley": parametric, "chine": chine}


def build(spec: Any, loaded: Hull | None = None) -> Hull:
    """A hull from its description: {"type": box|parametric|wigley|chine, ...} or {"offsets": ...}; `loaded` is a
    hull already read from a file (then demihulls / spacing of the spec still apply)."""
    if loaded is not None:
        spec = spec if isinstance(spec, dict) else {}
        loaded.centres = _centres(spec)
        return loaded
    if not isinstance(spec, dict):
        raise NavalError("hull: give {type: box|parametric|wigley|chine, ...} or {offsets: ...}")
    if "offsets" in spec:
        hull = from_table(spec["offsets"], str(spec.get("unit") or "m"), str(spec.get("name") or "offsets"))
        hull.centres = _centres(spec)
        return hull
    kind = str(spec.get("type") or "").lower()
    if kind not in BUILDERS:
        raise NavalError(f"hull type {kind!r}: one of {', '.join(BUILDERS)} (or give offsets)")
    if kind == "wigley":
        spec = {**spec, "p": 2, "q": 2}
        spec.pop("p_aft", None), spec.pop("p_fwd", None)
    return BUILDERS[kind](spec)
