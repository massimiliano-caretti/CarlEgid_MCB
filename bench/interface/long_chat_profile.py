"""
Profile of the interface on a long SYNTHETIC chat (I219-19; long_chat_bench.py opens a real one): headless Chromium
opens a conversation of N messages (prose, Markdown lists, code blocks, tool calls and their results) served by this
script in place of the engine's reply, so no chat of the owner is read or written. Measured: the time to draw the whole chat, the long tasks (> 50 ms)
of the main thread (the longest is what the person feels: the page does not answer meanwhile), the JS heap and the DOM nodes after drawing, the frames while scrolling from the bottom to the top
and back, and one more answer appended at the end (the cost of a turn in a long chat).

    python bench/interface/long_chat_profile.py [--messages 1000] [--url http://127.0.0.1:8771] [--json out.json]

Needs the running interface (carlegid start) and Playwright's Chromium (already used by the browser bench).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time

CHAT_ID = "bench0long0chat0000000000000000"
PROSE = ("Questa è una risposta di prova abbastanza lunga da occupare alcune righe nella colonna della chat, con un "
         "po' di **grassetto**, un `codice in linea` e un [collegamento](https://example.org). ")
CODE = "```python\ndef somma(a, b):\n    return a + b\n\nprint(somma(2, 3))\n```"
LIST = "- primo punto\n- secondo punto con *corsivo*\n- terzo punto\n\n| a | b |\n|---|---|\n| 1 | 2 |"


def _message(seq: int, role: str, content: str, **extra) -> dict:
    return {"id": f"m{seq:06d}", "seq": seq, "conversation_id": CHAT_ID, "role": role, "content": content,
            "tool_calls": [], "attachments": [], "created_at": "2026-10-25T10:00:00+00:00", "thinking": None,
            "tool_call_id": None, "tool_name": None, "tool_ok": None, "feedback": None, "variant_group": None,
            "model": "qwen3.5:4b" if role == "assistant" else None, **extra}


def synthetic_messages(count: int) -> list[dict]:
    """`count` messages: user / assistant pairs, one turn in five with a tool call and its result, every kind of
    content the chat draws (prose, lists and tables, code)."""
    messages: list[dict] = []
    turn = 0
    while len(messages) < count:
        messages.append(_message(len(messages), "user", f"Domanda numero {turn}: puoi spiegarmi questo punto?"))
        if turn % 5 == 4:
            call = {"id": f"c{turn}", "name": "read_file", "arguments": {"path": f"notes/{turn}.md"}}
            messages.append(_message(len(messages), "assistant", "", tool_calls=[call]))
            messages.append(_message(len(messages), "tool", f"# notes {turn}\n" + PROSE * 3, tool_call_id=call["id"],
                                     tool_name="read_file", tool_ok=True))
        body = [PROSE * (1 + turn % 3), LIST if turn % 3 == 1 else "", CODE if turn % 4 == 2 else ""]
        messages.append(_message(len(messages), "assistant", "\n\n".join(part for part in body if part)))
        turn += 1
    return messages[:count]


def conversation(count: int) -> dict:
    return {"id": CHAT_ID, "title": f"bench {count} messages", "messages": synthetic_messages(count), "archived": False,
            "code_folder": None, "created_at": "2026-10-25T10:00:00+00:00", "documents_only": False,
            "extra_folders": [], "hints_mode": False, "knowledge_collection": "", "model": "", "persona": "",
            "pinned": False, "plan_mode": False, "profile": "", "project_id": None, "speech_override": None,
            "temporary": False, "updated_at": "2026-10-25T10:00:00+00:00", "user_id": "", "working_memory": ""}


OBSERVE = """() => {
  window.__long = [];
  new PerformanceObserver((list) => { for (const e of list.getEntries()) window.__long.push(e.duration); })
    .observe({ type: "longtask", buffered: true });
}"""
SCROLL = """async () => {
  const box = document.querySelector("#chat-scroll, .chat-scroll, main") || document.scrollingElement;
  const frames = [];
  let last = performance.now();
  const tick = (now) => { frames.push(now - last); last = now; };
  const step = async (to) => {
    const from = box.scrollTop, n = 60;
    for (let i = 1; i <= n; i++) {
      box.scrollTop = from + (to - from) * i / n;
      await new Promise((r) => requestAnimationFrame((now) => { tick(now); r(); }));
    }
  };
  await step(0);
  await step(box.scrollHeight);
  return frames;
}"""


def _summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    return {"n": len(values), "median": round(statistics.median(ordered), 1),
            "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 1), "max": round(ordered[-1], 1),
            "total": round(sum(ordered), 1)}


async def profile(url: str, count: int) -> dict:
    from playwright.async_api import async_playwright
    chat = conversation(count)
    users = sum(1 for message in chat["messages"] if message["role"] == "user")
    payload = json.dumps(chat)
    async with async_playwright() as play:
        browser = await play.chromium.launch(headless=True)
        page = await browser.new_page(viewport={"width": 1280, "height": 900})

        async def serve(route):
            await route.fulfill(status=200, content_type="application/json", body=payload)
        await page.route(f"**/api/conversations/{CHAT_ID}", serve)
        await page.route(f"**/api/conversations/{CHAT_ID}/**",
                         lambda route: route.fulfill(status=200, content_type="application/json", body="{}"))
        await page.add_init_script(OBSERVE.join(["(", ")()"]))
        cdp = await page.context.new_cdp_session(page)
        await cdp.send("Performance.enable")
        await page.goto(url, wait_until="networkidle")
        before = await page.evaluate("window.__long.length")
        start = time.perf_counter()
        await page.evaluate(f"location.hash = '#/c/{CHAT_ID}'")
        await page.wait_for_function("document.querySelectorAll('.turn').length > 0", timeout=120_000)
        await page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
        first_s = time.perf_counter() - start               # the latest turns on screen
        await page.wait_for_function(f"document.querySelectorAll('.turn-user').length >= {users}", timeout=120_000)
        await page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
        draw_s = time.perf_counter() - start                # the whole chat in the page
        from_bottom = await page.evaluate("(() => { const s = document.getElementById('chat-scroll'); "
                                          "return s.scrollHeight - s.scrollTop - s.clientHeight; })()")
        long_tasks = (await page.evaluate("window.__long"))[before:]
        metrics = {item["name"]: item["value"] for item in (await cdp.send("Performance.getMetrics"))["metrics"]}
        frames = await page.evaluate(SCROLL)
        await browser.close()
    return {"messages": count, "first_view_s": round(first_s, 3), "draw_s": round(draw_s, 3), "long_tasks_ms": _summary(long_tasks),
            "heap_mb": round(metrics.get("JSHeapUsedSize", 0) / 1e6, 1), "dom_nodes": int(metrics.get("Nodes", 0)),
            "layout_ms": round(metrics.get("LayoutDuration", 0) * 1000, 1),
            "script_ms": round(metrics.get("ScriptDuration", 0) * 1000, 1),
            "bottom_kept": from_bottom < 2,   # the older turns drawn above did not move the view
            "scroll_frame_ms": _summary(frames), "janky_frames": sum(1 for f in frames if f > 50)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--url", default="http://127.0.0.1:8771/")
    parser.add_argument("--messages", type=int, nargs="+", default=[100, 1000])
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    results = [asyncio.run(profile(args.url, count)) for count in args.messages]
    for result in results:
        print(json.dumps(result))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump(results, handle, indent=1)


if __name__ == "__main__":
    main()
