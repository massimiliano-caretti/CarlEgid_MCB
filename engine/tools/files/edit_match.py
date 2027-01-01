"""
Where an edit_file / multi_edit old_text is in the file, and what to tell the model when it is not
(engine/tools/files/edit.py).

agent.edit_matching chooses how an old_text is placed:
  exact     (default) the edit applies only where old_text occurs EXACTLY, once (or every occurrence with
            replace_all), as Claude Code's Edit tool. A miss is an error that shows the model what to copy: how many
            times the text occurs and at which lines, or the closest region of the file (numbered lines, the first line
            that differs, "only whitespace differs" when that is the case) and the advice to read the file again. The
            similarity search only SUGGESTS: nothing is written on a near match. A file the chat has not read (or
            written) cannot be edited, unless old_text has at least KNOWN_MIN_LINES lines and occurs exactly once
            (it shows the current text). One tolerance: the same block with every line shifted by the same
            indentation is applied, new_text shifted alike (shifted_replacement).
            A block with only a few lines off in their leading whitespace (the others exact) is applied too,
            those lines of new_text taking the file's indentation (reindented_replacement); so is one exact at first
            and then off by the same number of spaces to its end (mapped_replacement).
            A block that differs only in its count of blank lines and in trailing spaces is applied when it is
            UNIQUE, and the result says a tolerance was used (blank_drift_replacement, BLANK_DRIFT_NOTE). So is a
            unique block quoted with another indentation step (4 spaces for 2, spaces for tabs) in a language whose
            indentation carries no meaning, or shifted as a whole with other trailing spaces (edit_indent.py).
  tolerant  the behaviour before exact matching, byte for byte: line-edge whitespace tolerated on a unique block,
            near-match apply (near_match.py, agent.edit_near_match), the local apply model on a miss (fast_apply.py)
            and an exact, unique old_text accepted without a read.
The tolerant search itself (_find_tolerant, _reindent, closest_lines) lives here too and is used by both: by tolerant
mode to apply, by exact mode only to describe the miss.
"""

from __future__ import annotations

import difflib
import math
from typing import Any, Callable

from engine.tools.files import near_match

EXACT, TOLERANT = "exact", "tolerant"
CLOSEST_MATCH_LINES = 6
REGION_MARK = "\nClosest lines "            # start of the region part of a miss (the line-range window replaces it)
REGION_HEAD = REGION_TAIL = 8                # lines of a long closest region shown at its start and its end
MAX_OCCURRENCES = 6                          # occurrences of an ambiguous old_text listed with their lines
MAX_QUOTED_CHARS = 100                       # a line quoted in "first difference" at most this long


# --------------------------------------------------------------------------- #
# The setting
# --------------------------------------------------------------------------- #

def mode_of(settings: Any) -> str:
    """agent.edit_matching of `settings` (the turn's overridden view): exact unless it says tolerant."""
    from engine.agents.strategy.strategy_overrides import agent_of

    value = getattr(agent_of(settings), "edit_matching", EXACT)
    return TOLERANT if str(value or "").strip().lower() == TOLERANT else EXACT


def tolerant(context: Any) -> bool:
    """The edit tools of this call place old_text as before exact matching (module docstring)."""
    return mode_of(getattr(getattr(context, "services", None), "settings", None)) == TOLERANT


# --------------------------------------------------------------------------- #
# Tolerant search: leading / trailing whitespace of each line ignored
# --------------------------------------------------------------------------- #

def _normalized(line: str) -> str:
    return line.strip()


def tolerant_starts(content: str, old_text: str) -> list[int]:
    """0-based first lines of the blocks equal to old_text when each line's edge whitespace is ignored."""
    lines = content.splitlines(keepends=True)
    wanted = [_normalized(line) for line in old_text.strip("\n").splitlines()]
    if not wanted or not any(wanted):
        return []
    return [i for i in range(len(lines) - len(wanted) + 1)
            if all(_normalized(lines[i + j]) == wanted[j] for j in range(len(wanted)))]


