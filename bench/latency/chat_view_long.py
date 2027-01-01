"""
How fast a long chat opens in the browser (PERF-7): headless Chromium opens a SYNTHETIC conversation of N messages
(prose, long answers with headings, lists and tables, code blocks in several languages, tool calls that draw code views
and diffs, their results, several days) in a throwaway CarlEgid (tests/interface/smoke_app.py: the export tree copied,
its own empty data, the fake Ollama, the engine offline) on the staging ports 8783-8785. The conversation is served by
the browser route in place of the engine's reply, so no chat is read or written.

Measured from the moment the chat is opened (location.hash), inside the page (no polling delay):
  first_view_ms   the first frame that shows turns, laid out (requestAnimationFrame + a forced layout)
  draw_ms         the whole chat in the page (every user turn), laid out
  settled_ms      and every code block coloured (an older turn's colours follow its text)
  long tasks      the main thread's tasks > 50 ms until then: count, longest, total (the page does not answer)
  dom_nodes       the page's nodes after the draw and a garbage collection (Chromium's Performance.getMetrics)
  column_nodes    the nodes inside the chat column (elements, text, SVG) at the end
  anchor_moved_px how far the last turn moved on screen while the older turns arrived above it (0 = anchored)
  bottom_px       the distance of the view from the bottom at the end (a chat opens on its last message)

    python bench/latency/chat_view_long.py [--messages 120 1000 3000] [--samples 5] [--json out.json]
    python bench/latency/chat_view_long.py --messages 1000 --profile      # + the functions that take the time

--url <interface> --token <session> measures an interface already running (a staging copy) instead of starting one.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHAT_ID = "bench0perf70chat000000000000000"
TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
TURNS_PER_DAY = 12

PROSE = ("This is a test answer, long enough to take a few lines in the chat column, with some **bold**, an "
         "`inline code` span and a [link](https://example.org). ")
LONG = ("## Overview\n\n" + PROSE * 4 + "\n\n### Steps\n\n1. read the file\n2. change the function\n3. run the tests\n\n"
        + PROSE * 3 + "\n\n> A quoted note about the change.\n\n" + PROSE * 2)
TABLE = "| name | value | note |\n|---|---|---|\n" + "".join(f"| row {i} | {i * 7} | ok |\n" for i in range(6))
LISTS = "- first point\n- second point with *italics*\n  - nested point\n- third point\n\n" + TABLE
CODES = [
    "```python\ndef total(items):\n    \"\"\"Sum of the prices.\"\"\"\n    result = 0\n    for item in items:\n"
    "        result += item.price * item.quantity\n    return result\n\n\nprint(total([]))\n```",
    "```javascript\nexport function debounce(fn, wait = 100) {\n  let timer = null;\n  return (...args) => {\n"
    "    clearTimeout(timer);\n    timer = setTimeout(() => fn(...args), wait);\n  };\n}\n```",
    "```bash\nset -euo pipefail\nfor file in *.log; do\n  gzip -9 \"$file\"\ndone\necho done\n```",
]
EDIT = {"path": "src/app/service.py", "old_string": "def load(path):\n    return open(path).read()\n",
        "new_string": "def load(path):\n    with open(path, encoding=\"utf-8\") as handle:\n        return handle.read()\n"}
WRITE = {"path": "src/app/util.py", "content": "import os\n\n\ndef here():\n    return os.getcwd()\n" * 3}


def _message(seq: int, role: str, content: str, when: str, **extra) -> dict:
    return {"id": f"m{seq:06d}", "seq": seq, "conversation_id": CHAT_ID, "role": role, "content": content,
            "tool_calls": [], "attachments": [], "created_at": when, "thinking": None, "tool_call_id": None,
            "tool_name": None, "tool_ok": None, "feedback": None, "variant_group": None,
            "model": "qwen3.5:4b" if role == "assistant" else None, **extra}


def _when(turn: int) -> str:
    day, slot = divmod(turn, TURNS_PER_DAY)
    month_day = 1 + day % 28
    month = 1 + (day // 28) % 12
    return f"2026-{month:02d}-{month_day:02d}T{8 + slot:02d}:{(turn * 7) % 60:02d}:00+00:00"


def synthetic_messages(count: int) -> list[dict]:
    """`count` messages in turns: a question, sometimes tool calls (an edit drawn as a diff, a file drawn as code, a
    shell command) and their results, then the answer: short, with lists and a table, with code, or long."""
    messages: list[dict] = []
    turn = 0
    while len(messages) < count:
        when = _when(turn)
        add = lambda role, content, **extra: messages.append(_message(len(messages), role, content, when, **extra))  # noqa: E731
        add("user", f"Question {turn}: can you explain this point and fix the function?")
        if turn % 4 == 3:
            calls = [{"id": f"e{turn}", "name": "edit_file", "arguments": EDIT},
                     {"id": f"s{turn}", "name": "run_shell", "arguments": {"command": "pytest -q tests/unit"}}]
            if turn % 8 == 7:
                calls.append({"id": f"w{turn}", "name": "write_file", "arguments": WRITE})
            add("assistant", "Let me change the file and run the tests.", tool_calls=calls)
            for call in calls:
                add("tool", f"ok: {call['name']}\n" + "line of output\n" * 6, tool_call_id=call["id"],
                    tool_name=call["name"], tool_ok=True)
        kind = turn % 5
        body = {0: PROSE * 2, 1: PROSE + "\n\n" + LISTS, 2: PROSE + "\n\n" + CODES[turn % 3] + "\n\n" + PROSE,
                3: LONG + "\n\n" + CODES[(turn + 1) % 3], 4: LONG}[kind]
        add("assistant", body)
        turn += 1
    messages = messages[:count]
    while messages and messages[-1]["role"] != "assistant":      # the chat ends with an answer
        messages.pop()
    return messages


def conversation(count: int) -> dict:
    return {"id": CHAT_ID, "title": f"bench {count} messages", "messages": synthetic_messages(count), "archived": False,
            "code_folder": None, "created_at": "2026-01-01T08:00:00+00:00", "documents_only": False,
            "extra_folders": [], "hints_mode": False, "knowledge_collection": "", "model": "", "persona": "",
            "pinned": False, "plan_mode": False, "profile": "", "project_id": None, "speech_override": None,
            "temporary": False, "updated_at": "2026-01-01T08:00:00+00:00", "user_id": "", "working_memory": ""}


# Installed before the chat is opened: watches the frames, the long tasks and the last turn's place on screen
PROBE = """(users) => {
  const scroller = document.getElementById("chat-scroll"), column = document.getElementById("chat-column");
  const state = { t0: performance.now(), first: null, done: null, settled: null, long: [], moved: 0, frames: 0 };
  new PerformanceObserver((list) => { for (const e of list.getEntries()) state.long.push([e.startTime, e.duration]); })
    .observe({ type: "longtask" });
  let last = null, lastTop = null, firstFrame = 0, finish;
  performance.clearResourceTimings();
  performance.setResourceTimingBufferSize(2000);
  state.finished = new Promise((resolve) => { finish = resolve; });
  const frame = () => {
    state.frames += 1;
    if (column.querySelector(".turn")) {
      const top = (last && last.isConnected ? last : (last = column.lastElementChild)).getBoundingClientRect().bottom;
      if (state.first === null) { state.first = performance.now() - state.t0; firstFrame = state.frames; }
      // from the second frame: the first one's scroll position is set after this callback (the view's resize)
      else if (lastTop !== null && last.isConnected && state.frames > firstFrame + 1) state.moved = Math.max(state.moved, Math.abs(top - lastTop));
      lastTop = top;
      if (state.done === null && column.querySelectorAll(".turn-user").length >= users) {
        void scroller.scrollHeight;
        state.done = performance.now() - state.t0;
      }
      // settled: drawn, and no code block left to colour (an older turn's colours come after the text)
      if (state.done !== null && !column.querySelector("code[data-hl-later]")) {
        state.settled = performance.now() - state.t0;
        finish();
        return;
      }
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  window.__perf7 = state;
}"""


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


def _frame_key(frame: dict) -> str:
    url = frame.get("url", "").rsplit("/js/", 1)[-1].split("?")[0].rsplit("/", 1)[-1]
    name = frame.get("functionName") or ("(anonymous)" if url else "(native)")
    return f"{name} {url}:{frame.get('lineNumber', 0) + 1}" if url else name


def _top_functions(profile: dict, count: int = 25) -> dict:
    """Self and total (inclusive) time per function of a CDP CPU profile, the largest first."""
    nodes = {node["id"]: node for node in profile["nodes"]}
    parents = {child: node["id"] for node in profile["nodes"] for child in node.get("children", [])}
    times = profile.get("timeDeltas", [])
    own: dict[str, float] = {}
    total: dict[str, float] = {}
    for sample, delta in zip(profile.get("samples", []), times[1:] + [0]):
        key = _frame_key(nodes[sample]["callFrame"])
        own[key] = own.get(key, 0.0) + delta
        seen, node_id = set(), sample
        while node_id is not None:
            seen.add(_frame_key(nodes[node_id]["callFrame"]))
            node_id = parents.get(node_id)
        for name in seen:
            total[name] = total.get(name, 0.0) + delta

    def ranked(table: dict[str, float]) -> list[list]:
        return [[key, round(micro / 1000, 1)] for key, micro in sorted(table.items(), key=lambda item: -item[1])[:count]]
    return {"self_ms": ranked(own), "total_ms": ranked(total)}


def measure(page, cdp, base_url: str, users: int, profile: bool) -> dict:
    """One opening of the chat in a fresh page: the numbers of the module docstring (+ the profile)."""
    page.goto(base_url, wait_until="domcontentloaded")
    page.wait_for_selector("#chat-column", state="attached", timeout=30_000)
    with contextlib.suppress(Exception):                  # the start-up's own requests settled (a poll may stay)
        page.wait_for_load_state("networkidle", timeout=10_000)
    page.evaluate(PROBE, users)
    if profile:
        cdp.send("Profiler.enable")
        cdp.send("Profiler.setSamplingInterval", {"interval": 100})
        cdp.send("Profiler.start")
    page.evaluate(f"location.hash = '#/c/{CHAT_ID}'")
    page.evaluate("window.__perf7.finished.then(() => true)")
    page.evaluate("new Promise((r) => requestAnimationFrame(() => setTimeout(r, 300)))")   # a long task just after
    top = _top_functions(cdp.send("Profiler.stop")["profile"]) if profile else None
    state = page.evaluate("(({ finished, ...rest }) => rest)(window.__perf7)")
    state["bottom"] = page.evaluate("(() => { const s = document.getElementById('chat-scroll'); "
                                    "return s.scrollHeight - s.scrollTop - s.clientHeight; })()")
    fetched = page.evaluate(f"""(() => {{ const e = performance.getEntriesByType("resource")
      .filter((x) => x.name.endsWith("/api/conversations/{CHAT_ID}")).pop();
      return e ? e.responseEnd - window.__perf7.t0 : 0; }})()""")
    long_tasks = [duration for start, duration in state["long"] if start >= state["t0"] - 1]
    cdp.send("HeapProfiler.collectGarbage")                # the nodes still alive, not the garbage of the draw
    metrics = {item["name"]: item["value"] for item in cdp.send("Performance.getMetrics")["metrics"]}
    column_nodes = page.evaluate("""(() => { let n = 0; const w = document.createTreeWalker(
      document.getElementById("chat-column"), NodeFilter.SHOW_ALL); while (w.nextNode()) n++; return n; })()""")
    result = {"first_view_ms": round(state["first"], 1), "fetched_ms": round(fetched, 1),
              "render_ms": round(state["first"] - fetched, 1), "draw_ms": round(state["done"], 1),
              "settled_ms": round(state["settled"], 1),
              "long_tasks": len(long_tasks), "long_max_ms": round(max(long_tasks, default=0), 1),
              "long_total_ms": round(sum(long_tasks), 1), "dom_nodes": int(metrics.get("Nodes", 0)), "column_nodes": column_nodes,
              "anchor_moved_px": round(state["moved"], 1), "bottom_px": round(state["bottom"], 1)}
    if top is not None:
        result["top_functions"] = top
    return result


def launch(play):
    """Playwright's own headless Chromium, else the newest one installed (ms-playwright, any build)."""
    try:
        return play.chromium.launch(headless=True)
    except Exception:
        cache = Path("~/.cache/ms-playwright").expanduser()
        builds = sorted(cache.glob("chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"),
                        reverse=True) + sorted(cache.glob("chromium-*/chrome-linux64/chrome"), reverse=True)
        if not builds:
            raise
        return play.chromium.launch(headless=True, executable_path=str(builds[0]))


def run(base_url: str, token: str, sizes: list[int], samples: int, profile: bool) -> list[dict]:
    from playwright.sync_api import sync_playwright
    results = []
    with sync_playwright() as play:
        browser = launch(play)
        for count in sizes:
            chat = conversation(count)
            users = sum(1 for message in chat["messages"] if message["role"] == "user")
            payload = json.dumps(chat)
            runs = []
            for index in range(samples):
                context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
                context.add_init_script(f"""
                  try {{
                    localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(token)});
                    localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({json.dumps(SEEN)}));
                  }} catch (_) {{}}
                """)
                page = context.new_page()
                page.route(f"**/api/conversations/{CHAT_ID}",
                           lambda route: route.fulfill(status=200, content_type="application/json", body=payload))
                page.route(f"**/api/conversations/{CHAT_ID}/**",
                           lambda route: route.fulfill(status=200, content_type="application/json", body="{}"))
                cdp = context.new_cdp_session(page)
                cdp.send("Performance.enable")
                runs.append(measure(page, cdp, base_url, users, profile and index == samples - 1))
                context.close()
            keys = [key for key in runs[0] if key != "top_functions"]
            summary = {"messages": len(chat["messages"]), "user_turns": users, "samples": samples,
                       **{key: _median([run[key] for run in runs]) for key in keys},
                       "first_view_runs": [run["first_view_ms"] for run in runs]}
            if profile:
                summary["top_functions"] = runs[-1]["top_functions"]
            results.append(summary)
            print(json.dumps(summary), flush=True)
        browser.close()
    return results


@contextlib.contextmanager
def staging_app():
    """The throwaway CarlEgid on the staging ports 8783-8785, signed up; stopped at the end."""
    from tests.interface.smoke_app import STAGING_PORTS, SmokeApp
    with tempfile.TemporaryDirectory(prefix="carlegid_perf7_bench_") as folder:
        app = SmokeApp(Path(folder), ports=STAGING_PORTS)
        try:
            app.start()
            yield app.base_url, app.token
        finally:
            app.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--messages", type=int, nargs="+", default=[120, 1000, 3000])
    parser.add_argument("--samples", type=int, default=5)
    parser.add_argument("--profile", action="store_true", help="also the functions that take the time (last sample)")
    parser.add_argument("--url", default="", help="an interface already running (with --token)")
    parser.add_argument("--token", default="")
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    if args.url:
        results = run(args.url, args.token, args.messages, args.samples, args.profile)
    else:
        with staging_app() as (url, token):
            results = run(url, token, args.messages, args.samples, args.profile)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
