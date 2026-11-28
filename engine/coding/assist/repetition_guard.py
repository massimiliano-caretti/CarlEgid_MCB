"""
Degenerate-loop detection for streamed generations (item 20: long generation stability).

Small models with a low temperature sometimes fall into a loop: the same line, or the same block, written again
and again until the output limit. The step is lost and the tokens/time are wasted. RepetitionDetector watches the
streamed content and says when to stop; the caller then trims the loop (trim_degenerate) and, if it wants a
second try, resamples with resample_options (higher repeat penalty, a bit more temperature, another seed).

Two signals, both on EXACT repeats only, and only on PROSE-like text (a false cut destroys a legitimate answer):
  1. line run: the same meaningful line repeated LINE_REPEATS times in a row (SHORT_LINE_REPEATS when it is shorter
     than LONG_LINE_CHARS). Meaningful = at least MIN_WORDS distinct words of 3+ letters separated by spaces, and not
     a structural line: table rows ("| TBD | TBD |"), markup ("<td></td>" x7), board rows ("r n b q k b n r"),
     base64 / hex runs, rules, braces, numbers never count, nor do lines without letters. Similar-but-different
     lines (x1 = 0, x2 = 0, table rows) are different lines.
  2. period at the tail: the last characters are one unit of PERIOD_MIN..PERIOD_MAX characters repeated at least
     PERIOD_REPEATS times, covering at least PERIOD_MIN_SPAN characters (catches loops without newlines, or
     multi-line blocks repeated whole). The unit must be meaningful text in the same sense (words and spaces).
A third, trivial one: a run of WHITESPACE_RUN whitespace characters (endless newlines).

Cost: the line signal is incremental (only the completed lines of a chunk); the tail signal runs every
CHECK_EVERY new characters on a bounded window (WINDOW characters): O(1) amortised per streamed character.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

MIN_LINE_CHARS = 8
MIN_LETTERS = 3
MIN_WORDS = 2                                 # distinct words of 3+ letters in a meaningful line / unit
LINE_REPEATS = 6
LONG_LINE_CHARS = 40
SHORT_LINE_REPEATS = 20                       # a short line must repeat much longer before it counts as a loop
PERIOD_MIN = 10
PERIOD_MAX = 200
PERIOD_REPEATS = 4
PERIOD_MIN_SPAN = 240
WHITESPACE_RUN = 800
CHECK_EVERY = 200
WINDOW = PERIOD_MAX * PERIOD_REPEATS + 200

LETTERS = re.compile(r"[^\W\d_]")
WORD = re.compile(r"(?<![\w/+=])[^\W\d_]{3,}(?![\w/+=])")
STRUCTURAL = re.compile(r"^\s*(?:\||[-=*_#~+]{3,}|<[^>]*>\s*<|[\[{(]?\s*[\w.+-]{1,3}(?:\s*[,|]?\s+[\w.+-]{1,3}){3,}\s*[\]})]?\s*$)")
TRAILING_WHITESPACE = re.compile(r"\s+$")

# Resampling after a loop
RESAMPLE_REPEAT_PENALTY = 1.15
RESAMPLE_PENALTY_STEP = 0.05
RESAMPLE_PENALTY_MAX = 1.3
RESAMPLE_REPEAT_LAST_N = 256
RESAMPLE_TEMPERATURE_STEP = 0.15
RESAMPLE_TEMPERATURE_MAX = 1.0
DEFAULT_TEMPERATURE = 0.8                     # Ollama's default when the options do not set one
SEED_STEP = 1_000_003


def _wordy(text: str) -> bool:
    """Prose-like: at least MIN_WORDS distinct words of 3+ letters, separated by whitespace (not one long token)."""
    words = {word.lower() for word in WORD.findall(text)}
    return len(words) >= MIN_WORDS and re.search(r"\S\s+\S", text) is not None


def meaningful_line(line: str) -> bool:
    """
    A line whose exact repetition can mean a loop: long enough, prose-like, and not structural (table rows,
    markup, board rows, rules, base64 / hex, numbers, braces).
    """
    stripped = line.strip()
    if len(stripped) < MIN_LINE_CHARS or len(LETTERS.findall(stripped)) < MIN_LETTERS:
        return False
    if STRUCTURAL.match(stripped) or stripped.count("|") >= 2:
        return False
    return _wordy(re.sub(r"<[^>]*>", " ", stripped))


def repeats_needed(line: str, base: int = LINE_REPEATS) -> int:
    """Repetitions in a row that make a loop: many more for a short line."""
    return base if len(line.strip()) >= LONG_LINE_CHARS else max(base, SHORT_LINE_REPEATS)


def tail_period(text: str) -> int | None:
    """Length of the unit repeated at the end of text (see the module docstring), or None."""
    size = len(text)
    for period in range(PERIOD_MIN, PERIOD_MAX + 1):
        repeats = max(PERIOD_REPEATS, -(-PERIOD_MIN_SPAN // period))
        span = period * repeats
        if span > size:
            break
        unit = text[size - period:]
        if text[size - 2 * period:size - period] != unit:     # cheap rejection first
            continue
        if (unit + unit).find(unit, 1) < period:
            continue                                      # several copies of a shorter unit: judged at its period
        if unit.count("\n") == 1:                             # one line repeated: the line-run rule's threshold
            end = unit.index("\n")
            repeats = max(repeats, repeats_needed(unit[end + 1:] + unit[:end]))
            span = period * repeats
            if span > size:
                continue
        if text[size - span:] == unit * repeats and len(LETTERS.findall(unit)) >= MIN_LETTERS and _prose_unit(unit):
            return period
    return None


def _prose_unit(unit: str) -> bool:
    """A repeated unit that looks like generated prose / code statements, not a table, markup or encoded data."""
    if "\n" in unit:                                 # the tail may cut a line: judge the unit from a line start
        end = unit.index("\n")
        unit = unit[end + 1:] + unit[:end + 1]
    lines = [line for line in unit.splitlines() if line.strip()] or [unit]
    if all(STRUCTURAL.match(line.strip()) or line.count("|") >= 2 for line in lines):
        return False
    return _wordy(re.sub(r"<[^>]*>", " ", unit))


@dataclass
class RepetitionDetector:
    line_repeats: int = LINE_REPEATS
    detected: bool = False
    reason: str = ""
    _tail: str = ""                            # last WINDOW characters
    _partial: str = ""                         # current (incomplete) line
    _last_line: str = ""
    _run: int = 0
    _unchecked: int = 0
    _whitespace: int = 0
    total_chars: int = 0

    def feed(self, text: str) -> bool:
        """Adds a streamed chunk; True (and stays True) once a degenerate loop is detected. Never raises."""
        if self.detected or not text:
            return self.detected
        try:
            self._feed(text)
        except Exception as exc:                  # a guard: never a reason to break the stream
            logger.debug("Repetition check skipped: %s", exc)
        return self.detected

    def _feed(self, text: str) -> None:
        self.total_chars += len(text)
        self._tail = (self._tail + text)[-WINDOW:]
        self._track_whitespace(text)
        self._track_lines(text)
        self._unchecked += len(text)
        if not self.detected and self._unchecked >= CHECK_EVERY:
            self._unchecked = 0
            period = tail_period(self._tail)
            if period is not None:
                self._flag(f"the last {period}-character block repeats at least {PERIOD_REPEATS} times")

    def _track_whitespace(self, text: str) -> None:
        stripped = text.rstrip()
        if stripped:
            self._whitespace = len(text) - len(stripped)
        else:
            self._whitespace += len(text)
        if self._whitespace >= WHITESPACE_RUN:
            self._flag(f"{self._whitespace} whitespace characters in a row")

    def _track_lines(self, text: str) -> None:
        pieces = (self._partial + text).split("\n")
        self._partial = pieces.pop()[-WINDOW:]
        for line in pieces:
            if not meaningful_line(line):
                continue                          # braces, blank lines, rules: transparent for the run
            if line == self._last_line:
                self._run += 1
                if self._run >= repeats_needed(line, self.line_repeats):
                    self._flag(f"the same line repeats {self._run} times: {line.strip()[:60]!r}")
                    return
            else:
                self._last_line, self._run = line, 1

    def _flag(self, reason: str) -> None:
        if not self.detected:
            self.detected, self.reason = True, reason
            logger.info("Degenerate generation detected: %s", reason)


# --------------------------------------------------------------------------- #
# After a detection
# --------------------------------------------------------------------------- #

def _line_run_cut(text: str, repeats: int) -> int | None:
    """Offset right after the first occurrence of the first line that repeats `repeats` times in a row."""
    offset, last, run, first_end = 0, None, 0, 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        end = offset + len(line)
        if meaningful_line(body):
            if body == last:
                run += 1
                if run >= repeats_needed(body, repeats):
                    return first_end
            else:
                last, run, first_end = body, 1, end
        offset = end
    return None


def _period_cut(text: str) -> int | None:
    """Offset right after the first unit of the periodic region at the end of text."""
    period = tail_period(text)
    if period is None:
        return None
    start = len(text) - period
    while start - period >= 0 and text[start - period:start] == text[start:start + period]:
        start -= period
    while start > 0 and text[start - 1] == text[start - 1 + period]:
        start -= 1                                # the loop may start inside a unit
    cut = start + period
    if "\n" in text[start:cut] and text[cut - 1] != "\n":
        line_end = text.find("\n", cut)           # a multi-line unit: keep its last line whole
        cut = line_end if line_end != -1 else cut
    return cut


def trim_degenerate(text: str, line_repeats: int = LINE_REPEATS) -> str:
    """The text before the loop (one copy of the repeated line/block kept); unchanged when there is no loop."""
    try:
        cuts = [cut for cut in (_line_run_cut(text, line_repeats), _period_cut(text)) if cut is not None]
        whitespace = TRAILING_WHITESPACE.search(text)
        if whitespace and len(whitespace.group()) >= WHITESPACE_RUN:
            cuts.append(whitespace.start())
    except Exception as exc:
        logger.debug("Degenerate text not trimmed: %s", exc)
        return text
    return text[:min(cuts)].rstrip() if cuts else text


def resample_options(options: dict | None, attempt: int = 1) -> dict:
    """
    Sampling options for a retry after a loop (attempt 1, 2...): higher repeat_penalty, repeat_last_n 256,
    temperature raised by 0.15 per attempt (capped), a different seed. Only sampling options change: Ollama keeps
    the model loaded and the prompt cache valid (num_ctx and the rest are untouched).
    """
    result = dict(options or {})
    attempt = max(1, int(attempt or 1))
    penalty = min(RESAMPLE_PENALTY_MAX, RESAMPLE_REPEAT_PENALTY + RESAMPLE_PENALTY_STEP * (attempt - 1))
    result["repeat_penalty"] = max(float(result.get("repeat_penalty") or 0), penalty)
    result["repeat_last_n"] = max(int(result.get("repeat_last_n") or 0), RESAMPLE_REPEAT_LAST_N)
    base = float(result.get("temperature", DEFAULT_TEMPERATURE) or 0.0)
    result["temperature"] = round(min(max(base, RESAMPLE_TEMPERATURE_MAX),
                                      base + RESAMPLE_TEMPERATURE_STEP * attempt), 3)
    result["seed"] = (int(result.get("seed") or 0) + SEED_STEP * attempt) % (2 ** 31 - 1)
    return result