def _find_tolerant(content: str, old_text: str) -> tuple[int, int] | None:
    """
    Searches for old_text ignoring spaces at the start/end of each line. Returns (start, end) in
    characters of the matching block of lines, only if the match is unique.
    """
    starts = tolerant_starts(content, old_text)
    if len(starts) != 1:
        return None
    lines = content.splitlines(keepends=True)
    size = len(old_text.strip("\n").splitlines())
    begin = sum(len(line) for line in lines[:starts[0]])
    end = begin + sum(len(line) for line in lines[starts[0]:starts[0] + size])
    return begin, end


def _reindent(new_text: str, old_block: str, old_text: str) -> str:
    """If the model got the indentation of the fragment wrong, the new part takes the real one of the file."""
    def indent(text: str) -> str:
        first = next((line for line in text.splitlines() if line.strip()), "")
        return first[:len(first) - len(first.lstrip())]
    real, given = indent(old_block), indent(old_text)
    if real == given:
        return new_text
    fixed = []
    for line in new_text.splitlines(keepends=True):
        fixed.append(real + line[len(given):] if line.startswith(given) and line.strip() else line)
    result = "".join(fixed)
    return result if old_block.endswith("\n") == result.endswith("\n") else result + ("\n" if old_block.endswith("\n") else "")


# --------------------------------------------------------------------------- #
# Exact mode: an old_text that proves the file's current text
# --------------------------------------------------------------------------- #

KNOWN_MIN_LINES = 3                          # non-blank lines of an old_text that stands for a read (exact mode)


def proves_current_text(old_text: str) -> bool:
    """An old_text long enough that, found EXACTLY once, it shows the model has the file's current text.

    The case: edit_file came with an old_text of 12,912 characters, the whole file exactly as it was (written and read
    before a restart), and was refused with "read the file first": the model never read it again and the turn went on
    without the edit. A file the chat never read is accepted when such an old_text occurs exactly once (edit._load); a
    file changed since the chat read it is still refused (file_versions.changed_since_read), and a short old_text still
    needs the read.
    """
    return sum(1 for line in (old_text or "").splitlines() if line.strip()) >= KNOWN_MIN_LINES


# --------------------------------------------------------------------------- #
# Exact mode: the same block shifted by a uniform indentation
# --------------------------------------------------------------------------- #

def _shift(file_line: str, wanted: str) -> tuple[str, str] | None:
    """("add", D) when file_line == D + wanted, ("drop", D) when wanted == D + file_line, D whitespace; None else."""
    if file_line == wanted:
        return ("add", "")
    if file_line.endswith(wanted) and not file_line[:len(file_line) - len(wanted)].strip():
        return ("add", file_line[:len(file_line) - len(wanted)])
    if wanted.endswith(file_line) and not wanted[:len(wanted) - len(file_line)].strip():
        return ("drop", wanted[:len(wanted) - len(file_line)])
    return None


def shifted_replacement(content: str, old_text: str, new_text: str) -> str | None:
    """content with old_text -> new_text when old_text is ONE block of whole lines of the file with every line
    shifted by the same indentation (each line, blank ones aside, has D more or D less), new_text shifted alike.

    The case: qwen3.5:9b copied a method from read_file with two spaces too many on every line (the line-number
    padding); "only whitespace differs, it is not applied" came back twice, and with it a strategy reset. A uniform
    shift changes nothing relative to the file once new_text takes the same shift, so it is applied; a block that is not
    unique, a mixed shift, or a new_text line indented less than the shift to drop stays the exact-mode miss (None).
    """
    wanted = old_text.split("\n")
    if wanted and wanted[-1] == "":
        wanted = wanted[:-1]
    if not wanted or not any(line.strip() for line in wanted):
        return None
    lines = content.split("\n")
    found: list[tuple[int, tuple[str, str]]] = []
    for start in range(len(lines) - len(wanted) + 1):
        shift: tuple[str, str] | None = None
        for offset, line in enumerate(wanted):
            have = lines[start + offset]
            if not line.strip():
                if have.strip():
                    break
                continue
            this = _shift(have, line)
            if this is None or this[1] == "" or (shift is not None and this != shift):
                break
            shift = this
        else:
            if shift is not None:
                found.append((start, shift))
                if len(found) > 1:
                    return None
    if len(found) != 1:
        return None
    start, (how, prefix) = found[0]
    unit = indent_unit(lines)
    shifted = []
    for line in new_text.split("\n"):
        if not line.strip():
            shifted.append(line)
        elif how == "drop" and _own_frame(_indent(line), len(prefix), unit):
            shifted.append(line)                          # this line already has the file's indentation
        elif how == "add":
            shifted.append(prefix + line)
        elif line.startswith(prefix):
            shifted.append(line[len(prefix):])
        else:
            return None
    new_lines = shifted[:-1] if old_text.endswith("\n") and shifted and shifted[-1] == "" else shifted
    return "\n".join(lines[:start] + new_lines + lines[start + len(wanted):])


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip(" \t"))]


