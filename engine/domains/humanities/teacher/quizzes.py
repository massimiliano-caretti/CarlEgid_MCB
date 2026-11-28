"""
Quizzes: validation, grading and item analysis (computed), exports to Moodle GIFT and Aiken.

Question kinds: mcq (one right option), multi (several right options), truefalse, short (accepted answers, case and
accent insensitive), numeric (answer and tolerance), cloze (the text with {{blank}} gaps and their answers),
order (the items in the right order).
"""

from __future__ import annotations

import math
import re
import unicodedata

KINDS = ("mcq", "multi", "truefalse", "short", "numeric", "cloze", "order")
BLANK = re.compile(r"\{\{(.+?)\}\}")


def normalise(text) -> str:
    value = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^\w]+", " ", value).strip()


def validate(questions: list) -> tuple[list[dict], list[str]]:
    """Cleaned questions and the problems found (an empty list = ready to use)."""
    clean, problems = [], []
    for number, raw in enumerate(questions or (), 1):
        q = dict(raw)
        kind = str(q.get("kind") or "mcq").lower()
        q["kind"] = kind
        q["id"] = str(q.get("id") or number)
        if kind not in KINDS:
            problems.append(f"Q{number}: unknown kind {kind!r}")
            continue
        if not str(q.get("question") or q.get("text") or "").strip():
            problems.append(f"Q{number}: no question text")
        q["question"] = str(q.get("question") or q.get("text") or "").strip()
        if kind in ("mcq", "multi"):
            options = [str(o) for o in q.get("options") or []]
            answer = q.get("answer")
            keys = answer if isinstance(answer, list) else [answer]
            index = [_option_index(k, options) for k in keys if k is not None]
            if len(options) < 2:
                problems.append(f"Q{number}: needs at least 2 options")
            if None in index or not index:
                problems.append(f"Q{number}: the answer must be one of the options (text or 0-based index)")
            elif kind == "mcq" and len(index) != 1:
                problems.append(f"Q{number}: mcq has exactly one right option (use kind multi)")
            if len(set(normalise(o) for o in options)) != len(options):
                problems.append(f"Q{number}: two options are the same")
            if any(normalise(o) in ("all of the above", "tutte le precedenti", "none of the above",
                                    "nessuna delle precedenti") for o in options):
                problems.append(f"Q{number}: avoid 'all / none of the above' (it tests the format, not the idea)")
            q["options"], q["answer"] = options, sorted(i for i in index if i is not None)
        elif kind == "truefalse":
            value = q.get("answer")
            if isinstance(value, str):
                value = normalise(value) in ("true", "vero", "v", "t", "si", "yes")
            q["answer"] = bool(value)
        elif kind == "short":
            answers = q.get("answer")
            q["answer"] = [str(a) for a in (answers if isinstance(answers, list) else [answers]) if a is not None]
            if not q["answer"]:
                problems.append(f"Q{number}: short needs at least one accepted answer")
        elif kind == "numeric":
            try:
                q["answer"] = float(q.get("answer"))
                q["tolerance"] = abs(float(q.get("tolerance", 0)))
            except (TypeError, ValueError):
                problems.append(f"Q{number}: numeric needs a number answer (and an optional tolerance)")
        elif kind == "cloze":
            gaps = BLANK.findall(q["question"])
            if not gaps:
                problems.append(f"Q{number}: cloze text needs {{{{gaps}}}}")
            q["answer"] = [[part.strip() for part in gap.split("|")] for gap in gaps]
        elif kind == "order":
            items = [str(i) for i in q.get("answer") or q.get("items") or []]
            if len(items) < 2:
                problems.append(f"Q{number}: order needs the items in the right order (answer)")
            q["answer"] = items
        clean.append(q)
    ids = [q["id"] for q in clean]
    if len(set(ids)) != len(ids):
        problems.append("two questions have the same id")
    return clean, problems


