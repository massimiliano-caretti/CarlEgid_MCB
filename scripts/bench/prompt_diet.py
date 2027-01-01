"""
Prompt diet: what a coding run's PROMPT is made of, by section, per model call; what agent.prompt_diet
(engine/coding/assist/prompt_diet.py) would cut on the recorded requests; and whether the cut keeps the cached prefix.

Reads recorded runs only (no model call, no network):

  CarlEgid   <run>/v2/<task>/traces/*.jsonl   one row per step call: `prompt_eval_count` (the WHOLE prompt),
             `durations_ns.prompt_eval_duration` (the part really read), `load_duration`, `options.num_ctx`, `think`,
             `shared_prefix` + `messages` (the request as a diff of the previous one), `tools` (when they changed)
  OpenHands  <work>/proxy.jsonl + proxy_bodies.jsonl   one row per request (`prompt_tokens`) and its messages

Sections of a request:
  system        the system message without its method sections
  method        the method sections of the system message (## Working method, ## Coding mode, ## Examples of correct
                tool use) and the step notes before the first step (requirements, editing tip, protocol, failing
                test, localization, test-first notes)
  tool schemas  the tool definitions (never cut: tests/support/schema_tokens_baseline.json)
  request       the user's message with the turn's context (time, project map, environment)
  history       the model's own messages (text and tool calls)
  tool results  what the tools returned
  notes         the user-role notes after the first step (debugging stages, recitation, step back, tests, review)

Tokens: a least-squares fit of the whole prompt (`prompt_eval_count`) on the characters of each kind of text (prose,
tool schemas, tool results, model text, tool-call arguments) plus a fixed cost per message and per tool call; every
call's estimate is then scaled to its measured count. Prompt-reading speed: seconds = A + new tokens / V, fitted on
the clean calls (no reload, no render break: the rule of scripts/bench/prefix_reuse.py, Ollama's qwen3.5 renderer draws
think blocks on the assistant messages after the last user message only when the current request thinks).

Replay (--replay, CarlEgid): every request's messages put through the diet from scratch (prompt_diet.coding_system,
diet_note with the tool results of the same step, the step back's attempts already listed counted instead, pytest's own
frames out of the pre-fetched failure). Reported: tokens per call before / after by section, the prompt-reading seconds
saved per task (each cut token is read once, plus once more at every reload of the whole prompt), and the PREFIX CHECK:
every request must still extend the previous one byte for byte, and the render breaks must not change.

Usage:
  python scripts/bench/prompt_diet.py --carlegid <run> [<run> ...] [--openhands <work>] [--plan ca0-rematch]
                                      [--tasks 06,11] [--replay] [--json]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.coding.assist import prompt_diet as diet  # noqa: E402

LOAD_S = 0.25
SECTIONS = ("system", "method", "tool schemas", "request", "history", "tool results", "notes")
KINDS = ("prose", "tools", "toolres", "asst", "args", "overhead")
METHOD_HEADINGS = ("## Working method", "## Sandbox", "## Coding mode", "## Examples of correct tool use")
TRIED = "What you tried in this turn and how it ended:\n"
EARLIER = re.compile(r"^- \.\.\. (\d+) earlier attempts")
FAILURE_BLOCK = re.compile(r"(### Failure\n```\n)(.*?)(\n```)", re.DOTALL)
ROOT_LINE = re.compile(r"^- Project root: (\S+)", re.MULTILINE)


@dataclass
class Call:
    task: str
    index: int
    think: bool | None
    prompt: int
    prompt_s: float = 0.0
    load_s: float = 0.0
    num_ctx: int = 0
    messages: list[dict] = field(default_factory=list)
    tools: list = field(default_factory=list)
    shared: int = 0
    extends: bool = True
    cause: str = "clean"


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in content)
    return "" if content is None else str(content)


def plan_tasks(plan: str) -> set[str] | None:
    """The tuning tasks of a plan: the first look of its task_order (ca0-rematch: the night trial's 12)."""
    if not plan:
        return None
    import yaml

    data = yaml.safe_load((ROOT / "eval" / "plans" / f"{plan}.yaml").read_text(encoding="utf-8"))
    order = list((data.get("stopping") or {}).get("task_order") or [])
    first = ((data.get("stopping") or {}).get("looks") or [len(order)])[0]
    return {name.split("_")[0] for name in order[:first]}


def _wanted(task: str, tasks: set[str] | None) -> bool:
    return tasks is None or task.split("/")[-1].split("_")[0] in tasks


def carlegid_calls(runs: list[Path], tasks: set[str] | None = None) -> list[Call]:
    calls: list[Call] = []
    for run in runs:
        for path in sorted(Path(run).glob("v2/*/traces/*.jsonl")):
            if not _wanted(path.parts[-3], tasks):
                continue
            messages: list[dict] = []
            tools: list = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                row = json.loads(line)
                if row.get("type") != "call":
                    continue
                shared = int(row.get("shared_prefix") or 0)
                new = row.get("messages") or []
                new = json.loads(new) if isinstance(new, str) else new
                changed = row.get("tools")
                extends = shared == len(messages) and changed is None
                messages = messages[:shared] + list(new)
                if changed is not None:
                    tools = json.loads(changed) if isinstance(changed, str) else changed
                if not row.get("prompt_eval_count"):
                    continue                              # a call cut short: nothing measured
                durations = row.get("durations_ns") or {}
                calls.append(Call(f"v2/{path.parts[-3]}", int(row.get("call") or 0), row.get("think"),
                                  int(row["prompt_eval_count"]), (durations.get("prompt_eval_duration") or 0) / 1e9,
                                  (durations.get("load_duration") or 0) / 1e9,
                                  int((row.get("options") or {}).get("num_ctx") or 0), list(messages), tools, shared,
                                  extends))
    return calls


def openhands_calls(work: Path, tasks: set[str] | None = None) -> list[Call]:
    def rows_of(name: str) -> list[dict]:
        return [json.loads(line) for line in (Path(work) / name).read_text(encoding="utf-8").splitlines() if line]
    calls, messages, tools, counters = [], [], [], {}
    for row, body in zip(rows_of("proxy.jsonl"), rows_of("proxy_bodies.jsonl")):
        messages = messages[:int(body.get("messages_from") or 0)] + list(body.get("messages") or [])
        tools = body.get("tools") if body.get("tools") is not None else tools
        task = str(row.get("task") or "")
        if "prompt_tokens" not in row or not _wanted(task, tasks):
            continue
        counters[task] = counters.get(task, 0) + 1
        calls.append(Call(task, counters[task], row.get("think"), int(row["prompt_tokens"]),
                          float(row.get("prompt_s") or 0), float(row.get("load_s") or 0), int(row.get("num_ctx") or 0),
                          list(messages), list(tools or [])))
    return calls


# --------------------------------------------------------------------------- #
# Sections and tokens
# --------------------------------------------------------------------------- #

def split_system(text: str) -> tuple[str, str]:
    """(the system message without its method sections, the method sections)."""
    blocks = re.split(r"\n\n(?=## )", text)
    method = [b for b in blocks if b.startswith(METHOD_HEADINGS)]
    return "\n\n".join(b for b in blocks if not b.startswith(METHOD_HEADINGS)), "\n\n".join(method)


def _arguments(call: dict) -> dict:
    function = call.get("function", call) if isinstance(call, dict) else {}
    args = function.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {"text": args}
    return args if isinstance(args, dict) else {}


def _tool_calls(message: dict) -> list:
    calls = message.get("tool_calls") or []
    if isinstance(calls, str):                            # OpenHands' bodies keep them as a printed list
        try:
            import ast
            calls = ast.literal_eval(calls)
        except (ValueError, SyntaxError):
            calls = []
    return calls if isinstance(calls, list) else []


def parts_of(messages: list[dict], tools: list) -> list[tuple[str, str, float]]:
    """(section, kind, characters) of every piece of a request; 'overhead' pieces count messages and tool calls."""
    parts = [("tool schemas", "tools", float(len(json.dumps(tools, ensure_ascii=False)))) if tools else None]
    first_user, after_first_step = True, False
    for message in messages:
        role, text = message.get("role"), text_of(message.get("content"))
        if role == "system":
            plain, method = split_system(text)
            parts += [("system", "prose", float(len(plain))), ("method", "prose", float(len(method))),
                      ("system", "overhead", 1.0)]
            continue
        if role == "assistant":
            after_first_step = True
            calls = _tool_calls(message)
            args = sum(len(k) + len(v if isinstance(v, str) else json.dumps(v)) for c in calls
                       for k, v in _arguments(c).items())
            parts += [("history", "asst", float(len(text))), ("history", "args", float(args)),
                      ("history", "overhead", 1.0 + len(calls))]
            continue
        if role == "tool":
            parts += [("tool results", "toolres", float(len(text))), ("tool results", "overhead", 1.0)]
            continue
        section = "notes" if after_first_step else "request" if first_user else "method"
        first_user = False
        parts += [(section, "prose", float(len(text))), (section, "overhead", 1.0)]
    return [p for p in parts if p]


def features(parts) -> list[float]:
    totals = dict.fromkeys(KINDS, 0.0)
    for _, kind, value in parts:
        totals[kind] += value
    return [totals[k] for k in KINDS]


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Gaussian elimination with partial pivoting (the normal equations of the fit)."""
    n = len(vector)
    rows = [row[:] + [value] for row, value in zip(matrix, vector)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        if abs(rows[col][col]) < 1e-12:
            continue
        for r in range(n):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                rows[r] = [a - factor * b for a, b in zip(rows[r], rows[col])]
    return [rows[i][n] / rows[i][i] if abs(rows[i][i]) > 1e-12 else 0.0 for i in range(n)]


def fit_rates(calls: list[Call]) -> tuple[dict[str, float], float]:
    """Tokens per character of each kind (and per message / tool call) from the whole prompts; (rates, R^2)."""
    xs = [features(parts_of(c.messages, c.tools)) for c in calls]
    ys = [float(c.prompt) for c in calls]
    k = len(KINDS)
    xtx = [[sum(x[i] * x[j] for x in xs) for j in range(k)] for i in range(k)]
    xty = [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(k)]
    beta = _solve(xtx, xty)
    predicted = [sum(b * v for b, v in zip(beta, x)) for x in xs]
    mean = sum(ys) / len(ys) if ys else 0.0
    total = sum((y - mean) ** 2 for y in ys) or 1.0
    r2 = 1 - sum((y - p) ** 2 for y, p in zip(ys, predicted)) / total
    return dict(zip(KINDS, beta)), r2


def section_tokens(call: Call, rates: dict[str, float], messages: list[dict] | None = None,
                   scale: float | None = None) -> dict[str, float]:
    """section -> tokens of a request, scaled to the measured prompt (or by `scale`, for a dieted copy)."""
    raw: dict[str, float] = dict.fromkeys(SECTIONS, 0.0)
    for section, kind, value in parts_of(call.messages if messages is None else messages, call.tools):
        raw[section] += value * rates.get(kind, 0.0)
    total = sum(raw.values()) or 1.0
    factor = call.prompt / total if scale is None else scale
    return {s: v * factor for s, v in raw.items()}


# --------------------------------------------------------------------------- #
# Prompt reading: the clean-call speed (prefix_reuse.py's render-break rule)
# --------------------------------------------------------------------------- #

def _last_user(roles: list[str]) -> int:
    return max((i for i, role in enumerate(roles) if role == "user"), default=-1)


def render_break(previous: Call, current: Call, prev_roles: list[str], roles: list[str]) -> bool:
    """An assistant message of the previous request drawn differently now (a think block added or removed)."""
    def block(r, think, i):
        return think is True and i > _last_user(r)
    return any(role == "assistant" and i < len(roles) and block(prev_roles, previous.think, i) != block(roles, current.think, i)
               for i, role in enumerate(prev_roles))


def classify(calls: list[Call]) -> tuple[float, float, int]:
    """Each call's cause (first / reload / render / messages / clean); the speed fit (A, V) on the clean calls; the
    number of render breaks."""
    points, breaks, previous = [], 0, None
    for call in calls:
        if previous is None or previous.task != call.task:
            call.cause, previous = "first", call
            continue
        roles, prev_roles = [m.get("role") for m in call.messages], [m.get("role") for m in previous.messages]
        if call.load_s >= LOAD_S or (previous.num_ctx and call.num_ctx != previous.num_ctx):
            call.cause = "reload"
        elif render_break(previous, call, prev_roles, roles):
            call.cause, breaks = "render", breaks + 1
        elif not call.extends:
            call.cause = "messages"
        else:
            points.append((call.prompt - previous.prompt, call.prompt_s))
        previous = call
    return (*fit_speed(points), breaks)


def fit_speed(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Least squares seconds = A + tokens / V (A >= 0). Returns (A, V)."""
    if len(points) < 2:
        return 0.0, 1500.0
    n = len(points)
    mx, my = sum(p[0] for p in points) / n, sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    slope = sum((p[0] - mx) * (p[1] - my) for p in points) / sxx if sxx else 0.0
    return (max(0.0, my - slope * mx), 1.0 / slope) if slope > 0 else (0.0, 1500.0)


# --------------------------------------------------------------------------- #
# The diet replayed on a request
# --------------------------------------------------------------------------- #

def project_root(messages: list[dict]) -> str:
    system = next((text_of(m.get("content")) for m in messages if m.get("role") == "system"), "")
    match = ROOT_LINE.search(system)
    return match.group(1) if match else ""


def attempt_lines(note: str) -> list[str]:
    if TRIED not in note:
        return []
    block = note.split(TRIED, 1)[1].split("\nBefore acting again", 1)[0]
    return [line for line in block.splitlines() if line.startswith("- ")]


def step_back_since(note: str, previous: list[str]) -> str:
    """The step back with the attempts the previous one listed counted instead (the text form of
    AttemptsLog.attempts_since_note: the overlap is the longest tail of the previous list that starts this one)."""
    current = attempt_lines(note)
    if not previous or not current:
        return note
    hidden = int(EARLIER.match(current[0]).group(1)) if EARLIER.match(current[0]) else 0
    cur = [line for line in current if not EARLIER.match(line)]
    prev = [line for line in previous if not EARLIER.match(line)]
    listed = next((k for k in range(min(len(cur), len(prev)), 0, -1) if cur[:k] == prev[-k:]), 0)
    if not listed:
        return note
    lines = [f"- ... {hidden + listed} earlier attempts (the last {listed} of them listed in the previous step back)"]
    lines += cur[listed:] or ["- nothing new since the previous step back"]
    return note.replace("\n".join(current), "\n".join(lines), 1)


def diet_messages(messages: list[dict]) -> tuple[list[dict], dict[str, float]]:
    """A whole request put through the diet from scratch (causal: a message depends only on the ones before it), and
    the characters cut by each kind of cut."""
    root, out, step, previous_tried = project_root(messages), [], [], []
    cuts: dict[str, float] = {}
    after_first_step = False

    def cut(kind: str, before: str, after: str) -> str:
        if after != before:
            cuts[kind] = cuts.get(kind, 0.0) + len(before) - len(after)
        return after

    for message in messages:
        role, text = message.get("role"), text_of(message.get("content"))
        new = text
        if role == "system":
            new = cut("system: general method", text, diet.coding_system(text))
        elif role == "assistant":
            after_first_step, step = True, []
        elif role == "tool":
            step.append((str(message.get("tool_name") or message.get("name") or "tool"), text))
        elif role == "user" and (after_first_step or out and any(m.get("role") == "user" for m in out)):
            if TRIED in new:
                lines = attempt_lines(new)
                new = cut("notes: step back", new, step_back_since(new, previous_tried))
                previous_tried = lines
            if FAILURE_BLOCK.search(new):
                new = cut("method: pytest frames", new, FAILURE_BLOCK.sub(
                    lambda m: m.group(1) + diet.drop_pytest_noise(m.group(2)) + m.group(3), new))
            new = cut("notes: quoted tool result", new, diet.requoted(new, step))
            new = cut("notes: project root", new, diet.relative_paths(new, root))
        out.append({**message, "content": new} if new != text else message)
    return out, cuts


def replay(calls: list[Call], rates: dict[str, float], speed: float) -> dict:
    """Per task: tokens per call before / after by section, prompt-reading seconds saved, cuts; the prefix check.
    Reading saved: a cut token is read once, when its message is first sent; a reload reads the whole prompt again."""
    tasks: dict[str, dict] = {}
    previous: tuple[Call, list[dict], float] | None = None
    check = dict.fromkeys(("pairs", "extends_before", "extends_after", "render_breaks_before", "render_breaks_after"), 0)
    for call in calls:
        dieted, cuts = diet_messages(call.messages)
        scale = call.prompt / (sum(section_tokens(call, rates, scale=1.0).values()) or 1.0)
        before, after = section_tokens(call, rates), section_tokens(call, rates, dieted, scale)
        row = tasks.setdefault(call.task, {"calls": 0, "before": dict.fromkeys(SECTIONS, 0.0),
                                           "after": dict.fromkeys(SECTIONS, 0.0), "read_saved": 0.0, "cuts": {}})
        row["calls"] += 1
        for s in SECTIONS:
            row["before"][s] += before[s]
            row["after"][s] += after[s]
        saved = sum(before.values()) - sum(after.values())
        new_saved = saved
        if previous is not None and previous[0].task == call.task:
            prev_call, prev_dieted, prev_saved = previous
            if call.cause != "reload":
                new_saved = saved - prev_saved
            check["pairs"] += 1
            n = min(call.shared, len(prev_call.messages))   # a call cut short in between: compared with the one before
            check["extends_before"] += call.extends and call.messages[:n] == prev_call.messages[:n] == prev_call.messages
            check["extends_after"] += call.extends and dieted[:n] == prev_dieted[:n] == prev_dieted
            roles = [m.get("role") for m in call.messages]
            check["render_breaks_before"] += render_break(prev_call, call, [m.get("role") for m in prev_call.messages],
                                                          roles)
            check["render_breaks_after"] += render_break(prev_call, call, [m.get("role") for m in prev_dieted],
                                                         [m.get("role") for m in dieted])
        row["read_saved"] += max(0.0, new_saved) / speed
        row["cuts"] = cuts                                # the last request of the task carries every cut
        previous = (call, dieted, saved)
    return {"tasks": tasks, "prefix": check}


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #

EDIT_NAMES = ("edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch")


def waste(calls: list[Call], rates: dict[str, float]) -> dict:
    """What the prompt already had, on the last request of each task: lines (16+ characters) sent again although the
    same line was earlier in the request, by section; and read_file results of a file the turn changed later (stale,
    kept in the history: removing them would rewrite the cached prefix), in tokens per call."""
    last: dict[str, Call] = {c.task: c for c in calls}
    repeated, stale_chars = dict.fromkeys(SECTIONS, 0.0), 0.0
    rate = {"tool results": rates["toolres"], "history": rates["asst"]}
    for call in last.values():
        seen: set[str] = set()
        sections = [s for s, kind, _ in parts_of(call.messages, []) if kind == "overhead"]
        for section, message in zip(sections, call.messages):
            for line in text_of(message.get("content")).splitlines():
                key = line.strip()
                if len(key) >= 16 and key in seen:
                    repeated[section] += (len(line) + 1) * rate.get(section, rates["prose"])
                seen.add(key)
    for call in calls:                                    # per call: stale reads present in its request
        pending: list[tuple[str, str]] = []
        reads: list[list] = []                            # [path, characters, changed later]
        for message in call.messages:
            if message.get("role") == "assistant":
                pending = [(str(_tool_function(c).get("name") or ""), str(_arguments(c).get("path") or ""))
                           for c in _tool_calls(message)]
                for name, path in pending:
                    for read in reads:
                        read[2] = read[2] or (name in EDIT_NAMES and bool(path) and read[0] == path)
            elif message.get("role") == "tool" and pending:
                name, path = pending.pop(0)
                if name == "read_file" and path:
                    reads.append([path, len(text_of(message.get("content"))), False])
        stale_chars += sum(size for _, size, changed in reads if changed)
    tasks = len(last) or 1
    return {"repeated_per_task": {s: v / tasks for s, v in repeated.items()},
            "stale_read_tokens_per_call": stale_chars * rates["toolres"] / (len(calls) or 1)}


def _tool_function(call) -> dict:
    return call.get("function", call) if isinstance(call, dict) else {}


def first_seen(calls: list[Call], rates: dict[str, float]) -> dict[str, float]:
    """section -> tokens sent for the first time (what the backend reads if the previous prompt was cached)."""
    out = dict.fromkeys(SECTIONS, 0.0)
    previous = None
    for call in calls:
        tokens = section_tokens(call, rates)
        if previous is None or previous[0].task != call.task or call.cause == "reload":
            for s in SECTIONS:
                out[s] += tokens[s]
        else:
            for s in SECTIONS:
                out[s] += max(0.0, tokens[s] - previous[1][s])
        previous = (call, tokens)
    return out


def section_table(title: str, calls: list[Call], rates: dict[str, float], speed: float) -> str:
    n, tasks = len(calls) or 1, len({c.task for c in calls}) or 1
    per_call = dict.fromkeys(SECTIONS, 0.0)
    for call in calls:
        for s, v in section_tokens(call, rates).items():
            per_call[s] += v / n
    seen = first_seen(calls, rates)
    total = sum(per_call.values()) or 1.0
    lines = [f"### {title}", "", "| section | tokens per call | share | read (first sent) per task | reading s per task |",
             "|---|---:|---:|---:|---:|"]
    for s in SECTIONS:
        lines.append(f"| {s} | {per_call[s]:,.0f} | {100 * per_call[s] / total:.0f}% | {seen[s] / tasks:,.0f} | "
                     f"{seen[s] / tasks / speed:.1f} |")
    lines.append(f"| **total** | {total:,.0f} | 100% | {sum(seen.values()) / tasks:,.0f} | "
                 f"{sum(seen.values()) / tasks / speed:.1f} |")
    return "\n".join(lines)


def replay_tables(report: dict, rates: dict[str, float]) -> str:
    tasks = report["tasks"]
    calls = sum(t["calls"] for t in tasks.values()) or 1
    lines = ["### Replay of agent.prompt_diet: tokens per call by section", "",
             "| section | before | after | cut per call |", "|---|---:|---:|---:|"]
    for s in SECTIONS:
        b = sum(t["before"][s] for t in tasks.values()) / calls
        a = sum(t["after"][s] for t in tasks.values()) / calls
        lines.append(f"| {s} | {b:,.0f} | {a:,.0f} | {b - a:,.0f} |")
    b = sum(sum(t["before"].values()) for t in tasks.values()) / calls
    a = sum(sum(t["after"].values()) for t in tasks.values()) / calls
    lines += [f"| **total** | {b:,.0f} | {a:,.0f} | {b - a:,.0f} ({100 * (b - a) / (b or 1):.1f}%) |", "",
              "### Replay per task", "", "| task | calls | tokens per call before | after | reading s saved | cuts (characters) |",
              "|---|---:|---:|---:|---:|---|"]
    for task, t in tasks.items():
        cut_text = ", ".join(f"{k} {v:,.0f}" for k, v in sorted(t["cuts"].items())) or "-"
        lines.append(f"| {task} | {t['calls']} | {sum(t['before'].values()) / t['calls']:,.0f} | "
                     f"{sum(t['after'].values()) / t['calls']:,.0f} | {t['read_saved']:.2f} | {cut_text} |")
    saved = sum(t["read_saved"] for t in tasks.values())
    lines.append(f"| **per task** | {calls / max(1, len(tasks)):.1f} | {b:,.0f} | {a:,.0f} | "
                 f"{saved / max(1, len(tasks)):.2f} | |")
    kinds: dict[str, float] = {}
    for t in tasks.values():
        for k, v in t["cuts"].items():
            kinds[k] = kinds.get(k, 0.0) + v
    lines += ["", "### Cuts (characters in the last request of each task, all tasks)", "", "| cut | characters |",
              "|---|---:|"] + [f"| {k} | {v:,.0f} |" for k, v in sorted(kinds.items(), key=lambda kv: -kv[1])]
    p = report["prefix"]
    lines += ["", "### Prefix check", "",
              f"- requests that extend the previous one byte for byte: before {p['extends_before']}/{p['pairs']}, "
              f"after {p['extends_after']}/{p['pairs']}",
              f"- render breaks (think blocks redrawn): before {p['render_breaks_before']}, "
              f"after {p['render_breaks_after']}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--carlegid", nargs="*", default=[], type=Path, help="bench run folders (CarlEgid arm)")
    parser.add_argument("--openhands", type=Path, help="the campaign's work folder (proxy.jsonl, proxy_bodies.jsonl)")
    parser.add_argument("--plan", default="", help="read only the plan's tuning tasks (e.g. ca0-rematch)")
    parser.add_argument("--tasks", default="", help="task numbers, comma separated (e.g. 06,11); default all")
    parser.add_argument("--replay", action="store_true", help="the replay of agent.prompt_diet and the prefix check")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    tasks = {t.strip() for t in args.tasks.split(",") if t.strip()} or plan_tasks(args.plan)
    carlegid = carlegid_calls(args.carlegid, tasks)
    rates, r2 = fit_rates(carlegid)
    a, speed, breaks = classify(carlegid)
    report: dict = {"rates": rates, "r2": r2, "speed": {"A": a, "V": speed}, "render_breaks": breaks,
                    "carlegid": {"calls": len(carlegid), "tasks": len({c.task for c in carlegid})}}
    arms = {"carlegid": carlegid}
    if args.openhands:
        arms["openhands"] = openhands_calls(args.openhands, tasks)
        classify(arms["openhands"])
    if args.replay:
        report["replay"] = replay(carlegid, rates, speed)
    report["waste"] = waste(carlegid, rates)
    if args.json:
        report["sections"] = {arm: {s: sum(section_tokens(c, rates)[s] for c in calls) / max(1, len(calls))
                                    for s in SECTIONS} for arm, calls in arms.items()}
        json.dump(report, sys.stdout, indent=1, default=str)
        print()
        return 0
    print(f"Token fit (R^2 {r2:.4f}): " + ", ".join(f"{k} {v:.3f}" for k, v in rates.items()))
    print(f"Prompt reading on the clean calls: {a:.2f} s + tokens / {speed:,.0f} per s; render breaks {breaks}\n")
    for arm, calls in arms.items():
        print(section_table(f"{arm}: {len(calls)} calls, {len({c.task for c in calls})} tasks"
                            + (" (CarlEgid's token fit)" if arm != "carlegid" else ""), calls, rates, speed))
        print()
    found = waste(carlegid, rates)
    print("### Already in the prompt (CarlEgid, the last request of each task)\n\n| section | repeated lines, tokens "
          "per task |\n|---|---:|\n" + "\n".join(f"| {s} | {v:,.0f} |" for s, v in found["repeated_per_task"].items()))
    print(f"\nStale read_file results (the file changed later in the turn): {found['stale_read_tokens_per_call']:,.0f} "
          "tokens per call, not cut (they sit in the cached history)\n")
    if args.replay:
        print(replay_tables(report["replay"], rates))
    return 0


if __name__ == "__main__":
    sys.exit(main())
