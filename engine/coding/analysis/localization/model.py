"""The localization data (frames, candidates, locations) and its limits."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Awaitable, Callable

from engine.core.ids import new_id
from engine.core.service_views import SettingsView

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.localization.ranking import ProjectFacts

logger = logging.getLogger("engine.coding.analysis.localization")

Ask = Callable[[str, int], Awaitable[str]]
SpectrumRunner = Callable[["Localization", "ProjectFacts"], Awaitable[Any]]

CARD_KIND = "localization"
REGISTRY_ATTRIBUTE = "_localizations"
# Latest localization of the most recently localized chats (least recent dropped first): only the current turn of a
# chat reads it back, so a bound in chats keeps a long-running engine from growing with every chat ever coded in
MAX_REMEMBERED_CHATS = 64
MAX_FILES = 8                       # candidate files kept
POOL_FILES = 30                     # LAB-4: candidates whose signals are kept for the fix records
SKELETON_FILES = 4                  # files whose skeleton is shown to the model
SKELETON_FILE_CHARS = 1400          # skeleton of one file at most
SKELETON_TOTAL_CHARS = 4200         # all skeletons together at most
SKELETON_MAX_SYMBOLS = 60
MAX_PICKED_SYMBOLS = 4
BODY_MAX_LINES = 70                 # numbered lines of one symbol shown for the line picks
BODIES_TOTAL_CHARS = 6000
MAX_RANGES = 6
SCAN_MAX_FILES = 2500               # no index: files scanned at most
SCAN_MAX_S = 4.0
SCAN_MAX_BYTES = 400_000
NOTE_MAX_CHARS = 1800
SYMBOLS_ANSWER_TOKENS = 220
LINES_ANSWER_TOKENS = 220

CODE_SUFFIXES = (r"py|pyi|js|jsx|mjs|cjs|ts|tsx|mts|cts|go|rs|java|kt|kts|scala|groovy|cs|c|h|cc|cpp|cxx|hpp|hh|"
                 r"rb|php|swift|dart|ex|exs|lua|vue|svelte")
NOTE_TITLE = "## Localization (where to start: read these ranges first, widen only if they do not explain the task)"


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #

@dataclass
class Frame:
    file: str                       # as written in the trace
    line: int
    function: str = ""
    language: str = ""
    rank: int = 0                   # 0 = innermost frame of its trace
    path: str = ""                  # project-relative path ("" = not a project file)


@dataclass
class FileCandidate:
    path: str
    score: float = 0.0
    reasons: list[str] = field(default_factory=list)
    lines: list[int] = field(default_factory=list)      # lines named by stack frames

    def add(self, score: float, reason: str, line: int = 0) -> None:
        self.score += score
        if reason and reason not in self.reasons:
            self.reasons.append(reason)
        if line and line not in self.lines:
            self.lines.append(line)


@dataclass
class SymbolInfo:
    path: str
    name: str                       # qualified (Class.method)
    kind: str
    start: int
    end: int
    signature: str = ""
    doc: str = ""


@dataclass
class Location:
    path: str
    start: int
    end: int
    symbol: str = ""
    reason: str = ""
    source: str = "ranking"         # ranking | model | frame

    def where(self) -> str:
        return f"{self.path}:{self.start}-{self.end}" if self.end > self.start else f"{self.path}:{self.start}"


@dataclass
class Localization:
    request: str = ""
    files: list[FileCandidate] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)              # related / failing test files
    failing_tests: list[str] = field(default_factory=list)
    frames: list[Frame] = field(default_factory=list)
    symbols: list[SymbolInfo] = field(default_factory=list)     # picked symbols
    ranges: list[Location] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)            # signals used: frames, tests, mentions, index, scan, archive, spectrum, model
    spectrum: Any = None                                        # SpectrumResult (engine/coding/analysis/spectrum.py) or None
    reached: list[Any] = field(default_factory=list, repr=False, compare=False)     # reach.Reached, best first
    elapsed_s: float = 0.0
    card_id: str = field(default_factory=lambda: f"localization-{new_id()}")
    # LAB-4 (engine/coding/analysis/localization/learned.py): the ranked candidates beyond the shown ones, each one's
    # score per signal kind and the factor of a file the request protects. Recorded with a verified fix, never shown,
    # left out of note(), card() and to_dict()
    pool: list[FileCandidate] = field(default_factory=list, repr=False, compare=False)
    signals: dict[str, dict[str, float]] = field(default_factory=dict, repr=False, compare=False)
    factors: dict[str, float] = field(default_factory=dict, repr=False, compare=False)

    @property
    def empty(self) -> bool:
        return not self.files and not self.ranges

    def note(self, max_chars: int = NOTE_MAX_CHARS) -> str:
        if self.empty:
            return ""
        lines = [NOTE_TITLE]
        for number, location in enumerate(self.ranges[:MAX_RANGES], 1):
            label = f" ({location.symbol})" if location.symbol else ""
            lines.append(f"{number}. {location.where()}{label} - {location.reason or 'suspicious'}")
        listed = {location.path for location in self.ranges}
        others = [c for c in self.files if c.path not in listed][:5]
        if others:
            lines.append("Other candidate files: " + "; ".join(
                f"{c.path} ({', '.join(c.reasons[:2]) or 'related'})" for c in others))
        if self.tests:
            lines.append("Related tests: " + ", ".join(self.tests[:5]))
        spectrum_line = self.spectrum.note_line() if self.spectrum is not None else ""
        if spectrum_line:
            lines.append(spectrum_line)
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars].rsplit("\n", 1)[0]
        return text

    def card(self) -> dict:
        return {"id": self.card_id, "kind": CARD_KIND, "name": CARD_KIND,
                "items": [{"path": l.path, "start": l.start, "end": l.end, "symbol": l.symbol, "reason": l.reason[:200],
                           "source": l.source} for l in self.ranges[:MAX_RANGES]],
                "files": [{"path": c.path, "score": round(c.score, 1), "reasons": c.reasons[:3]} for c in self.files[:MAX_FILES]],
                "tests": self.tests[:6], "sources": list(self.sources)}

    def to_dict(self) -> dict:
        return {"files": [asdict(c) for c in self.files], "tests": list(self.tests),
                "failing_tests": list(self.failing_tests), "ranges": [asdict(r) for r in self.ranges],
                "symbols": [asdict(s) for s in self.symbols], "sources": list(self.sources),
                "spectrum": _spectrum_state(self.spectrum), "elapsed_s": round(self.elapsed_s, 2)}


def _spectrum_state(result) -> dict | None:
    if result is None:
        return None
    return {"failed": result.failed, "passed": result.passed, "tracer": result.tracer, "skipped": result.skipped,
            "partial": result.partial, "elapsed_s": round(result.elapsed_s, 2),
            "functions": [asdict(item) for item in result.functions[:6]]}


def _setting(services: SettingsView, name: str, default: Any) -> Any:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    value = getattr(agent, name, default) if agent is not None else default
    return default if value is None else value
