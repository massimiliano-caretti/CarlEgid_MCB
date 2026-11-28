"""
Compact text of a runtime trace (the JSON written by py_tracer.py / js_hook.js) within a character budget.

One section per function call, one line per block exit:

    [2] window_sum(values=list(len=10)[0, 1, 2, 3, …, 8, 9], size=3)  durations.py:16
        L17: sums=[]
        L18 for (it=1): start=0
        L19 (loop L18 it=1): sums=[3]
        … loop L18: iterations 3-5 collapsed (6 block exits)
        L18 for → done (7 iterations)
        → return list(len=7)[3, 6, 9, 12, …, 18, 21]

Over the budget, the calls that raised and the focused functions are kept first; the others are listed by count.
"""

from __future__ import annotations

from dataclasses import dataclass, field

MIN_CALL_CHARS = 240


@dataclass
class RenderedTrace:
    text: str
    full_text: str
    calls_shown: int
    calls_total: int
    failed: bool
    outcome: str
    omitted: list[str] = field(default_factory=list)


def _values(changes: dict, limit: int = 8) -> str:
    items = list((changes or {}).items())
    text = " ".join(f"{name}={value}" for name, value in items[:limit])
    return text + (f" (+{len(items) - limit} more)" if len(items) > limit else "")


def _one_line(text: str, limit: int = 200) -> str:
    flat = " | ".join(part.strip() for part in str(text or "").splitlines() if part.strip())
    return flat if len(flat) <= limit else flat[:limit - 1] + "…"


def _span(entry: dict) -> str:
    start, end = entry.get("s"), entry.get("e")
    return f"L{start}" if start == end or end is None else f"L{start}-{end}"


def entry_line(entry: dict) -> str:
    kind = entry.get("k")
    if kind == "skip":
        span = f"iteration {entry.get('from')}" if entry.get("from") == entry.get("to") else \
            f"iterations {entry.get('from')}-{entry.get('to')}"
        return f"… loop L{entry.get('loop')}: {span} collapsed ({entry.get('n')} block exits)"
    if kind == "exc":
        line = f"L{entry.get('line')} raises {entry.get('type')}: {_one_line(entry.get('msg'), 160)}"
        if entry.get("locals"):
            line += f" | locals: {_values(entry['locals'], 10)}"
        return line
    if kind == "call":                                        # JavaScript: nested call summary
        return f"call {entry.get('func')}"
    head = entry.get("head")
    loops = entry.get("lp") or []
    text = _span(entry)
    if head:
        text += f" {head}"
        if head in ("for", "while") and loops and loops[-1][0] == entry.get("s"):
            text += f" (it={loops[-1][1]})"
            loops = loops[:-1]
    if loops:
        text += f" (loop L{loops[-1][0]} it={loops[-1][1]})"
    if entry.get("br"):
        text += f" → {entry['br']}"
    if entry.get("ch"):
        text += f": {_values(entry['ch'])}"
    return text


def call_lines(call: dict) -> list[str]:
    indent = "  " * min(int(call.get("depth") or 0), 3)
    arguments = ", ".join(f"{k}={v}" for k, v in (call.get("args") or {}).items()) if isinstance(call.get("args"), dict) \
        else ", ".join(call.get("args") or [])
    if len(arguments) > 220:
        arguments = arguments[:219] + "…"
    resumed = " (resumed)" if call.get("resumed") else ""
    where = f"{call.get('file')}:{call.get('line')}" if call.get("line") else str(call.get("file") or "")
    title = f"{indent}[{call.get('id')}] {call.get('func')}({arguments}){resumed}  {where}"
    if (call.get("n") or 1) > 1:
        title += f"  (call #{call['n']})"
    lines = [title]
    body = indent + "    "
    if call.get("note"):
        lines.append(body + call["note"])
    for entry in call.get("entries") or []:
        lines.append(body + entry_line(entry))
    if call.get("raised"):
        raised = call["raised"]
        at = f" (at L{raised.get('line')})" if raised.get("line") else ""
        lines.append(body + f"→ raised {raised.get('type')}: {_one_line(raised.get('msg'), 160)}{at}")
        if raised.get("stack"):
            lines.append(body + f"  at {_one_line(raised['stack'], 200)}")
    elif call.get("incomplete"):
        lines.append(body + "→ (still running when the trace stopped)")
    elif "yield" in call:
        lines.append(body + f"→ yield {call['yield']}")
    elif "return" in call:
        lines.append(body + f"→ return {call['return']}")
    if call.get("resolved") is not None:
        lines.append(body + f"→ resolved {call['resolved']}")
    if call.get("rejected") is not None:
        lines.append(body + f"→ rejected {_one_line(call['rejected'], 160)}")
    return lines