def indent_unit(lines: list[str]) -> int:
    """The indentation step of the file: 4 or 2 when nearly every space-indented line is a multiple of it, else 0.
    The " * " lines of a block comment do not count: one JSDoc in a short file hid its step."""
    widths = [len(_indent(line)) for line in lines if line.strip() and line[0] == " " and "\t" not in _indent(line)
              and not line.lstrip().startswith(("* ", "*/")) and line.strip() != "*"]
    for unit in (4, 2):
        if widths and sum(1 for width in widths if width % unit == 0) >= 0.9 * len(widths):
            return unit
    return 0


def _own_frame(indent: str, shift: int, unit: int) -> bool:
    """
    A new_text line that is NOT shifted by `shift` spaces, when the file's step tells: 4 or 8 spaces in a file of
    4-space steps are the file's own, 6 and 10 are the line-number padding copied with them (v2/06, 2026-12-25: a
    new_text half in each frame came out broken and was refused as a syntax error).
    """
    return bool(unit and indent) and shift % unit != 0 and "\t" not in indent and len(indent) % unit == 0


def mapped_replacement(content: str, old_text: str, new_text: str) -> str | None:
    """content with old_text -> new_text when old_text is ONE block of whole lines of the file that differs only in
    leading whitespace, in one drift (_drifted), however many lines are off (reindented_replacement wants most exact).

    Rematch traces 2026-12-23..25: read_file prints two spaces after the line number and the model copies them from
    the second line on ("export class Emitter {" exact, then 20 lines two spaces too deep): six of the nine misses
    whose only difference was whitespace, 14 to 90 s each to send the block again. A line of new_text takes the
    indentation its own stands for; one old_text does not have is placed by the file's step, else by the block's own
    indentations, else by the shift. None when it cannot be told, or the block is not unique.
    """
    wanted = old_text.split("\n")
    if wanted and wanted[-1] == "":
        wanted = wanted[:-1]
    if sum(1 for line in wanted if line.strip()) < 2:
        return None
    lines = content.split("\n")
    found: list[tuple[int, dict[str, str]]] = []
    for start in range(len(lines) - len(wanted) + 1):
        mapping: dict[str, str] = {}
        for offset, line in enumerate(wanted):
            have = lines[start + offset]
            if have.lstrip(" \t") != line.lstrip(" \t") and (have.strip() or line.strip()):
                break
            if line.strip() and mapping.setdefault(_indent(line), _indent(have)) != _indent(have):
                break
        else:
            found.append((start, mapping))
            if len(found) > 1:
                return None
    if len(found) != 1:
        return None
    start, mapping = found[0]
    if not _drifted(wanted, lines[start:start + len(wanted)]):
        return None
    unit = indent_unit(lines)
    by_step = _by_step(wanted, new_text.split("\n"), mapping, unit)
    fixed = []
    for line in new_text.split("\n"):
        indent = (by_step or (lambda given: _placed(given, mapping, unit)))(_indent(line)) if line.strip() else ""
        if indent is None:
            return None
        fixed.append(indent + line.lstrip(" \t") if line.strip() else line)
    new_lines = fixed[:-1] if old_text.endswith("\n") and fixed and fixed[-1] == "" else fixed
    return "\n".join(lines[:start] + new_lines + lines[start + len(wanted):])


