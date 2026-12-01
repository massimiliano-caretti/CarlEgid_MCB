"""
Live page reading on the real network (Q3): the time of a chat turn split into search, page reads and model, and the
pages that refused. A STAGING engine (own ports, a fresh data folder, CARLEGID_STAGING=1, channels off) with
agent.live_page_reading on, agent.chat_search_limit 3 and every turn traced answers a few neutral live-fact questions
with an installed model, one chat each; the live engine never gets a chat.

    flock <gpu.lock> ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/live_pages_bench.py \
        --stage <scratch folder> [--model qwen3.5:4b] [--budget-s 540] [--out result.json]

It does not start while a chat is in progress on CarlEgid (the check of scripts/training/lora_backend_bench.py), asks
no new question once one starts or when the next one could pass the time budget, and never writes into data/.
Per turn: wall time, the split of scripts/bench/trace_stats.py (model, search, pages, other tools: overlaps once),
whether the pages were read by CarlEgid (the "live_pages" trace event), and every page read with its outcome
(classify: HTTP code, timeout, no text, paywall, ok). Exit code 2 when it could not start.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
for folder in (PROJECT_DIR, PROJECT_DIR / "scripts" / "evolve", PROJECT_DIR / "scripts" / "training",
               PROJECT_DIR / "integrations" / "cli"):
    sys.path.insert(0, str(folder))

from carlegid_cli.client import EngineClient  # noqa: E402
from scripts.bench import trace_stats  # noqa: E402

# Neutral live facts, each a different kind of page (the first six name a price, a fare or opening hours: live_fact;
# the last is a control that names none, so CarlEgid opens no page by itself)
QUESTIONS = (
    ("opening_hours", "What are the opening hours of the British Museum in London today?"),
    ("timetable_fare", "What are the next train departures from Pisa Centrale to Bologna this evening, and how much "
                       "does the ticket cost?"),
    ("exchange_rate", "How much does one euro cost in US dollars today?"),
    ("product_price", "What is the current price of a Raspberry Pi 5 with 8 GB of memory?"),
    ("sports_tickets", "How much do tickets cost for the next Juventus home match in Serie A?"),
    ("software_release", "What is the latest release of PyCharm and what does a PyCharm Professional licence cost?"),
    ("news_control", "What is the main headline on BBC News right now?"),
)
OVERLAY = {
    "agent": {"live_page_reading": True, "chat_search_limit": 3, "trace": "always"},
    "router": {"enabled": False},
    "llamacpp": {"models": []},
    # the live engine keeps an idle connection to the shared Ollama, which a staging engine reads as another program
    # using it and waits up to 300 s before loading its model: that wait is not part of a turn here
    "residency": {"external_wait_s": 0},
    "server": {"artifacts_port": 0, "account_required": False, "https": False},
}
WEB_TOOLS = ("web_search", "fetch_webpage", "view_webpage")
READERS = ("fetch_webpage", "view_webpage")
TIMEOUT = re.compile(r"timeout|timed out", re.IGNORECASE)
HTTP_CODE = re.compile(r"HTTP (\d{3})")
PAYWALL = re.compile(r"subscribe to (?:continue|read)|already a subscriber|paywall|abbonati per|sign in to (?:continue|read)",
                     re.IGNORECASE)
MIN_TURN_S = 90                     # a question is asked only with at least this much of the budget left


def classify(ok: bool, content: str) -> str:
    """How a page read ended: ok, no text (a JavaScript shell), paywall, HTTP <code>, timeout or error."""
    from engine.agents.loop.live_pages import useful

    if ok:
        if PAYWALL.search(content):
            return "paywall"
        return "ok" if useful(content) else "no text"
    code = HTTP_CODE.search(content)
    if code:
        return f"HTTP {code.group(1)}"
    return "timeout" if TIMEOUT.search(content) else "error"


def page_reads(messages: list[dict]) -> list[dict]:
    """Every page read of a chat: its URL, tool, outcome (classify) and the size of what came back."""
    urls = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            arguments = call.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except ValueError:
                    arguments = {}
            urls[call.get("id")] = str(arguments.get("url") or "")
    reads = []
    for message in messages:
        if message.get("role") == "tool" and message.get("tool_name") in READERS:
            content = str(message.get("content") or "")
            ok = message.get("tool_ok") is not False      # None: an older row, counted as ok
            reads.append({"url": urls.get(message.get("tool_call_id"), ""), "tool": message["tool_name"],
                          "outcome": classify(ok, content), "chars": len(content),
                          "detail": "" if ok else " ".join(content.split())[:160]})
    return reads


def turn(client: EngineClient, model: str, question: str, cap_s: float = 0) -> dict:
    """One question in a new chat; past cap_s (0 = none) the turn is stopped as the chat's Stop button would."""
    conversation = client.create_conversation(model=model)
    body = {"conversation_id": conversation["id"], "message": question, "attachment_ids": [], "model": model,
            "think": False, "language": "en", "computer_access": False, "full_access": False, "plan_mode": False,
            "regenerate": False, "edit_message_id": None}
    answer, tools, errors, asked = [], [], [], []
    started = time.monotonic()
    watchdog = threading.Timer(cap_s, client.stop, [conversation["id"]]) if cap_s > 0 else None
    if watchdog is not None:
        watchdog.daemon = True
        watchdog.start()
    for event in client.stream_chat(body):
        kind = event.get("type")
        if kind == "token":
            answer.append(event.get("text") or "")
        elif kind == "tool_call":
            tools.append(event.get("name"))
        elif kind == "error":
            errors.append(str(event.get("message") or event)[:300])
        elif kind == "permission_request" and event.get("request_id"):
            name = str(event.get("tool") or event.get("name") or "")
            asked.append(name)                     # a staging engine: the web tools are allowed once, nothing else
            decision = "allow_once" if name in WEB_TOOLS else "deny"
            client.post(f"/api/permissions/{event['request_id']}", {"decision": decision})
    if watchdog is not None:
        watchdog.cancel()
    wall = time.monotonic() - started
    return {"conversation_id": conversation["id"], "wall_s": round(wall, 2), "stopped": bool(cap_s and wall >= cap_s),
            "answer": "".join(answer)[:600], "tools": tools, "errors": errors, "permission_requests": asked}