def _trim_call(lines: list[str], budget: int) -> list[str]:
    """Head and tail of a call's lines within budget characters."""
    if sum(len(line) + 1 for line in lines) <= budget:
        return lines
    head, tail, used = [lines[0]], [], len(lines[0]) + 1
    left, right = 1, len(lines) - 1
    turn = 0
    while left <= right:
        candidate = lines[left] if turn % 2 == 0 else lines[right]
        if used + len(candidate) + 1 > budget - 40:
            break
        used += len(candidate) + 1
        if turn % 2 == 0:
            head.append(candidate)
            left += 1
        else:
            tail.insert(0, candidate)
            right -= 1
        turn += 1
    omitted = right - left + 1
    indent = lines[0][:len(lines[0]) - len(lines[0].lstrip())] + "    "
    return head + ([f"{indent}… {omitted} lines omitted …"] if omitted > 0 else []) + tail


def outcome_text(data: dict, output_tail: str = "") -> tuple[str, bool]:
    """'Outcome: …' line(s) and whether the target failed."""
    outcome = data.get("outcome") or {}
    status = str(outcome.get("status") or "unknown")
    kind = outcome.get("kind") or ""
    failed = status in ("FAILED", "raised", "error", "timeout")
    if status == "returned":
        text = f"returned {outcome.get('value')}"
    elif status == "raised":
        text = f"FAILED: raised {outcome.get('exception')}"
    elif status == "timeout":
        text = "FAILED: time limit reached (partial trace)"
    elif kind in ("pytest", "node_test"):
        code = outcome.get("exit_code")
        text = "tests passed" if status == "passed" else (
            f"tests FAILED (exit code {code})" if status == "FAILED" else f"error: the test run did not complete (exit code {code})")
    else:
        code = outcome.get("exit_code")
        text = f"exit code {code}" + (" (FAILED)" if failed and code else "")
    details = []
    if failed and output_tail:
        for line in output_tail.splitlines():
            stripped = line.strip()
            if stripped.startswith(("E ", "FAILED ", "ERROR ")) or stripped.startswith(("AssertionError", "not ok ")):
                details.append(_one_line(stripped, 200))
            if len(details) >= 4:
                break
    return "Outcome: " + text + ("".join(f"\n  {d}" for d in details)), failed


def render_trace(data: dict, *, max_chars: int, focus_functions: list[str] | None = None, output_tail: str = "",
                 precision_note: str = "", full_path: str = "") -> RenderedTrace:
    calls = list(data.get("calls") or [])
    focus = set(focus_functions or [])
    backend = data.get("backend") or "?"
    granularity = precision_note or "block granularity: values are the locals that changed in each block " \
                                    "(blocks = line ranges between branches and loop heads)"
    header = [f"Runtime trace of {data.get('target') or '?'} — {data.get('runtime') or 'Python ' + str(data.get('python') or '?')}"
              f" via {backend}; {granularity}."]
    outcome, failed = outcome_text(data, output_tail)
    header.append(outcome)
    footer: list[str] = []
    dropped = data.get("dropped_calls") or {}
    if dropped:
        listed = ", ".join(f"{name} ×{count}" for name, count in list(dropped.items())[:6])
        footer.append(f"Calls not detailed (only the first calls of each function are): {listed}"
                      + (f" (+{len(dropped) - 6} functions)" if len(dropped) > 6 else ""))
    if data.get("stopped"):
        footer.append(f"Trace stopped early: {data['stopped']} (raise max_events or narrow focus).")
    if not calls:
        footer.append("No call of the focused project code was recorded: check the focus (function names / files) "
                      "and that the target reaches that code.")
    rendered = {call["id"]: call_lines(call) for call in calls}
    full_text = "\n".join(header + [line for call in calls for line in rendered[call["id"]]] + footer)

    def priority(call: dict) -> tuple:
        name = str(call.get("func") or "").rsplit(".", 1)[-1]
        return (0 if call.get("raised") else 1, 0 if (name in focus or call.get("func") in focus) else 1,
                0 if not str(call.get("file") or "").split("/")[-1].startswith("test") else 1, call["id"])

    budget = max_chars - sum(len(line) + 1 for line in header + footer) - 120
    chosen: dict[int, list[str]] = {}
    for call in sorted(calls, key=priority):
        lines = rendered[call["id"]]
        size = sum(len(line) + 1 for line in lines)
        if size <= budget:
            chosen[call["id"]] = lines
            budget -= size
        elif budget >= MIN_CALL_CHARS:
            chosen[call["id"]] = _trim_call(lines, budget)
            budget -= sum(len(line) + 1 for line in chosen[call["id"]])
        else:
            break
    omitted = [f"{c.get('func')}" for c in calls if c["id"] not in chosen]
    body = [line for call in calls if call["id"] in chosen for line in chosen[call["id"]]]
    tail = list(footer)
    if omitted:
        names: dict[str, int] = {}
        for name in omitted:
            names[name] = names.get(name, 0) + 1
        tail.insert(0, f"Not shown (output budget): {len(omitted)} calls — "
                    + ", ".join(f"{n} ×{c}" for n, c in list(names.items())[:8]))
    if full_path and (omitted or any(len(chosen[i]) < len(rendered[i]) for i in chosen)):
        tail.append(f"Full trace: {full_path} (read_file it for the omitted parts).")
    text = "\n".join(header + body + tail)
    if len(text) > max_chars:
        text = text[:max_chars - 1] + "…"
    return RenderedTrace(text, full_text, len(chosen), len(calls), failed, header[1], omitted)