def _drifted(wanted: list[str], have: list[str]) -> bool:
    """
    One drift: the first line as in the file, and from a line on every one off by the same number of spaces; lines at
    the margin in both ("}") may stay there. Any other mix of shifts is refused, as before.
    """
    pairs = [(_indent(line), _indent(real)) for line, real in zip(wanted, have) if line.strip()]
    if any("\t" in indent for pair in pairs for indent in pair):
        return False
    shifts = [len(given) - len(real) for given, real in pairs]
    first = next((index for index, shift in enumerate(shifts) if shift), 0)
    return first > 0 and len({shift for shift, pair in zip(shifts[first:], pairs[first:]) if any(pair)}) == 1


def _in_file_frame(wanted: list[str], new_lines: list[str], mapping: dict[str, str]) -> bool:
    """new_text already has the file's indentation, only old_text was written with another: the lines they share tell,
    else the depths used (the file's, and none of old_text's)."""
    quoted = {line.strip(): _indent(line) for line in wanted if _indent(line)}
    shared = [(_indent(line), quoted[line.strip()]) for line in new_lines if line.strip() in quoted]
    if shared:
        return not any(now == given for now, given in shared) and any(now == mapping.get(given) for now, given in shared)
    used = {_indent(line) for line in new_lines if line.strip()} - {""}
    return bool(used & set(mapping.values())) and not used & set(mapping)


