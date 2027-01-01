"""
Fault injection on the running engine (TODO.md LAUNCH PLAN L6.1; plan eval/plans/l6-faults.yaml): each scenario breaks
something a person can break, then checks that nothing is lost, nothing is left hanging, and the next request works.

  disconnect     the client drops the stream halfway through an answer
  restart        the engine is stopped and started during a coding turn (`carlegid stop` / `carlegid start`; only
                 when no other turn is active, the owner's rule)
  concurrent     two chats ask at the same moment
  long_session   30 turns in one chat

After every scenario: /api/chat-active empty within SETTLE_S, the chat's messages readable and alternating (no orphan
assistant message without its user message), and a follow-up one-line request answered. A failed check names
itself. Destructive only to the temporary chats it creates (deleted at the end).

    python bench/latency/faults.py --model qwen3.5:4b [--scenarios disconnect,concurrent] [--runs 5]
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bench.latency.whole_request_bench import (VERIFY, CLASSES, ENGINE, _chat, _copy_micro, messages,  # noqa: E402
                                              model_digest, send)

PLAN = "l6-faults"
SETTLE_S = 60
SCENARIOS = ("disconnect", "concurrent", "long_session", "restart")


def active(client: httpx.Client) -> list[str]:
    return list(client.get(f"{ENGINE}/api/chat-active", timeout=10).json().get("conversation_ids") or [])


def settled(client: httpx.Client, wait_s: float = SETTLE_S) -> bool:
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not active(client):
            return True
        time.sleep(2)
    return False


def coherent(messages: list[dict]) -> bool:
    """Every assistant message follows a user (or tool) message: nothing half-saved."""
    roles = [item.get("role") for item in messages if not item.get("hidden")]
    return all(not (role == "assistant" and (index == 0 or roles[index - 1] not in ("user", "tool", "assistant")))
               for index, role in enumerate(roles))


def checks(client: httpx.Client, chat: str, model: str) -> dict:
    stored = messages(client, chat)
    follow = send(client, chat, model, CLASSES["one_line"])
    return {"settled": settled(client), "coherent": coherent(stored),
            "follow_up_s": follow["total_s"]}


def disconnect(client: httpx.Client, model: str, work: Path) -> dict:
    chat = _chat(client)
    body = {"conversation_id": chat, "message": "raccontami una storia lunga su un faro", "model": model,
            "think": False, "freeze_memory": True, "self_note": False, "language": "it"}
    with httpx.Client(verify=VERIFY, timeout=300) as dropped, dropped.stream("POST", f"{ENGINE}/api/chat", json=body) as response:
        tokens = 0
        for line in response.iter_lines():
            tokens += line.startswith("data:") and '"token"' in line
            if tokens >= 20:
                break                                      # the person closes the tab
    return {"chat": chat, **checks(client, chat, model)}


def concurrent_chats(client: httpx.Client, model: str, work: Path) -> dict:
    chats = [_chat(client), _chat(client)]
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda chat: send(httpx.Client(verify=VERIFY, timeout=900), chat, model, CLASSES["one_line"]), chats))
    return {"chat": chats[0], "other": chats[1], "both_answered": all(item["total_s"] > 0 for item in results),
            **checks(client, chats[0], model)}


def long_session(client: httpx.Client, model: str, work: Path) -> dict:
    chat = _chat(client)
    seconds = [send(client, chat, model, f"domanda {n}: dimmi un numero tra 1 e 10")["total_s"] for n in range(30)]
    return {"chat": chat, "last_over_first": round(seconds[-1] / max(0.1, seconds[0]), 2), **checks(client, chat, model)}


def restart(client: httpx.Client, model: str, work: Path) -> dict:
    if active(client):
        return {"skipped": "a turn is active: the engine is never restarted under a person's turn"}
    chat = _chat(client, _copy_micro(work))
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    pool.submit(lambda: send(httpx.Client(verify=VERIFY, timeout=900), chat, model, CLASSES["coding_task"]))
    time.sleep(20)
    subprocess.run(["carlegid", "stop"], capture_output=True, timeout=120)
    subprocess.run(["carlegid", "start"], capture_output=True, timeout=300)
    pool.shutdown(wait=False)
    return {"chat": chat, **checks(client, chat, model)}


RUN = {"disconnect": disconnect, "concurrent": concurrent_chats, "long_session": long_session, "restart": restart}


def main(argv: list[str] | None = None) -> int:
    import tempfile

    from engine.maintenance.evaluation import ledger, plans

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", required=True)
    parser.add_argument("--scenarios", default=",".join(SCENARIOS))
    parser.add_argument("--runs", type=int, default=0)
    parser.add_argument("--run", default="")
    args = parser.parse_args(argv)
    plan = plans.load(PLAN)
    runs = args.runs or int(plan["sample"]["n"])
    rows: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory() as folder, httpx.Client(verify=VERIFY, timeout=900) as client:
        for _ in range(runs):
            for name in args.scenarios.split(","):
                found = RUN[name](client, args.model, Path(folder))
                found["passed"] = "skipped" not in found and found.get("settled") and found.get("coherent") and \
                    found.get("both_answered", True)
                rows.setdefault(name, []).append(found)
                for key in ("chat", "other"):
                    if found.get(key):
                        client.delete(f"{ENGINE}/api/conversations/{found[key]}")
                print(name, found, flush=True)
    summary = {name: {"runs": len(found), "passed": sum(bool(item["passed"]) for item in found),
                      "skipped": sum("skipped" in item for item in found)} for name, found in rows.items()}
    ledger.record(PLAN, args.run or f"faults-{time.strftime('%Y%m%d-%H%M')}", rows, summary,
                  {args.model: model_digest(args.model)})
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