def traces_of(data_dir: Path, conversation_id: str) -> list[list[dict]]:
    return [trace_stats._read(path) for path in sorted(data_dir.rglob(f"traces/{conversation_id}/*.jsonl"))]


def measure(client: EngineClient, data_dir: Path, model: str, questions, deadline: float, log) -> list[dict]:
    from lora_backend_bench import chats_active

    rows = []
    for name, question in questions:
        left = deadline - time.monotonic()
        if left < MIN_TURN_S:
            log(f"stopped before {name}: {round(left)} s of the budget left")
            break
        if chats_active():
            log(f"stopped before {name}: a chat started on CarlEgid")
            break
        log(f"asking {name}")
        row = {"name": name, "question": question, **turn(client, model, question, cap_s=left - 15)}
        traces = traces_of(data_dir, row["conversation_id"])
        parts = [trace_stats.split(records) for records in traces]
        row["split"] = {key: round(sum(part[key] for part in parts), 3) for key in trace_stats.SPLIT_KEYS}
        row["live_pages"] = any(record.get("type") == "event" and record.get("kind") == "live_pages"
                                for records in traces for record in records)
        row["pages_read"] = page_reads(client.get_conversation(row["conversation_id"]).get("messages") or [])
        rows.append(row)
        log(f"  {row['wall_s']} s{' (stopped at the budget)' if row['stopped'] else ''}, tools {row['tools']}, pages {[read['outcome'] for read in row['pages_read']]}")
    return rows


def report(rows: list[dict]) -> dict:
    """Median and p90 of the turn and of its parts; the outcome of every page read and the refusal rate."""
    def stats(values: list[float]) -> dict:
        return {"p50": trace_stats._quantile(values, 0.5), "p90": trace_stats._quantile(values, 0.9)}

    reads = [read for row in rows for read in row["pages_read"]]
    outcomes: dict[str, int] = {}
    for read in reads:
        outcomes[read["outcome"]] = outcomes.get(read["outcome"], 0) + 1
    refused = sum(count for outcome, count in outcomes.items() if outcome != "ok")
    return {"turns": len(rows), "wall_s": stats([row["wall_s"] for row in rows]),
            **{key: stats([row["split"][key] for row in rows]) for key in trace_stats.SPLIT_KEYS[:4]},
            "turns_with_live_pages": sum(row["live_pages"] for row in rows),
            "page_reads": len(reads), "outcomes": outcomes,
            "refusal_rate": round(refused / len(reads), 3) if reads else None}


def main(argv: list[str] | None = None) -> int:
    import yaml
    from evolve_harness_search import BenchRefused, StagingBenchRunner
    from lora_backend_bench import chats_active

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--stage", required=True, help="folder of the staging engine (never data/)")
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--config", default=str(PROJECT_DIR / "config" / "settings.yaml"))
    parser.add_argument("--budget-s", type=float, default=540, help="the whole run, the engine's start included")
    parser.add_argument("--questions", type=int, default=len(QUESTIONS))
    parser.add_argument("--out", default="", help="JSON result (default: <stage>/live_pages.json)")
    parser.add_argument("--keep-data", action="store_true", help="keep the staging data folder")
    args = parser.parse_args(argv)
    stage = Path(args.stage).resolve()
    if (PROJECT_DIR / "data") in (stage, *stage.parents):
        print("refused: the staging folder must not be inside data/")
        return 2
    if chats_active():
        print("not started: a chat is in progress on CarlEgid")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))      # `timeout`: the staging engine is stopped all the same
    deadline = time.monotonic() + args.budget_s
    log = (lambda text: print(text, flush=True))
    runner = StagingBenchRunner(stage, Path(args.config), [], keep_staging=True, log=log)
    started = datetime.now().isoformat(timespec="seconds")
    try:
        with runner.staging_engine("q3", OVERLAY) as (url, folder, _env, _label):
            client = EngineClient(url, None, timeout=60)
            rows = measure(client, folder / "data", args.model, QUESTIONS[: args.questions], deadline, log)
    except BenchRefused as exc:
        print(f"not measured: {exc}")
        return 2
    result = {"started": started, "model": args.model, "overlay": OVERLAY, "summary": report(rows), "turns": rows}
    out = Path(args.out) if args.out else folder / "live_pages.json"
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    if not args.keep_data:
        shutil.rmtree(folder / "data", ignore_errors=True)
    print(yaml.safe_dump(result["summary"], sort_keys=False, allow_unicode=True))
    print(f"written: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