def _option_index(key, options: list[str]) -> int | None:
    if isinstance(key, bool):
        return None
    if isinstance(key, int) or (isinstance(key, str) and key.strip().isdigit() and int(key) < len(options)
                                and normalise(key) not in map(normalise, options)):
        value = int(key)
        return value if 0 <= value < len(options) else None
    if isinstance(key, str) and len(key.strip()) == 1 and key.strip().isalpha():
        value = ord(key.strip().lower()) - ord("a")
        if 0 <= value < len(options) and normalise(key) not in map(normalise, options):
            return value
    wanted = normalise(key)
    for index, option in enumerate(options):
        if normalise(option) == wanted:
            return index
    return None


def student_view(questions: list[dict]) -> list[dict]:
    """The questions WITHOUT the key (what the learner sees); order items are shown shuffled deterministically."""
    view = []
    for q in questions:
        item = {"id": q["id"], "kind": q["kind"], "question": BLANK.sub("_____", q["question"])}
        if q["kind"] in ("mcq", "multi"):
            item["options"] = [f"{chr(65 + i)}) {o}" for i, o in enumerate(q["options"])]
        if q["kind"] == "order":
            items = list(q["answer"])
            item["items"] = items[1::2] + items[0::2]
        view.append(item)
    return view


def grade_one(q: dict, given) -> tuple[float, str]:
    """Score 0-1 of one answer and the right answer as text."""
    kind = q["kind"]
    if kind == "mcq":
        right = q["answer"][0]
        index = _option_index(given, q["options"]) if given is not None else None
        return float(index == right), f"{chr(65 + right)}) {q['options'][right]}"
    if kind == "multi":
        keys = given if isinstance(given, list) else re.split(r"[,; ]+", str(given or ""))
        chosen = {i for i in (_option_index(k, q["options"]) for k in keys if str(k).strip()) if i is not None}
        right = set(q["answer"])
        # partial credit: right picks minus wrong picks, never below 0
        score = max(0.0, (len(chosen & right) - len(chosen - right)) / len(right))
        return score, ", ".join(f"{chr(65 + i)}) {q['options'][i]}" for i in sorted(right))
    if kind == "truefalse":
        value = given if isinstance(given, bool) else normalise(given) in ("true", "vero", "v", "t", "si", "yes")
        return float(value == q["answer"]), "true" if q["answer"] else "false"
    if kind == "short":
        return float(normalise(given) in {normalise(a) for a in q["answer"]}), q["answer"][0]
    if kind == "numeric":
        try:
            value = float(str(given).replace(",", "."))
        except (TypeError, ValueError):
            return 0.0, f"{q['answer']:g} ± {q.get('tolerance', 0):g}"
        tolerance = q.get("tolerance", 0) or 1e-9 * max(1.0, abs(q["answer"]))
        return float(abs(value - q["answer"]) <= tolerance), f"{q['answer']:g} ± {q.get('tolerance', 0):g}"
    if kind == "cloze":
        answers = given if isinstance(given, list) else [part for part in re.split(r"\s*[;|]\s*", str(given or ""))]
        hits = sum(1 for i, accepted in enumerate(q["answer"])
                   if i < len(answers) and normalise(answers[i]) in {normalise(a) for a in accepted})
        return hits / len(q["answer"]), "; ".join(a[0] for a in q["answer"])
    if kind == "order":
        items = given if isinstance(given, list) else re.split(r"\s*[,;>]\s*", str(given or ""))
        right = [normalise(i) for i in q["answer"]]
        got = [normalise(i) for i in items]
        return float(got == right), " > ".join(q["answer"])
    raise ValueError(kind)


def grade(questions: list[dict], answers: dict) -> dict:
    rows, total = [], 0.0
    for q in questions:
        given = answers.get(q["id"], answers.get(str(q["id"])))
        score, right = grade_one(q, given if given is not None else "")
        if given is None or (isinstance(given, str) and not given.strip()):
            score = 0.0                                  # not answered: never right (an empty false is not "false")
        total += score
        row = {"id": q["id"], "score": round(score, 3), "given": given, "right_answer": right}
        if q.get("explanation"):
            row["explanation"] = q["explanation"]
        rows.append(row)
    percent = 100 * total / max(1, len(questions))
    return {"score": round(total, 2), "max": len(questions), "percent": round(percent, 1), "questions": rows,
            "to_review": [r["id"] for r in rows if r["score"] < 1]}


