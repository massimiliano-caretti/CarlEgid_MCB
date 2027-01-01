"""The model's picks of symbols and line ranges, bounded; the localization itself."""

from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path


from engine.coding.analysis.localization.model import (
    BODIES_TOTAL_CHARS,
    BODY_MAX_LINES,
    FileCandidate,
    LINES_ANSWER_TOKENS,
    Localization,
    Location,
    MAX_FILES,
    MAX_PICKED_SYMBOLS,
    MAX_RANGES,
    SKELETON_FILES,
    SYMBOLS_ANSWER_TOKENS,
    _setting,
    logger,
)
from engine.coding.analysis.localization.frames import is_test_path
from engine.coding.analysis.localization.ranking import W_SPECTRUM, _file_reason, project_facts, rank_files
from engine.coding.analysis.localization.skeleton import skeletons
from engine.core.service_views import SettingsView
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from engine.coding.analysis.localization.model import Ask, Frame, SpectrumRunner, SymbolInfo
    from engine.coding.analysis.localization.ranking import ProjectFacts

SYMBOL_PICK = re.compile(r"(?P<path>[\w./-]+\.\w{1,5})\s*::\s*(?P<name>[\w.$<>]+)(?:\s*[-:–—]\s*(?P<reason>.+))?")
RANGE_PICK = re.compile(r"(?P<path>[\w./-]+\.\w{1,5})\s*:\s*L?(?P<start>\d+)\s*(?:-|–|to)\s*L?(?P<end>\d+)"
                        r"(?:\s*\((?P<symbol>[^)]*)\))?(?:\s*[-:–—]\s*(?P<reason>.+))?")

SYMBOLS_REQUEST = (
    "[Fault localization, step 1/2: symbols] Do not call tools now. Below is a skeleton (line ranges, signatures, "
    "first docstring line) of the files most related to the request. Which functions / classes most likely need to "
    "change? Answer ONLY with up to {count} lines, most suspicious first, each exactly:\n"
    "path::Name - short reason\n(Name as in the skeleton; Class.method for methods.)\n\n{skeleton}"
)
LINES_REQUEST = (
    "[Fault localization, step 2/2: lines] Do not call tools now. These are the numbered bodies of the suspicious "
    "symbols. Which line ranges most likely need to change? Answer ONLY with up to {count} lines, most suspicious "
    "first, each exactly:\npath:START-END - short reason\n\n{bodies}"
)


def parse_symbol_picks(answer: str, facts: ProjectFacts, paths: list[str]) -> list[tuple[SymbolInfo, str]]:
    """Valid (symbol, reason) picks of the model's answer (names checked against the files' symbols)."""
    picks: list[tuple[SymbolInfo, str]] = []
    cache: dict[str, list[SymbolInfo]] = {}
    for raw in (answer or "").splitlines():
        match = SYMBOL_PICK.search(raw.strip().strip("`*-• "))
        if not match:
            continue
        path = re.sub(r"^(?:\./)+", "", match.group("path"))
        if path not in paths:
            path = next((p for p in paths if p.endswith("/" + path) or p == path), "")
        if not path:
            continue
        symbols = cache.setdefault(path, facts.symbols_of(path))
        name = match.group("name").strip(".")
        symbol = next((s for s in symbols if s.name == name), None) or next(
            (s for s in symbols if s.name.split(".")[-1] == name.split(".")[-1]), None)
        if symbol is None or any(symbol == p[0] for p in picks):
            continue
        picks.append((symbol, (match.group("reason") or "").strip()[:200]))
        if len(picks) >= MAX_PICKED_SYMBOLS:
            break
    return picks


