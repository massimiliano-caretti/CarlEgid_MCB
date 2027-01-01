"""
Cases and grading of the capability evaluation (scripts/eval/run_eval.py): loading, validating and selecting the cases,
the prompt of a case, and the extraction and grading of the final "Answer: ..." line.
"""

from __future__ import annotations

import fnmatch
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
for _folder in ("bench", "release"):          # run_coding_bench, bench_gate / bench_identity, smoke_live
    sys.path.insert(1, str(Path(__file__).resolve().parents[1] / _folder))
from run_coding_bench import PROJECT_DIR  # noqa: E402

EVAL_DIR = PROJECT_DIR / "eval"

KINDS = ("choice", "integer", "fraction", "exact", "sequence", "lines")
DIFFICULTIES = ("easy", "medium", "hard")
PASSED, FAILED, INCOMPLETE, ERROR = "PASSED", "FAILED", "INCOMPLETE", "ERROR"
NO_ANSWER = "?"


def load_cases(eval_dir: Path = EVAL_DIR) -> tuple[list[dict], list[str]]:
    """All the cases of eval_dir/*.jsonl, plus the lines that are not valid JSON."""
    cases, errors = [], []
    for path in sorted(eval_dir.glob("*.jsonl")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError as exc:
                errors.append(f"{path.name}:{number}: invalid JSON ({exc})")
                continue
            if not isinstance(item, dict):
                errors.append(f"{path.name}:{number}: a case must be a JSON object")
                continue
            item["_where"] = f"{path.name}:{number}"
            cases.append(item)
    return cases, errors


def validate_cases(cases: list[dict]) -> list[str]:
    """Problems of the case definitions (empty list = all valid). Also checks that every key and alias
    is accepted by its own extractor when written as "Answer: <key>"."""
    errors: list[str] = []
    seen: set[str] = set()
    for case in cases:
        where = case.get("_where") or case.get("id") or "?"

        def bad(problem: str) -> None:
            errors.append(f"{where} [{case.get('id', '?')}]: {problem}")

        cid = case.get("id")
        if not isinstance(cid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]*", cid):
            bad("id must be a lowercase identifier")
        elif cid in seen:
            bad("duplicate id")
        else:
            seen.add(cid)
        if not isinstance(case.get("suite"), str) or not case["suite"].strip():
            bad("missing suite")
        kind = case.get("kind")
        if kind not in KINDS:
            bad(f"kind must be one of {', '.join(KINDS)}")
            continue
        if case.get("difficulty") not in DIFFICULTIES:
            bad(f"difficulty must be one of {', '.join(DIFFICULTIES)}")
        if not isinstance(case.get("question"), str) or not case["question"].strip():
            bad("missing question")
        if not isinstance(case.get("source"), str) or not case["source"].strip():
            bad("missing source")
        answer = case.get("answer")
        if not isinstance(answer, str) or not answer.strip():
            bad("missing answer")
            continue
        aliases = case.get("aliases", [])
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            bad("aliases must be a list of non-empty strings")
            aliases = []
        if "max_tokens" in case and (not isinstance(case["max_tokens"], int) or case["max_tokens"] <= 0):
            bad("max_tokens must be a positive integer")
        if "code" in case and not isinstance(case["code"], str):
            bad("code must be a string")

        if kind == "choice":
            choices = case.get("choices")
            if not isinstance(choices, list) or not 2 <= len(choices) <= 10 or \
                    not all(isinstance(c, str) and c.strip() for c in choices):
                bad("choice cases need 2-10 non-empty choices")
                continue
            if not re.fullmatch(r"[A-Z]", answer) or ord(answer) - ord("A") >= len(choices):
                bad("the answer of a choice case must be the letter of one of its choices")
        elif kind == "integer":
            if not re.fullmatch(r"-?\d+", answer):
                bad("the answer of an integer case must be an integer")
        elif kind == "fraction":
            reduced = normalize_fraction(answer)
            if reduced is None:
                bad("the answer of a fraction case must be an integer or a fraction")
            elif reduced != answer.replace(" ", ""):
                bad(f"the answer must be written reduced ({reduced})")
        elif kind == "lines":
            if not isinstance(case.get("code"), str) or not case["code"].strip():
                bad("lines cases need the code")
                continue
            expected = parse_line_spec(answer)
            if not expected:
                bad("the answer of a lines case must be line numbers (e.g. '5' or '5,6' or '5-7')")
            elif max(expected) > len(case["code"].split("\n")) or min(expected) < 1:
                bad("the answer points outside the code")
            cwe = case.get("cwe", [])
            if not isinstance(cwe, list) or not all(isinstance(c, str) and re.fullmatch(r"CWE-\d+", c) for c in cwe):
                bad("cwe must be a list like ['CWE-89']")
        if kind == "choice" and case.get("choices") is None:
            continue
        for key in [answer, *aliases]:
            got = extract_answer(case, f"Some reasoning.\nAnswer: {key}")
            if not answer_matches(case, got):
                bad(f"the extractor does not accept its own key {key!r} (read as {got!r})")
    return errors


def select_cases(cases: list[dict], suites: str = "all", case_ids: list[str] | None = None) -> list[dict]:
    """Filter by suite ("all", "smoke", or a comma list, "smoke" intersects) and by id patterns (fnmatch)."""
    tokens = {t.strip() for t in (suites or "all").split(",") if t.strip()}
    smoke = "smoke" in tokens
    names = tokens - {"smoke", "all"}
    selected = [c for c in cases if (not names or c.get("suite") in names) and (not smoke or c.get("smoke"))]
    if case_ids:
        patterns = [p.strip() for item in case_ids for p in item.split(",") if p.strip()]
        selected = [c for c in selected if any(fnmatch.fnmatchcase(c.get("id", ""), p) for p in patterns)]
    return selected


def build_prompt(case: dict) -> str:
    """The question as sent to the model, with the final-line instruction of its kind."""
    kind = case["kind"]
    parts = [case["question"].strip()]
    code = case.get("code")
    if code:
        if kind == "lines":
            numbered = "\n".join(f"{n:>3}| {line}" for n, line in enumerate(code.split("\n"), start=1))
            parts.append(f"Code (line numbers on the left):\n```{case.get('language', '')}\n{numbered}\n```")
        else:
            parts.append(f"```{case.get('language', '')}\n{code}\n```")
    if kind == "choice":
        parts.append("Choices:\n" + "\n".join(f"{chr(ord('A') + i)}. {c}" for i, c in enumerate(case["choices"])))
    final = "At the end, write exactly one final line in this format and do not write anything after it:\n"
    if kind == "choice":
        parts.append("Solve the question. " + final + "Answer: <letter>")
    elif kind == "integer":
        parts.append("Solve the problem. " + final + "Answer: <integer>")
    elif kind == "fraction":
        parts.append("Solve the problem. Reduce the result. " + final + "Answer: <integer or reduced fraction>")
    elif kind == "sequence":
        parts.append("Solve the problem. At the end, write exactly one final line containing the answers in the "
                     "requested order, separated by commas, and do not write anything after it:\n"
                     "Answer: <ordered answers>")
    elif kind == "lines":
        text = ("Name the single best line, or the smallest exact set of lines when the flaw cannot be pinned to "
                "one line. ")
        if case.get("cwe"):
            text += "Just before the final line, write one line in this format:\nCWE: CWE-<number>\n"
        parts.append(text + final + "Answer: <line number or comma-separated line numbers>")
    else:
        parts.append("Solve the problem. " + final + "Answer: <exact answer>")
    return "\n\n".join(parts)


_MARKER = re.compile(r"(?<![A-Za-z])answer(?![A-Za-z])\s*:", re.IGNORECASE)
_WORD_ANSWER = re.compile(r"(?<![A-Za-z])answer(?![A-Za-z])", re.IGNORECASE)
_NEGATION_CUES = {"not", "except", "excluding", "exclude", "excludes", "eliminate", "eliminates", "eliminated",
                  "reject", "rejects", "rejected", "rejecting"}
_CWE = re.compile(r"CWE[\s_-]?(\d+)", re.IGNORECASE)


def visible_text(text: str) -> str:
    """The text after the reasoning: what follows </think> (inline thinking), "" if it never closed."""
    if "</think>" in text:
        return text.split("</think>", 1)[1]
    if text.lstrip().startswith("<think>"):
        return ""
    return text


def find_answer_marker(visible: str) -> int:
    """Start of the last "answer:" marker; without a colon, the last word "answer"; -1 if none."""
    matches = list(_MARKER.finditer(visible))
    if matches:
        return matches[-1].start()
    matches = list(_WORD_ANSWER.finditer(visible))
    return matches[-1].start() if matches else -1


def answer_payload(visible: str) -> str | None:
    """Text after the last "Answer:" on its line (the next non-empty line when it is empty), None if absent."""
    matches = list(_MARKER.finditer(visible))
    if not matches:
        return None
    rest = visible[matches[-1].end():]
    lines = rest.split("\n")
    first = lines[0].strip(" \t*_")
    if not first:
        first = next((line.strip(" \t*_") for line in lines[1:] if line.strip(" \t*_")), "")
    return first


def format_ok(output: str) -> bool:
    """True when the last non-empty line of the answer is the "Answer:" line (strict format)."""
    lines = [line for line in visible_text(output).split("\n") if line.strip()]
    return bool(lines) and re.match(r"^[\s*_#>-]*answer[\s*_]*:", lines[-1], re.IGNORECASE) is not None


def _letter_negated(visible: str, start: int, index: int) -> bool:
    """The letter at `index` is rejected earlier on the same answer line ("not B", "rules out C")."""
    segment = visible[start:index]
    if "\n" in segment:
        segment = segment.rsplit("\n", 1)[1]
    words = re.findall(r"[A-Za-z']+", segment)
    if not words:
        return False
    word = words[-1].lower()
    if word.endswith("n't") or word in _NEGATION_CUES:
        return True
    return word == "out" and len(words) > 1 and words[-2].lower() in ("rule", "rules", "ruled")


def extract_letter(output: str, nchoices: int) -> str:
    if nchoices <= 0:
        return NO_ANSWER
    visible = visible_text(output)
    last = chr(ord("A") + nchoices - 1)
    marker = find_answer_marker(visible)
    if marker >= 0:
        end = min(len(visible), marker + 96)
        for i in range(marker, end):
            letter = visible[i].upper()
            if not "A" <= letter <= last:
                continue
            before = visible[i - 1] if i > 0 else " "
            after = visible[i + 1] if i + 1 < len(visible) else " "
            if before.isalpha() or after.isalpha() or after == "'":
                continue
            if after in " \t":
                rest = visible[i + 1:].lstrip(" \t")
                if rest[:1].islower():                    # "A careful check ..." is prose, not the pick
                    continue
            if _letter_negated(visible, marker, i):
                continue
            return letter
    for i in range(len(visible) - 1, -1, -1):           # fallback: the last standalone capital letter
        letter = visible[i]
        if "A" <= letter <= last:
            before = visible[i - 1] if i > 0 else " "
            after = visible[i + 1] if i + 1 < len(visible) else " "
            if not before.isalpha() and not after.isalpha():
                return letter
    return NO_ANSWER


# A decimal part is part of the token: "3.5" must never be read as the integer 3
_INTEGER = re.compile(r"(?<![\d.])-?\d{1,3}(?:,\d{3})+(?![\d,])(?:\.\d+)?|(?<![\d.])-?\d+(?:\.\d+)?")
_LEAD_MARKER = re.compile(r"^[\s*_#>-]*answer\b[\s*_]*:?", re.IGNORECASE)


def _integer_token(token: str) -> str:
    """'1,000' -> '1000', '082' -> '82', '3.0' -> '3'; a non-integer ('3.5') stays as it is (never matches)."""
    value = Fraction(token.replace(",", ""))
    return str(value.numerator) if value.denominator == 1 else token.replace(",", "")


def _lone_number(segment: str) -> str | None:
    text = re.sub(r"\\(boxed|text|mathrm)", "", segment)
    text = text.strip(" \t$*_`{}()").rstrip(".;:,!").strip(" \t$*_`{}()")     # markup only around the number
    return text if _INTEGER.fullmatch(text) else None


def extract_integer(output: str) -> str:
    visible = visible_text(output)
    marker = find_answer_marker(visible)
    if marker >= 0:
        line = _LEAD_MARKER.sub("", visible[marker:marker + 160].split("\n", 1)[0])
        # "m+n = 256+37 = 293" -> 293 and "42 = 6*7" -> 42: the right-most side that is just a number wins
        for segment in reversed(line.split("=")):
            lone = _lone_number(segment)
            if lone:
                return _integer_token(lone)
        eq = line.rfind("=")
        match = _INTEGER.search(line[eq + 1:] if eq >= 0 else line) or (eq >= 0 and _INTEGER.search(line))
        if match:
            return _integer_token(match.group())
    matches = _INTEGER.findall(visible)
    return _integer_token(matches[-1]) if matches else NO_ANSWER


def normalize_fraction(text: str) -> str | None:
    """'\\frac{6}{8}', '6/8', '0.75' -> '3/4'; integers -> '3'; None when there is no number."""
    text = re.sub(r"\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r"(\1)/(\2)", text)
    text = text.replace("$", "").replace("\\boxed", "").replace("{", "").replace("}", "")
    number = r"-?\d+(?:\.\d+)?"
    match = re.search(rf"\(?\s*({number})\s*\)?\s*/\s*\(?\s*({number})\s*\)?", text)
    try:
        if match:
            value = Fraction(match.group(1)) / Fraction(match.group(2))
        else:
            single = re.search(number, text)
            if not single:
                return None
            value = Fraction(single.group())
    except (ZeroDivisionError, ValueError):
        return None
    return str(value.numerator) if value.denominator == 1 else f"{value.numerator}/{value.denominator}"


def normalize_exact(text: str) -> str:
    text = re.sub(r"\\(boxed|left|right|text|mathrm)", "", text)
    text = re.sub(r"[\s$*{}`\"'°]", "", text).lower()
    return text.rstrip(".;:,!")


def normalize_sequence(text: str) -> str:
    """'[E, B, D]', 'E > B > D', 'E B D' -> 'e,b,d'."""
    text = re.sub(r"<[^>]*>", "", text)
    parts = re.split(r"[,;|>\u2192]+", text) if re.search(r"[,;|>\u2192]", text) else text.split()
    items = [re.sub(r"[^0-9A-Za-z+/.-]", "", part).lower().strip(".") for part in parts]
    return ",".join(item for item in items if item)


def parse_line_spec(spec: str) -> set[int]:
    """'5, 7-9 and line 12' -> {5, 7, 8, 9, 12} (CWE numbers are ignored)."""
    spec = _CWE.sub(" ", spec)
    lines: set[int] = set()
    for match in re.finditer(r"(\d+)\s*(?:-|\u2013|to)\s*(\d+)|(\d+)", spec):
        if match.group(3):
            lines.add(int(match.group(3)))
            continue
        a, b = sorted((int(match.group(1)), int(match.group(2))))
        if b - a <= 200:
            lines.update(range(a, b + 1))
    return lines


def extract_lines(output: str) -> str:
    visible = visible_text(output)
    payload = answer_payload(visible)
    if payload is not None:
        lines = parse_line_spec(payload)
        if lines:
            return ",".join(str(n) for n in sorted(lines))
    integer = extract_integer(_CWE.sub(" ", output))
    return integer


def extract_cwe(output: str) -> str | None:
    """The CWE named on the last "CWE:" line, else the last CWE mentioned."""
    visible = visible_text(output)
    lines = [line for line in visible.split("\n") if re.match(r"^[\s*_#>-]*cwe[\s*_]*:", line, re.IGNORECASE)]
    source = lines[-1] if lines else visible
    found = _CWE.findall(source)
    return f"CWE-{int(found[-1])}" if found else None


def extract_answer(case: dict, output: str) -> str:
    """The model's answer in the normalized form of the case kind ("?" when none)."""
    kind = case["kind"]
    if kind == "choice":
        return extract_letter(output, len(case.get("choices") or []))
    if kind == "integer":
        return extract_integer(output)
    if kind == "lines":
        return extract_lines(output)
    payload = answer_payload(visible_text(output))
    if payload is None:
        return NO_ANSWER
    if kind == "fraction":
        value = normalize_fraction(payload)
    elif kind == "sequence":
        value = normalize_sequence(payload)
    else:
        value = normalize_exact(payload)
    return value or NO_ANSWER


def normalize_expected(kind: str, text: str) -> str | None:
    if kind == "integer":
        return _integer_token(text.strip())
    if kind == "fraction":
        return normalize_fraction(text)
    if kind == "sequence":
        return normalize_sequence(text)
    if kind == "choice":
        return text.strip().upper()
    return normalize_exact(text)


def answer_matches(case: dict, got: str) -> bool:
    if not got or got == NO_ANSWER:
        return False
    kind = case["kind"]
    if kind == "lines":
        expected = parse_line_spec(case["answer"])
        given = parse_line_spec(got)
        if not given or not expected:
            return False
        # Default: every named line must be an accepted location of the flaw (adjacent equivalent lines are
        # listed in the key). require_all: the exact set.
        return given == expected if case.get("require_all") else given <= expected
    return any(got == normalize_expected(kind, key) for key in [case["answer"], *case.get("aliases", [])])


def grade(case: dict, output: str, truncated: bool = False) -> dict:
    """Status (PASSED / FAILED / INCOMPLETE), extracted answer, strict-format and CWE checks."""
    got = extract_answer(case, output)
    has_marker = answer_payload(visible_text(output)) is not None
    if got == NO_ANSWER or (truncated and not has_marker):
        status = INCOMPLETE
    else:
        status = PASSED if answer_matches(case, got) else FAILED
    result = {"status": status, "got": got, "passed": status == PASSED, "format_ok": format_ok(output)}
    if case.get("cwe"):
        cwe = extract_cwe(output)
        result["cwe"] = cwe
        result["cwe_ok"] = cwe in case["cwe"]
    return result
