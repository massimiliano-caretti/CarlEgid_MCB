"""
PC-2.4, the live half of the first-token measure (scripts/bench/editor_first_token.py measures what the editor
clients add, on a fake engine): the time to the first token of the first answer after an editor panel opens, on a
model that is NOT loaded, with and without the pre-warm, against a STAGING engine (docs/STAGING.md, ports 8783-8785).

Two arms, interleaved, --reps times each, on the same engine and model:
  cold     the panel opens and asks nothing (the editors before PC-2.4); --think-s later the first message is sent
  prewarm  the panel opens and POSTs /api/editor/prewarm (the editors after PC-2.4); --think-s later the same message

Before each trial the model must be out of the shared Ollama (/api/ps): the script never unloads a model (Ollama is
shared with the live CarlEgid), it waits for the staging keep_alive to expire (2 minutes on a staging copy), at most
--unload-wait-s. It also waits while a chat runs on the live CarlEgid (scripts/bench/live_chat_guard.py). Each trial
is a new temporary chat ("temporary": true), plain question, no tools asked.

The staging engine must run with the pre-warm on: `--set residency.prewarm_on_open=true` at `staging.py create`
(or in its config/settings.yaml); the prewarm arm refuses to run when the engine answers "off".

    python scripts/bench/editor_first_token_live.py --engine http://127.0.0.1:8783 --model qwen3.5:4b \
        [--reps 3] [--think-s 6] [--unload-wait-s 200] [--ollama http://127.0.0.1:11434] [--json FILE]

Per trial: ttft_s (send -> first token event) and open_to_first_s (panel open -> first token: --think-s + ttft_s).
"""

from __future__ import annotations

import argparse
import json
import ssl
import statistics
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from live_chat_guard import bench_guard, live_engine_problem  # noqa: E402

FORBIDDEN_PORTS = set(range(8770, 8780))
QUESTION = "In one short sentence: what is a hash map?"


def _context(url: str) -> ssl.SSLContext | None:
    if not url.startswith("https:"):
        return None
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE     # loopback staging only (checked in main)
    return context


def call(url: str, method: str = "GET", body: dict | None = None, timeout: float = 30.0):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(request, timeout=timeout, context=_context(url))


def get_json(url: str, method: str = "GET", body: dict | None = None) -> dict:
    with call(url, method, body) as response:
        return json.loads(response.read() or b"{}")


def loaded(ollama: str) -> set[str]:
    return {m.get("name") or m.get("model") for m in get_json(f"{ollama}/api/ps").get("models", [])}


def wait_unloaded(ollama: str, model: str, limit_s: float) -> float:
    started = time.monotonic()
    while model in loaded(ollama):
        if time.monotonic() - started > limit_s:
            raise SystemExit(f"{model} is still loaded after {limit_s:.0f} s (someone else uses it?): stopped")
        time.sleep(5)
    return time.monotonic() - started


def first_token(engine: str, model: str) -> float:
    """A temporary chat, one message: seconds from the send to the first token event."""
    chat = get_json(f"{engine}/api/conversations", "POST", {"model": model, "temporary": True})
    body = {"conversation_id": chat["id"], "message": QUESTION, "model": model, "effort": "auto", "language": "en",
            "computer_access": False, "permission_mode": "ask", "client": "vscode"}
    sent = time.monotonic()
    with call(f"{engine}/api/chat", "POST", body, timeout=600) as stream:
        first = None
        for raw in stream:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:] or "{}")
            if event.get("type") == "token" and first is None:
                first = time.monotonic() - sent
            if event.get("type") in ("done", "error"):
                break
    try:
        call(f"{engine}/api/conversations/{chat['id']}", "DELETE").close()
    except OSError:
        pass
    if first is None:
        raise RuntimeError("the answer had no token")
    return first


def trial(engine: str, model: str, arm: str, think_s: float) -> dict:
    opened = time.monotonic()
    answer = None
    if arm == "prewarm":
        answer = get_json(f"{engine}/api/editor/prewarm", "POST", {"model": model})
        if answer.get("state") == "off":
            raise SystemExit("the staging engine has residency.prewarm_on_open off: create it with "
                             "--set residency.prewarm_on_open=true")
    time.sleep(max(0.0, think_s - (time.monotonic() - opened)))
    ttft = first_token(engine, model)
    # the engine's answer is kept: a prewarm trial it skipped (busy, would evict) measured a cold start
    return {"arm": arm, "prewarm": answer, "ttft_s": round(ttft, 3),
            "open_to_first_s": round(time.monotonic() - opened, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--engine", default="http://127.0.0.1:8783")
    parser.add_argument("--model", required=True, help="an installed Ollama model the live CarlEgid is not using")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--think-s", type=float, default=6.0, help="panel open -> first message (a person types)")
    parser.add_argument("--unload-wait-s", type=float, default=200.0)
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()
    engine = args.engine.rstrip("/")
    split = urlsplit(engine)
    if split.hostname not in ("127.0.0.1", "localhost", "::1") or split.port in FORBIDDEN_PORTS \
            or live_engine_problem(engine):
        raise SystemExit(f"{engine}: only a staging engine on this computer (ports 8783-8785)")
    if "prewarm" not in get_json(f"{engine}/api/editor/capabilities").get("features", []):
        raise SystemExit(f"{engine} has no POST /api/editor/prewarm (an engine from before PC-2.4)")
    guard = bench_guard(engine)
    rows = []
    try:
        for rep in range(args.reps):
            for arm in (("cold", "prewarm") if rep % 2 == 0 else ("prewarm", "cold")):
                waited = wait_unloaded(args.ollama, args.model, args.unload_wait_s)
                guard.wait_idle()
                row = trial(engine, args.model, arm, args.think_s) | {"rep": rep, "waited_unload_s": round(waited)}
                rows.append(row)
                print(json.dumps(row), flush=True)
    finally:
        guard.close()
    summary = {arm: {"median_ttft_s": statistics.median(r["ttft_s"] for r in rows if r["arm"] == arm),
                     "median_open_to_first_s": statistics.median(r["open_to_first_s"] for r in rows if r["arm"] == arm)}
               for arm in ("cold", "prewarm") if any(r["arm"] == arm for r in rows)}
    print(json.dumps({"summary": summary}))
    if args.json:
        args.json.write_text(json.dumps({"settings": vars(args) | {"json": str(args.json)}, "rows": rows,
                                         "summary": summary}, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