def deterministic_symbols(result: Localization, facts: ProjectFacts) -> list[tuple[SymbolInfo, str]]:
    """Symbols containing the project frames (innermost first), then the defined names / callees of the top files."""
    picks: list[tuple[SymbolInfo, str]] = []
    seen: set[tuple[str, str]] = set()
    cache: dict[str, list[SymbolInfo]] = {}

    def keep(symbol: SymbolInfo, reason: str) -> None:
        if (symbol.path, symbol.name) not in seen and len(picks) < MAX_PICKED_SYMBOLS:
            seen.add((symbol.path, symbol.name))
            picks.append((symbol, reason))

    for frame in sorted(result.frames, key=lambda f: f.rank):
        if is_test_path(frame.path):
            continue
        symbols = cache.setdefault(frame.path, facts.symbols_of(frame.path))
        inner = [s for s in symbols if s.start <= frame.line <= s.end and s.kind not in ("class", "interface", "struct")]
        if inner:
            keep(min(inner, key=lambda s: s.end - s.start), f"stack frame at line {frame.line}")
    if result.spectrum is not None and result.spectrum.usable:
        for item in result.spectrum.functions[:2]:
            if not item.name:
                continue
            symbols = cache.setdefault(item.path, facts.symbols_of(item.path))
            symbol = next((s for s in symbols if s.name == item.name), None)
            if symbol is not None:
                keep(symbol, f"executed by the failing tests (Ochiai {item.score:.2f}, line {item.line})")
    for candidate in result.files[:SKELETON_FILES]:
        symbols = cache.setdefault(candidate.path, facts.symbols_of(candidate.path))
        for reason in candidate.reasons:
            match = re.match(r"(?:defines (\S+)|(\S+) is called by (\S+))", reason)
            if not match:
                continue
            name = match.group(1) or match.group(2)
            symbol = next((s for s in symbols if s.name == name), None)
            if symbol is not None:
                keep(symbol, reason)
    return picks


def completed(picks: list[tuple[SymbolInfo, str]], result: Localization,
              facts: ProjectFacts) -> list[tuple[SymbolInfo, str]]:
    """The picks with what a name alone does not give (reach.py): the readers of a named constant, and the code that
    makes the value the request speaks of, some calls away. Added to the picks, never in place of one."""
    from engine.coding.analysis.localization import reach
    from engine.coding.analysis.localization.ranking import PROTECTED_REASON

    protected = {c.path for c in result.files if PROTECTED_REASON in c.reasons}
    seen = {(symbol.path, symbol.name) for symbol, _ in picks}
    ways = {(item.symbol.path, item.symbol.name): item.reason for item in result.reached}
    picks = [(symbol, ways.get((symbol.path, symbol.name), reason) if reason.endswith("called by a named symbol") else reason)
             for symbol, reason in picks]                    # the index knows it is called, not from where
    more = [*reach.readers(facts, result), *((item.symbol, item.reason) for item in result.reached)]
    for symbol, reason in more:
        if len(picks) >= MAX_RANGES:
            break
        if (symbol.path, symbol.name) not in seen and symbol.path not in protected:
            seen.add((symbol.path, symbol.name))
            picks.append((symbol, reason))
    return picks


# --------------------------------------------------------------------------- #
# Step 3: lines
# --------------------------------------------------------------------------- #

