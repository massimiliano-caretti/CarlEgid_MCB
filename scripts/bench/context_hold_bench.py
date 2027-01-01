"""
Reloads and time to first token of the chat model with and without one context per loaded model (INF-2,
engine/llm/context/context_hold.py), through CarlEgid's own OllamaClient (no engine, no chat database).

    python scripts/bench/context_hold_bench.py [--model qwen3.5:9b] [--num-ctx 32768] [--side-ctx 8192]
    python scripts/bench/context_hold_bench.py --tools-from <a copy of a trace file> [--dropped 6]

The sequence of the November traces, run twice (rule off, then on), each from the model unloaded:
  1. chat turn 1       an ~8k-token system prompt + a question, num_ctx as the planner decided it   (cold: a load)
  2. a background job  a short prompt on the same model asking its own smaller num_ctx              (a title, a talk)
  3. chat turn 2       turn 1 + its answer + a new question, the planner's num_ctx again
Reported per call: the num_ctx sent, load seconds, prompt tokens read (prompt_eval_count, with the cached part when
the server counts it), prompt seconds and the wall time to the first token. Off, the background job reloads the model
smaller and turn 2 reloads it back and reads its prompt cold; on, both keep the loaded context.

--tools-from TRACE.jsonl (the stable prefix after a restart, INF-3): the tool definitions of a traced request (a copy
of data/traces), then two chat turns on one loaded model: turn 2 with the same tools (the list saved across the
restart, agent.tool_list_survives_restart) and, from the model unloaded again, turn 2 with --dropped tools fewer (the
fresh selection of the first turn after a restart: 4-16 fewer in November). The definitions open the prompt: a
changed list re-reads it all.

GPU guard (the caller's duty, see docs/research/2026-11-25-inference-speed-study.md): CarlEgid idle
(/api/chat-active/all empty), POST /api/system/release before, at most a few minutes; the model is unloaded after.
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import sys
import time

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
sys.path.insert(0, ROOT)

from engine.llm.backends.ollama_client import OllamaClient  # noqa: E402

QUESTIONS = ["In two sentences: what is CarlEgid?", "Name three of its agents, one line each."]
SIDE = [{"role": "user", "content": "Give a three-word title to: a question about CarlEgid's agents."}]


def system_text(tokens: int) -> str:
    parts = [open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()]
    for path in sorted(glob.glob(os.path.join(ROOT, "docs", "*.md"))):
        parts.append(open(path, encoding="utf-8").read())
    return "\n\n".join(parts)[: tokens * 4]


async def timed(client: OllamaClient, model: str, messages: list[dict], options: dict) -> dict:
    start, first, text, final = time.perf_counter(), None, [], {}
    sent = {}
    original = client._chat_payload

    def payload(*args, **kwargs):
        body = original(*args, **kwargs)
        sent.update(body.get("options") or {})
        return body

    client._chat_payload = payload
    try:
        async for chunk in client.chat_stream(model, messages, think=False, options=options):
            piece = (chunk.get("message") or {}).get("content") or ""
            if piece and first is None:
                first = time.perf_counter() - start
            text.append(piece)
            if chunk.get("done"):
                final = chunk
    finally:
        client._chat_payload = original
    return {"num_ctx": sent.get("num_ctx"), "load_s": round((final.get("load_duration") or 0) / 1e9, 2),
            "prompt_tokens": final.get("prompt_eval_count"),
            "prompt_s": round((final.get("prompt_eval_duration") or 0) / 1e9, 2),
            "ttft_s": round(first or 0.0, 2), "text": "".join(text)}


async def sequence(args, hold: bool) -> list[dict]:
    client = OllamaClient(args.url, keep_alive="5m")
    await client.unload_model(args.model)
    await asyncio.sleep(2)
    if hold:                                              # what the container wires with the setting on
        client.context_floor = lambda name: 0
    chat = [{"role": "system", "content": system_text(args.system_tokens)}, {"role": "user", "content": QUESTIONS[0]}]
    planned = {"num_ctx": args.num_ctx, "num_predict": args.predict, "temperature": 0}
    if hold:
        client.planned_context[args.model] = args.num_ctx  # the planner's decision for the model
    rows = []
    first = await timed(client, args.model, chat, planned)
    rows.append({"call": "chat turn 1", **first})
    side = await timed(client, args.model, SIDE, {"num_ctx": args.side_ctx, "num_predict": 16, "temperature": 0})
    rows.append({"call": "background job", **side})
    chat += [{"role": "assistant", "content": first["text"]}, {"role": "user", "content": QUESTIONS[1]}]
    rows.append({"call": "chat turn 2", **await timed(client, args.model, chat, planned)})
    await client.unload_model(args.model)
    await client.aclose()
    for row in rows:
        row.pop("text", None)
        row["hold"] = "on" if hold else "off"
    return rows


def traced_tools(path: str) -> list[dict]:
    for line in open(path, encoding="utf-8", errors="replace"):
        record = json.loads(line)
        if record.get("type") == "call" and record.get("tools"):
            return record["tools"]
    raise SystemExit(f"no tool list in {path}")


async def tool_sequence(args, kept: bool) -> list[dict]:
    """Turn 1 with the traced tools, turn 2 with the same list (kept) or with --dropped tools fewer."""
    client = OllamaClient(args.url, keep_alive="5m")
    await client.unload_model(args.model)
    await asyncio.sleep(2)
    tools = traced_tools(args.tools_from)
    chat = [{"role": "system", "content": system_text(args.system_tokens)}, {"role": "user", "content": QUESTIONS[0]}]
    options = {"num_ctx": args.num_ctx, "num_predict": args.predict, "temperature": 0}
    rows = []

    async def turn(listed):
        start, first, text, final = time.perf_counter(), None, [], {}
        async for chunk in client.chat_stream(args.model, chat, tools=listed, think=False, options=options):
            piece = (chunk.get("message") or {}).get("content") or ""
            if (piece or (chunk.get("message") or {}).get("tool_calls")) and first is None:
                first = time.perf_counter() - start
            text.append(piece)
            final = chunk if chunk.get("done") else final
        return "".join(text), {"tools": len(listed), "prompt_tokens": final.get("prompt_eval_count"),
                               "prompt_s": round((final.get("prompt_eval_duration") or 0) / 1e9, 2),
                               "load_s": round((final.get("load_duration") or 0) / 1e9, 2),
                               "ttft_s": round(first or 0.0, 2)}

    answer, row = await turn(tools)
    rows.append({"call": "turn 1", **row})
    chat += [{"role": "assistant", "content": answer}, {"role": "user", "content": QUESTIONS[1]}]
    _, row = await turn(tools if kept else tools[:-args.dropped])
    rows.append({"call": "turn 2 after a restart", "tool_list": "saved" if kept else "fresh selection", **row})
    await client.unload_model(args.model)
    await client.aclose()
    return rows


async def main_async(args) -> None:
    if args.tools_from:
        for kept in (False, True):
            for row in await tool_sequence(args, kept):
                print(json.dumps(row), flush=True)
        return
    for hold in (False, True):
        for row in await sequence(args, hold):
            print(json.dumps(row), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--system-tokens", type=int, default=8000)
    parser.add_argument("--num-ctx", type=int, default=32768)
    parser.add_argument("--side-ctx", type=int, default=8192)
    parser.add_argument("--predict", type=int, default=64)
    parser.add_argument("--tools-from", default="", help="a trace file (a copy) whose tool list the turns send")
    parser.add_argument("--dropped", type=int, default=6, help="tools fewer in the fresh selection after a restart")
    asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    main()