def item_analysis(questions: list[dict], attempts: list[dict]) -> dict:
    """Difficulty (share right) and discrimination (point-biserial vs the rest-score) per question."""
    if len(attempts) < 2:
        raise ValueError("item analysis needs at least 2 attempts")
    matrix = [[next((r["score"] for r in a["questions"] if r["id"] == q["id"]), 0.0) for q in questions]
              for a in attempts]
    result = []
    for j, q in enumerate(questions):
        item = [row[j] for row in matrix]
        rest = [sum(row) - row[j] for row in matrix]
        p = sum(item) / len(item)
        r = _pearson(item, rest)
        flag = ""
        if p > 0.9:
            flag = "too easy"
        elif p < 0.2:
            flag = "too hard or wrong key: check it"
        if r is not None and r < 0.1:
            flag = (flag + "; " if flag else "") + "does not separate strong and weak answers: rewrite"
        result.append({"id": q["id"], "difficulty_p": round(p, 2),
                       "discrimination_r": None if r is None else round(r, 2), "flag": flag})
    totals = [sum(row) for row in matrix]
    return {"attempts": len(attempts), "mean_percent": round(100 * sum(totals) / (len(totals) * len(questions)), 1),
            "items": result, "reliability_kr20": _kr20(matrix)}


def _pearson(x: list[float], y: list[float]) -> float | None:
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    if sx == 0 or sy == 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy)


def _kr20(matrix: list[list[float]]) -> float | None:
    k = len(matrix[0])
    totals = [sum(row) for row in matrix]
    mean = sum(totals) / len(totals)
    variance = sum((t - mean) ** 2 for t in totals) / len(totals)
    if k < 2 or variance == 0:
        return None
    pq = sum((p := sum(row[j] for row in matrix) / len(matrix)) * (1 - p) for j in range(k))
    return round(k / (k - 1) * (1 - pq / variance), 3)


# --------------------------------------------------------------------------- #
# Exports
# --------------------------------------------------------------------------- #

def _gift_escape(text: str) -> str:
    return re.sub(r"([~=#{}:])", r"\\\1", str(text))


def to_gift(questions: list[dict], title: str = "") -> str:
    """Moodle GIFT (Questions > Import > GIFT)."""
    out = [f"$CATEGORY: {title}\n" if title else ""]
    for q in questions:
        name = f"::{_gift_escape(q['id'])}::"
        text = _gift_escape(BLANK.sub("_____", q["question"]))
        kind = q["kind"]
        if kind == "mcq":
            body = " ".join(("=" if i in q["answer"] else "~") + _gift_escape(o) for i, o in enumerate(q["options"]))
        elif kind == "multi":
            right = len(q["answer"])
            wrong = len(q["options"]) - right
            body = " ".join((f"~%{_pct(100 / right)}%" if i in q["answer"] else f"~%-{_pct(100 / max(1, wrong))}%")
                            + _gift_escape(o) for i, o in enumerate(q["options"]))
        elif kind == "truefalse":
            body = "TRUE" if q["answer"] else "FALSE"
        elif kind == "short":
            body = " ".join("=" + _gift_escape(a) for a in q["answer"])
        elif kind == "numeric":
            body = f"#{q['answer']:g}:{q.get('tolerance', 0):g}"
        elif kind == "cloze":
            parts = BLANK.split(q["question"])
            gaps = iter(q["answer"])
            text = "".join(_gift_escape(p) if i % 2 == 0 else
                           "{" + " ".join("=" + _gift_escape(a) for a in next(gaps)) + "}"
                           for i, p in enumerate(parts))
            out.append(f"{name}{text}\n")
            continue
        else:                                            # order: GIFT matching, position -> item
            body = " ".join(f"={n + 1} -> {_gift_escape(item)}" for n, item in enumerate(q["answer"]))
        out.append(f"{name}{text} {{{body}}}\n")
    return "\n".join(part for part in out if part)


def _pct(value: float) -> str:
    return f"{value:.5f}".rstrip("0").rstrip(".")