def numbered_body(facts: ProjectFacts, symbol: SymbolInfo, focus: int = 0, max_lines: int = BODY_MAX_LINES) -> str:
    try:
        lines = (facts.root / symbol.path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    start, end = symbol.start, min(max(symbol.end, symbol.start), len(lines))
    if end - start + 1 > max_lines:
        if focus and start <= focus <= end:
            start = max(start, focus - max_lines // 2)
        end = min(end, start + max_lines - 1)
    body = "\n".join(f"{number:>5} | {lines[number - 1]}" for number in range(start, end + 1))
    return f"### {symbol.path}:{start}-{end} ({symbol.name})\n{body}"


def parse_range_picks(answer: str, picked: list[SymbolInfo]) -> list[Location]:
    """Valid line ranges of the model's answer (inside a picked symbol, clamped)."""
    ranges: list[Location] = []
    for raw in (answer or "").splitlines():
        match = RANGE_PICK.search(raw.strip().strip("`*-• "))
        if not match:
            continue
        path = re.sub(r"^(?:\./)+", "", match.group("path"))
        start, end = int(match.group("start")), int(match.group("end"))
        if end < start:
            start, end = end, start
        owner = next((s for s in picked if (s.path == path or s.path.endswith("/" + path))
                      and s.start - 2 <= start <= s.end + 2), None)
        if owner is None:
            continue
        start = min(max(start, owner.start), owner.end)                 # a pick a line or two past the symbol
        end = min(max(end, start), owner.end)
        if any(r.path == owner.path and r.start == start and r.end == end for r in ranges):
            continue
        ranges.append(Location(owner.path, start, end, owner.name, (match.group("reason") or "").strip()[:200], "model"))
        if len(ranges) >= MAX_RANGES:
            break
    return ranges


def default_range(symbol: SymbolInfo, reason: str, frames: list[Frame]) -> Location:
    lines = [f.line for f in frames if f.path == symbol.path and symbol.start <= f.line <= symbol.end]
    if lines:
        line = lines[0]
        return Location(symbol.path, max(symbol.start, line - 2), min(symbol.end, line + 2), symbol.name, reason, "frame")
    end = symbol.end if symbol.end - symbol.start <= 25 else symbol.start + 25
    return Location(symbol.path, symbol.start, end, symbol.name, reason, "ranking")


# --------------------------------------------------------------------------- #
# Pipeline
# --------------------------------------------------------------------------- #

async def _ask_bounded(ask: Ask, request: str, tokens: int, deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 1.0:
        return ""
    try:
        return await asyncio.wait_for(ask(request, tokens), timeout=remaining)
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        logger.info("Localization: the model did not answer within the time budget")
        return ""
    except Exception as exc:
        logger.warning("Localization side question failed: %s", exc)
        return ""


async def localize(root: Path, request: str, *, ask: Ask | None = None, context_texts: list[str] | None = None,
                   archive_texts: list[str] | None = None, max_s: float = 45.0, facts: ProjectFacts | None = None,
                   index_wait_s: float = 1.0, spectrum_runner: SpectrumRunner | None = None,
                   learned: Any = None) -> Localization:
    """
    The three steps (files -> symbols -> lines). Deterministic parts first (in a worker thread); the model steps only
    with `ask` and while the time budget lasts. spectrum_runner: the SBFL signal when failing tests are known (its own
    time budget; the model steps keep theirs). learned: the project's learned weights (LAB-4, lab.learned_localization;
    engine/coding/analysis/localization/learned.py), None = the ranking as always. Never raises: an empty Localization
    means "nothing found".
    """
    started = time.monotonic()
    deadline = started + max(1.0, float(max_s or 45.0))
    root = Path(root)
    try:
        if facts is None:
            facts = await asyncio.to_thread(project_facts, root, index_wait_s)
        result = await asyncio.to_thread(rank_files, root, request, facts, context_texts, archive_texts)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("Localization ranking failed: %s", exc, exc_info=True)
        return Localization(request=request[:2000], elapsed_s=time.monotonic() - started)
    if spectrum_runner is not None and result.failing_tests:
        spectrum_started = time.monotonic()
        try:
            merge_spectrum(result, await spectrum_runner(result, facts))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Spectrum-based localization failed: %s", exc)
        deadline += time.monotonic() - spectrum_started      # the model steps keep their own budget
    if learned is not None:
        learned.apply(result)
    if not result.files:
        result.elapsed_s = time.monotonic() - started
        return result
    paths = [c.path for c in result.files[:SKELETON_FILES]]
    picks: list[tuple[SymbolInfo, str]] = []
    step_s = 0.0
    if ask is not None:
        text = skeletons(facts, paths)
        asked = time.monotonic()
        answer = await _ask_bounded(ask, SYMBOLS_REQUEST.format(count=MAX_PICKED_SYMBOLS, skeleton=text),
                                    SYMBOLS_ANSWER_TOKENS, deadline)
        step_s = time.monotonic() - asked
        picks = parse_symbol_picks(answer, facts, [c.path for c in result.files])
        if picks:
            result.sources.append("model")
    if not picks:
        picks = deterministic_symbols(result, facts)
    picks = completed(picks, result, facts)
    result.symbols = [symbol for symbol, _ in picks]
    ranges: list[Location] = []
    # Adaptive: the line step is asked only when the measured speed of the symbol step says it fits the budget
    if ask is not None and picks and "model" in result.sources and deadline - time.monotonic() > 1.3 * step_s:
        bodies, used = [], 0
        for symbol, _ in picks:
            focus = next((f.line for f in result.frames if f.path == symbol.path and symbol.start <= f.line <= symbol.end), 0)
            body = numbered_body(facts, symbol, focus)
            if body and used + len(body) <= BODIES_TOTAL_CHARS:
                bodies.append(body)
                used += len(body)
        if bodies:
            answer = await _ask_bounded(ask, LINES_REQUEST.format(count=MAX_RANGES, bodies="\n\n".join(bodies)),
                                        LINES_ANSWER_TOKENS, deadline)
            ranges = parse_range_picks(answer, result.symbols)
    from engine.coding.analysis.localization import reach
    reasons = {(symbol.path, symbol.name): reason for symbol, reason in picks}
    covered = {(r.path, r.symbol) for r in ranges}
    for symbol, reason in picks:                       # every picked symbol keeps at least its default range
        if (symbol.path, symbol.name) not in covered:
            ranges.append(reach.with_constants(facts, default_range(symbol, reason or "suspicious symbol", result.frames)))
    if not ranges:
        ranges = reach.whole_files(facts, result)
    for location in ranges:
        if not location.reason:
            location.reason = reasons.get((location.path, location.symbol), "") or _file_reason(result, location.path)
        elif location.source == "model":
            extra = reasons.get((location.path, location.symbol))
            if extra and extra not in location.reason:
                location.reason = f"{location.reason} ({extra})"[:240]
    order = {c.path: i for i, c in enumerate(result.files)}
    result.ranges = ranges[:MAX_RANGES] if any(r.source == "model" for r in ranges) else sorted(
        ranges, key=lambda r: (r.source != "frame", order.get(r.path, 99), r.start))[:MAX_RANGES]
    result.elapsed_s = time.monotonic() - started
    return result


def merge_spectrum(result: Localization, spectrum) -> None:
    """Adds the Ochiai scores to the file ranking (the best function of each file names the reason and line)."""
    result.spectrum = spectrum
    if spectrum is None or not spectrum.usable:
        return
    candidates = {c.path: c for c in result.files}
    best = {}
    for item in spectrum.functions:
        best.setdefault(item.path, item)
    for path, score in sorted(spectrum.files.items(), key=lambda entry: -entry[1]):
        if score <= 0 or is_test_path(path):
            continue
        item = best.get(path)
        where = f"line {item.line}" + (f" in {item.name}" if item and item.name else "") if item else "its lines"
        candidate = candidates.setdefault(path, FileCandidate(path))
        bucket = result.signals.setdefault(path, {})             # LAB-4: recorded with a verified fix, never shown
        bucket["spectrum"] = bucket.get("spectrum", 0.0) + W_SPECTRUM * score
        candidate.add(W_SPECTRUM * score, f"run by the failing tests, not by the passing ones (Ochiai {score:.2f}, {where})",
                      item.line if item else 0)
    result.files = sorted((c for c in candidates.values() if c.score > 0), key=lambda c: (-c.score, c.path))[:MAX_FILES]
    if "spectrum" not in result.sources:
        result.sources.append("spectrum")


def spectrum_runner(services: SettingsView, context) -> SpectrumRunner | None:
    """
    The SBFL runner of a turn / of the localize tool: the failing tests' files in the run_tests sandbox, with
    agent.localization_spectrum_max_s; None when off, without computer access, for network users or in plan mode.
    """
    if not _setting(services, "localization_spectrum", True):
        return None
    if (not getattr(context, "computer_access", False) or getattr(context, "restricted", False)
            or getattr(context, "plan_mode", False) or not getattr(context, "project_root", None)):
        return None
    root = Path(context.project_root)

    async def run(result: Localization, facts: ProjectFacts):
        from engine.coding.analysis import spectrum
        from engine.coding.verification.loop_hooks import sandboxed_executor, verification_work_dir
        from engine.core.i18n import msg

        python = await asyncio.to_thread(spectrum.pytest_python, root, str(services.settings.agent.python_executable))
        if python is None:
            return spectrum.SpectrumResult(skipped="not a pytest project")
        work_dir = verification_work_dir(services, context)  # a temporary chat: its own tmp/ folder
        await context.status(msg("Running the failing tests with coverage"))
        budget = float(_setting(services, "localization_spectrum_max_s", spectrum.DEFAULT_BUDGET_S) or 0)
        return await spectrum.spectrum(root, result.failing_tests, result.tests, facts.symbols_of,
                                       sandboxed_executor(context, [root, work_dir]), work_dir, python, budget,
                                       exclude=is_test_path)
    return run
