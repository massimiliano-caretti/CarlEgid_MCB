"""G-code limits and defaults, the machine and the report, durations, words and comments of a line."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


MAX_LINES = 30_000_000
MAX_BYTES = 1024 * 1024 * 1024
DEFAULT_ACCEL_PRINTER = 1500.0          # mm/s2 (common printer firmware default range 500-3000)
DEFAULT_ACCEL_CNC = 300.0               # mm/s2 (hobby routers 100-1000)
DEFAULT_JUNCTION_DEVIATION = 0.013      # mm (Marlin / GRBL default)
DEFAULT_RAPID_CNC = 3000.0              # mm/min, stated when no machine value is given
DEFAULT_FEED = 1500.0                   # mm/min when a file moves before setting any feed
HOTEND_LIMIT_C = 300                    # above: all-metal hotend and the right thermistor needed
BED_LIMIT_C = 120
WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
LAYER_COMMENT = re.compile(r"^;\s*(?:LAYER_CHANGE|LAYER:\s*-?\d+|layer\s+\d+|CHANGE_LAYER)", re.I)
TIME_COMMENTS = (
    re.compile(r";\s*estimated printing time \(normal mode\)\s*=\s*(.+)", re.I),
    re.compile(r";\s*estimated printing time\s*=\s*(.+)", re.I),
    re.compile(r";\s*total estimated time:\s*(.+)", re.I),
    re.compile(r";\s*model printing time:\s*(.+?)(?:;|$)", re.I),
    re.compile(r";TIME:(\d+)", re.I),
    re.compile(r";\s*Build time:\s*(.+)", re.I),
)
FACT_COMMENTS = {
    "filament_diameter": re.compile(r";\s*filament_diameter\s*[=:]\s*([\d.]+)", re.I),
    "filament_type": re.compile(r";\s*filament_type\s*[=:]\s*([^\s;,]+)", re.I),
    "material": re.compile(r";\s*(?:MATERIAL|TARGET_MACHINE\.NAME|PRINTER_MODEL)\s*[:=]\s*(.+)", re.I),
    "layer_height": re.compile(r";\s*layer_height\s*[=:]\s*([\d.]+)", re.I),
    "nozzle_diameter": re.compile(r";\s*nozzle_diameter\s*[=:]\s*([\d.]+)", re.I),
}


@dataclass
class Machine:
    """What the analysis needs to know of the machine (from the user's declared machine, else defaults)."""
    kind: str = ""                       # fdm | resin | cnc | laser | "" (detected)
    size_mm: tuple[float, float, float] | None = None
    accel: float | None = None           # mm/s2
    junction_deviation: float = DEFAULT_JUNCTION_DEVIATION
    rapid_mm_min: float | None = None
    max_feed_mm_min: float | None = None
    stock_thickness: float | None = None  # CNC: depth below Z0 where the stock ends


@dataclass
class Report:
    kind: str = ""
    lines: int = 0
    moves: int = 0
    time_s: float = 0.0
    feed_time_s: float = 0.0             # length / feed only (no acceleration): a lower bound
    slicer_time_s: float | None = None
    assumptions: list[str] = field(default_factory=list)
    extruded_mm: float = 0.0
    filament_diameter: float = 1.75
    filament_type: str = ""
    layers: int = 0
    layer_height: float | None = None
    travel_box: tuple[list[float], list[float]] | None = None
    work_box: tuple[list[float], list[float]] | None = None     # extruding / cutting / burning moves
    cut_length_mm: float = 0.0
    rapid_length_mm: float = 0.0
    tool_changes: list[dict] = field(default_factory=list)
    filament_changes: int = 0
    temperatures: dict = field(default_factory=dict)
    spindle_max_s: float = 0.0
    feeds_mm_min: tuple[float, float] | None = None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        data = {"kind": self.kind, "lines": self.lines, "moves": self.moves,
                "estimated_time": duration(self.time_s), "estimated_time_s": round(self.time_s, 1),
                "feed_only_time_s": round(self.feed_time_s, 1), "assumptions": self.assumptions}
        if self.slicer_time_s is not None:
            data["slicer_estimate"] = duration(self.slicer_time_s)
            data["slicer_estimate_s"] = round(self.slicer_time_s, 1)
        if self.kind == "fdm":
            data.update(filament_mm=round(self.extruded_mm, 1), filament_m=round(self.extruded_mm / 1000, 3),
                        filament_diameter_mm=self.filament_diameter, layers=self.layers,
                        filament_changes=self.filament_changes)
            if self.filament_type:
                data["filament_type"] = self.filament_type
            if self.layer_height:
                data["layer_height_mm"] = self.layer_height
        else:
            data.update(cutting_length_mm=round(self.cut_length_mm, 1), rapid_length_mm=round(self.rapid_length_mm, 1),
                        spindle_max_s=self.spindle_max_s)
        if self.feeds_mm_min:
            data["feeds_mm_min"] = [round(v, 1) for v in self.feeds_mm_min]
        if self.work_box:
            low, high = self.work_box
            data["work_extents_mm"] = {"min": [round(v, 3) for v in low], "max": [round(v, 3) for v in high],
                                       "size": [round(b - a, 3) for a, b in zip(low, high)]}
        if self.travel_box:
            low, high = self.travel_box
            data["travel_extents_mm"] = {"min": [round(v, 3) for v in low], "max": [round(v, 3) for v in high]}
        if self.tool_changes:
            data["tool_changes"] = self.tool_changes[:50]
        if self.temperatures:
            data["temperatures_c"] = self.temperatures
        data["problems"] = self.problems
        data["warnings"] = self.warnings
        if self.facts:
            data["slicer_facts"] = self.facts
        return data


def duration(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}h {minutes:02d}m {secs:02d}s" if hours else f"{minutes}m {secs:02d}s"


def parse_duration(text: str) -> float | None:
    """'1h 2m 3s', '1d 2h', '01:02:03', '3723' (seconds)."""
    text = str(text).strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    if re.fullmatch(r"\d+:\d{2}:\d{2}", text):
        h, m, s = (int(v) for v in text.split(":"))
        return float(h * 3600 + m * 60 + s)
    total, found = 0.0, False
    for value, unit in re.findall(r"(\d+(?:\.\d+)?)\s*([dhms])", text.lower()):
        total += float(value) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
        found = True
    return total if found else None


def _words(code: str) -> tuple[list[float], list[float], dict[str, float]]:
    """(G numbers, M numbers, the other words) of a line of code."""
    g_codes: list[float] = []
    m_codes: list[float] = []
    words: dict[str, float] = {}
    for letter, value in WORD.findall(code):
        letter = letter.upper()
        if letter == "G":
            g_codes.append(float(value))
        elif letter == "M":
            m_codes.append(float(value))
        else:
            words[letter] = float(value)
    return g_codes, m_codes, words


def _strip(line: str) -> tuple[str, str]:
    """(code, comment) of a line: ';' comments and '( )' comments."""
    comment = ""
    if ";" in line:
        line, comment = line.split(";", 1)
    if "(" in line:
        comment = " ".join(re.findall(r"\(([^)]*)\)", line)) + (" " + comment if comment else "")
        line = re.sub(r"\([^)]*\)", " ", line)
    return line.strip(), comment.strip()