def to_aiken(questions: list[dict]) -> tuple[str, list[str]]:
    """Aiken (mcq only); the ids of the questions it cannot hold."""
    lines, skipped = [], []
    for q in questions:
        if q["kind"] != "mcq" or len(q["options"]) > 26:
            skipped.append(q["id"])
            continue
        lines.append(q["question"].replace("\n", " "))
        lines += [f"{chr(65 + i)}. {o}" for i, o in enumerate(q["options"])]
        lines += [f"ANSWER: {chr(65 + q['answer'][0])}", ""]
    return "\n".join(lines), skipped


def worksheet(questions: list[dict], title: str = "Quiz") -> tuple[str, str]:
    """A printable worksheet and its separate answer key (Markdown)."""
    sheet = [f"# {title}", "", "Name: ____________________   Date: ___________", ""]
    key = [f"# {title} — answer key", ""]
    for n, item in enumerate(student_view(questions), 1):
        sheet.append(f"**{n}.** {item['question']}")
        for option in item.get("options", []):
            sheet.append(f"   - [ ] {option}")
        if item["kind"] == "order":
            sheet.append("   Put in order: " + " · ".join(item["items"]))
        if item["kind"] in ("short", "numeric"):
            sheet.append("   ____________________________")
        sheet.append("")
        q = questions[n - 1]
        key.append(f"{n}. {grade_one(q, '')[1]}" + (f" — {q['explanation']}" if q.get("explanation") else ""))
    return "\n".join(sheet), "\n".join(key)


def to_moodle_xml(questions: list[dict], title: str = "") -> tuple[str, list[str]]:
    """Moodle XML (Question bank > Import > Moodle XML); the ids of the questions it cannot hold (order)."""
    from xml.sax.saxutils import escape

    def text(value: str) -> str:
        return f"<text>{escape(str(value))}</text>"

    out, skipped = ['<?xml version="1.0" encoding="UTF-8"?>', "<quiz>"], []
    if title:
        out.append(f'<question type="category"><category>{text("$course$/" + title)}</category></question>')
    for q in questions:
        kind = q["kind"]
        head = f"<name>{text(q['id'])}</name><questiontext format=\"plain_text\">"
        feedback = f"<generalfeedback>{text(q.get('explanation', ''))}</generalfeedback>"
        if kind in ("mcq", "multi"):
            right = len(q["answer"])
            wrong = len(q["options"]) - right
            answers = "".join(
                f'<answer fraction="{_pct(100 / right) if i in q["answer"] else (0 if kind == "mcq" else "-" + _pct(100 / max(1, wrong)))}">'
                f"{text(o)}</answer>" for i, o in enumerate(q["options"]))
            single = "true" if kind == "mcq" else "false"
            out.append(f'<question type="multichoice">{head}{text(q["question"])}</questiontext>{feedback}'
                       f"<single>{single}</single><shuffleanswers>1</shuffleanswers>{answers}</question>")
        elif kind == "truefalse":
            out.append(f'<question type="truefalse">{head}{text(q["question"])}</questiontext>{feedback}'
                       f'<answer fraction="{100 if q["answer"] else 0}">{text("true")}</answer>'
                       f'<answer fraction="{0 if q["answer"] else 100}">{text("false")}</answer></question>')
        elif kind == "short":
            answers = "".join(f'<answer fraction="100">{text(a)}</answer>' for a in q["answer"])
            out.append(f'<question type="shortanswer">{head}{text(q["question"])}</questiontext>{feedback}'
                       f"<usecase>0</usecase>{answers}</question>")
        elif kind == "numeric":
            out.append(f'<question type="numerical">{head}{text(q["question"])}</questiontext>{feedback}'
                       f'<answer fraction="100">{text(f"{q["answer"]:g}")}<tolerance>{q.get("tolerance", 0):g}'
                       "</tolerance></answer></question>")
        elif kind == "cloze":
            gaps = iter(q["answer"])
            body = BLANK.sub(lambda _m: "{1:SHORTANSWER:" + "~".join(
                "=" + a.replace("}", "\\}").replace("~", "\\~") for a in next(gaps)) + "}", q["question"])
            out.append(f'<question type="cloze">{head}{text(body)}</questiontext>{feedback}</question>')
        else:
            skipped.append(q["id"])
    out.append("</quiz>")
    return "\n".join(out), skipped