def _by_step(wanted: list[str], new_lines: list[str], mapping: dict[str, str], unit: int) -> Callable[[str], str] | None:
    """
    The file's indentation of any line of an edit written with ANOTHER indentation step than the file's (4 spaces for
    2), or None when the edit is not that: every indented line of old_text is one of its steps deep where the file is one
    of the file's.

    Rematch traces 2026-12-23..24 (a JavaScript file of 2-space steps, quoted with 4): only the depths old_text had were
    converted, 8 and 12 stayed as written, and the file came out with levels at 2, 8 and 12 spaces. The model's next
    edits quoted its own text, which was no longer in the file: up to four misses in a row, 1,400 characters each.
    """
    texts = [line for line in (*wanted, *new_lines) if line.strip()]
    indents = {_indent(line) for line in texts if not line.lstrip().startswith("*")} - {""}     # " * ": a comment's line
    if not unit or any("\t" in indent for indent in (*indents, *mapping.values())):
        return None
    step = math.gcd(*(len(indent) for indent in indents)) if indents else 0
    deep = [(len(given), len(real)) for given, real in mapping.items() if given in indents]
    if step in (0, 1, unit) or not deep or any(given * unit != real * step for given, real in deep):
        return None
    if _in_file_frame(wanted, new_lines, mapping):
        return lambda indent: indent
    return lambda indent: " " * (len(indent) // step * unit + len(indent) % step)


def _placed(indent: str, mapping: dict[str, str], unit: int) -> str | None:
    """The file's indentation of a new_text line with `indent`, from the block's mapping (None: it cannot be told)."""
    if indent in mapping:
        return mapping[indent]
    if "\t" in indent or any("\t" in text for pair in mapping.items() for text in pair):
        return None
    shifts = {len(given) - len(real) for given, real in mapping.items() if given != real}
    if len(shifts) != 1:
        return None
    shift = shifts.pop()
    if shift > 0 and (_own_frame(indent, shift, unit) or indent in mapping.values()):
        return indent
    if shift < 0 and indent in mapping.values():
        return None                                       # the file's own indentation, or a shifted one: ambiguous
    deepest = max(len(given) for given, real in mapping.items() if given != real)
    return " " * (len(indent) - shift) if len(indent) > deepest else None


def reindented_replacement(content: str, old_text: str, new_text: str) -> str | None:
    """content with old_text -> new_text when old_text is ONE block of whole lines of the file whose lines differ from
    it only in their leading whitespace on a FEW lines (at most as many as the exact ones), and each indentation of
    old_text stands for one indentation of the file: new_text's lines with that indentation take the file's.

    The case: old_text's first line "          return items" had 10 spaces, the file 8, the other nine lines exact;
    refused three times, then the whole file was rewritten with write_file. A block that is not unique, with more lines
    off than exact, or an indentation of old_text standing for two of the file stays the exact-mode miss (None).
    """
    wanted = old_text.split("\n")
    if wanted and wanted[-1] == "":
        wanted = wanted[:-1]
    if sum(1 for line in wanted if line.strip()) < 2:
        return None
    lines = content.split("\n")
    found: list[tuple[int, dict[str, str]]] = []
    for start in range(len(lines) - len(wanted) + 1):
        mapping: dict[str, str] = {}
        exact = off = 0
        for offset, line in enumerate(wanted):
            have = lines[start + offset]
            if not line.strip():
                if have.strip():
                    break
                continue
            if have.lstrip(" \t") != line.lstrip(" \t") or mapping.setdefault(_indent(line), _indent(have)) != _indent(have):
                break
            exact, off = (exact + 1, off) if have == line else (exact, off + 1)
        else:
            if off and exact >= off:
                found.append((start, mapping))
                if len(found) > 1:
                    return None
    if len(found) != 1:
        return None
    start, mapping = found[0]
    place = _by_step(wanted, new_text.split("\n"), mapping, indent_unit(lines)) or (
        lambda indent: mapping.get(indent, indent))
    fixed = [place(_indent(line)) + line.lstrip(" \t") if line.strip() else line for line in new_text.split("\n")]
    new_lines = fixed[:-1] if old_text.endswith("\n") and fixed and fixed[-1] == "" else fixed
    return "\n".join(lines[:start] + new_lines + lines[start + len(wanted):])


# --------------------------------------------------------------------------- #
# Exact mode: blank-line count and trailing spaces drifted
# --------------------------------------------------------------------------- #

BLANK_DRIFT_NOTE = ("(old_text matched with a tolerance: its blank lines or trailing spaces differed from the file at "
                    "lines {first}-{last}; the block is unique, so the edit was applied there.)")


def _blank_count(lines: list[str], from_start: bool) -> int:
    count = 0
    for line in (lines if from_start else reversed(lines)):
        if line.strip():
            break
        count += 1
    return count


def blank_drift_replacement(content: str, old_text: str, new_text: str) -> tuple[str, int, int] | None:
    """(content with old_text -> new_text, first line, last line) when old_text is ONE block of whole lines of the
    file once blank lines are ignored (their count anywhere in the block, 0 included) and trailing whitespace is
    ignored on every line. Leading whitespace and every other character stay exact. None when the block is not found
    or is not unique: the exact-mode miss stands.

    Measured 2026-12-12 (task 07, qwen3.5:9b): two edit_file calls on crm/billing.py failed with "First difference at
    line 4: the file has ''" and "at line 7: ... old_text has ''", one blank line more or less in old_text; ~45 s lost
    re-reading. The blank lines old_text has at its start or end are not part of the block, and the same number of blank
    lines at the start or end of new_text is dropped with them, so the file's own spacing around it stays.
    """
    wanted_all = old_text.split("\n")
    if wanted_all and wanted_all[-1] == "":
        wanted_all = wanted_all[:-1]
    wanted = [line.rstrip() for line in wanted_all if line.strip()]
    if not wanted:
        return None
    lines = content.split("\n")
    stripped = [line.rstrip() for line in lines]
    non_blank = [index for index, line in enumerate(stripped) if line.strip()]
    found: list[tuple[int, int]] = []
    for position in range(len(non_blank) - len(wanted) + 1):
        if all(stripped[non_blank[position + k]] == wanted[k] for k in range(len(wanted))):
            found.append((non_blank[position], non_blank[position + len(wanted) - 1]))
            if len(found) > 1:
                return None
    if len(found) != 1:
        return None
    first, last = found[0]
    new_lines = new_text.split("\n")
    if old_text.endswith("\n") and new_lines and new_lines[-1] == "":
        new_lines = new_lines[:-1]
    lead = min(_blank_count(wanted_all, True), _blank_count(new_lines, True))
    trail = min(_blank_count(wanted_all, False), _blank_count(new_lines, False))
    new_lines = new_lines[lead:len(new_lines) - trail]
    return "\n".join(lines[:first] + new_lines + lines[last + 1:]), first + 1, last + 1


def closest_lines(content: str, old_text: str, first_line: int = 1) -> str:
    """The lines of the file most similar to the first line searched for (helps the model correct itself)."""
    first = next((line.strip() for line in old_text.splitlines() if line.strip()), "")
    lines = content.splitlines()
    scored = sorted(((difflib.SequenceMatcher(None, first, line.strip()).ratio(), number, line)
                     for number, line in enumerate(lines, first_line)), reverse=True)[:CLOSEST_MATCH_LINES]
    return "\n".join(f"{number:>5}  {line}" for score, number, line in sorted(scored, key=lambda item: item[1]) if score > 0.4)


def best_match_block(content: str, old_text: str, upto_marker: str = "[upto]") -> tuple[int, int] | None:
    """
    (first, last) 1-based lines of the block of the file most similar to old_text, as many lines as old_text has.
    Candidate starts come from the lines most similar to each of the first non-empty lines of old_text (linear in the
    file, near_match.candidate_starts); each candidate block is compared whole. None for an empty file or text, or when
    nothing is similar.
    """
    lines = [line.strip() for line in content.splitlines()]
    wanted = [line.strip() for line in old_text.replace(upto_marker, "\n").strip("\n").splitlines()]
    if not lines or not any(wanted):
        return None
    size = min(len(wanted), len(lines))
    starts = near_match.candidate_starts(lines, wanted, size)
    if not starts:
        return None
    target = "\n".join(wanted[:size])
    best = max(sorted(starts), key=lambda start: difflib.SequenceMatcher(
        None, target, "\n".join(lines[start:start + size])).ratio())
    return best + 1, best + size


# --------------------------------------------------------------------------- #
# Exact mode: the errors of a miss (several occurrences, none)
# --------------------------------------------------------------------------- #

LONG_HINT = "read_file them, or use HEAD[upto]TAIL"     # what to do with the lines a long region omits


def _numbered(lines: list[str], first: int, last: int, omitted_hint: str = LONG_HINT) -> str:
    """Lines first..last (1-based) numbered as read_file shows them; a long block keeps its start and its end."""
    numbers = list(range(first, last + 1))
    if len(numbers) > REGION_HEAD + REGION_TAIL:
        omitted = len(numbers) - REGION_HEAD - REGION_TAIL
        shown = [f"{n:>5}  {lines[n - 1]}" for n in numbers[:REGION_HEAD]]
        shown.append(f"  ... {omitted} lines omitted ({omitted_hint}) ...")
        return "\n".join(shown + [f"{n:>5}  {lines[n - 1]}" for n in numbers[-REGION_TAIL:]])
    return "\n".join(f"{n:>5}  {lines[n - 1]}" for n in numbers)


def occurrence_lines(content: str, old_text: str) -> list[int]:
    """1-based first line of every (non-overlapping, as str.count counts them) occurrence of old_text."""
    found, start = [], content.find(old_text)
    while start != -1:
        found.append(content.count("\n", 0, start) + 1)
        start = content.find(old_text, start + len(old_text))
    return found


def ambiguous(content: str, old_text: str, count: int) -> str:
    """Several exact occurrences: where each one starts, with the line before it (context the model can add)."""
    lines, starts = content.splitlines(), occurrence_lines(content, old_text)
    where = ", ".join(str(n) for n in starts[:MAX_OCCURRENCES]) + (", ..." if len(starts) > MAX_OCCURRENCES else "")
    shown = "\n".join(_numbered(lines, max(1, n - 1), n) for n in starts[:MAX_OCCURRENCES])
    return (f"the text to replace appears {count} times (at lines {where}): add context lines to make it unique "
            f"or use replace_all=true. Where it starts (with the line before):\n{shown}")


def _indent_words(prefix: str) -> str:
    tabs, spaces = prefix.count("\t"), prefix.count(" ")
    parts = [f"{tabs} tab{'s' * (tabs != 1)}"] * bool(tabs) + [f"{spaces} space{'s' * (spaces != 1)}"] * bool(spaces)
    return " + ".join(parts) or "none"


def _whitespace_detail(file_line: str, wanted_line: str, subject: str = "old_text") -> str:
    """How a line of the file and its line of `subject` differ when only their edge whitespace does."""
    have = file_line[:len(file_line) - len(file_line.lstrip())]
    given = wanted_line[:len(wanted_line) - len(wanted_line.lstrip())]
    if have != given:
        return f"indentation: the file has {_indent_words(have)}, {subject} {_indent_words(given)}"
    return "trailing spaces at the end of the line"


def _quoted(line: str) -> str:
    text = line.strip()
    return repr(text if len(text) <= MAX_QUOTED_CHARS else text[:MAX_QUOTED_CHARS] + "...")


def _first_difference(lines: list[str], first: int, wanted: list[str], subject: str = "old_text") -> str:
    """
    The first line of the region that differs from its line of `subject`, said in one sentence: the first whose TEXT
    differs when there is one, for that is what makes the edit miss. Trace 2026-12-24: "line 4: only whitespace" was said
    of a block whose line 21 had other words; the model fixed the spaces and sent the wrong words again, three times.
    """
    texts = [offset for offset, line in enumerate(wanted)
             if first + offset > len(lines) or lines[first + offset - 1].strip() != line.strip()]
    for offset, line in list(enumerate(wanted))[texts[0] if texts else 0:]:
        number = first + offset
        if number > len(lines):
            return f" {subject} has more lines than the file from line {first}."
        have = lines[number - 1]
        if have == line:
            continue
        if have.strip() == line.strip():
            return f" First difference at line {number}: only whitespace ({_whitespace_detail(have, line, subject)})."
        return f" First difference at line {number}: the file has {_quoted(have)}, {subject} has {_quoted(line)}."
    return ""


NOT_FOUND = "text to replace not found in the file: old_text must match it exactly, every space and line included."


def not_found(content: str, old_text: str, upto_marker: str = "[upto]", head: str = NOT_FOUND,
              subject: str = "old_text", omitted_hint: str = LONG_HINT) -> str:
    """
    No exact occurrence: `head`, then the closest region of the file to copy `subject` from (REGION_MARK starts it).
    A block equal but for edge whitespace is named as such; otherwise the most similar block (best_match_block) with
    its first differing line. Nothing is applied. apply_patch says "the hunk" (engine/tools/files/patch/applying.py).
    """
    lines = content.splitlines()
    wanted = old_text.strip("\n").splitlines()
    starts = tolerant_starts(content, old_text)
    if starts:
        first, last = starts[0] + 1, starts[0] + len(wanted)
        detail = (_first_difference(lines, first, wanted, subject).replace(" First difference",
                                                                           " The first difference is")
                  or " The difference is in the line breaks at its start or end.")
        others = (f" ({len(starts)} blocks match when whitespace is ignored; the first is shown)"
                  if len(starts) > 1 else "")
        return (f"{head} Only whitespace differs from lines {first}-{last}{others}, it is not applied.{detail}"
                f"{REGION_MARK}{first}-{last} (current content, numbered; copy {subject} exactly from here):\n"
                f"{_numbered(lines, first, last, omitted_hint)}")
    block = best_match_block(content, old_text, upto_marker)
    if block is None:
        return f"{head} Nothing similar is in the file: read it again (read_file) and copy the exact text."
    first, last = block
    return (f"{head}{_first_difference(lines, first, wanted, subject)}"
            f"{REGION_MARK}{first}-{last}, the most similar region (current content, numbered; copy {subject} exactly "
            f"from here, or read_file it again if it is not the place):\n"
            f"{_numbered(lines, first, last, omitted_hint)}")
