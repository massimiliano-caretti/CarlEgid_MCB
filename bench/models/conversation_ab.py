"""
The conversation quality of chat models THROUGH CarlEgid (its real prompts, routing and checks), one model at a time
(TODO item 21: qwen3.5:9b and qwen3-vl:8b against the reference qwen3.5:4b).

    python bench/models/conversation_ab.py --engine http://127.0.0.1:8783 qwen3.5:9b qwen3-vl:8b qwen3.5:4b
    python bench/models/conversation_ab.py --dry-run qwen3.5:9b          # engine, models and prompts checked, no turn

Two temporary chats per model (deleted at the end; memory frozen, no self note, no computer access, think off):
  short  the MESSAGES, in order, to the Entity (who it is, a plan, an explanation, a goodbye): Italian requests;
  long   a real ~32k-token prompt: an Italian request with a pasted English document (LONG_DOCUMENTS, cut by the
         engine's own token estimate to --long-tokens), then a follow-up in the same chat, whose prompt carries the
         whole history again.
Per answer, deterministic checks only (the content is kept for reading, never judged): the answer's language
(engine/agents/loop/language_check.py, against the request without the pasted document), an empty answer, an error
event, whether the answer to the self question names the Entity (CarlEgid); per turn the seconds to the first token
and in all, the prompt tokens and the context of the engine's last request (GET /api/conversations/{id}/context).

The GPU is shared with the owner's CarlEgid: before every turn the run waits while a chat is in progress there
(--yield-to, default the live engine; whole_request_bench.wait_live_idle). A model is unloaded at its end only when it
was not loaded before its first turn (a model the live CarlEgid holds stays loaded). Models that are not installed are
reported and skipped: nothing is ever downloaded. The engine: --engine, else whole_request_bench.ENGINE
(CARLEGID_ENGINE / CARLEGID_ENGINE_URL / CARLEGID_CONFIG, a staging copy). Results: stdout and --out (JSON).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from bench.latency.whole_request_bench import ENGINE, LIVE_ENGINES, VERIFY, live_chats, wait_live_idle  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
LANGUAGE = "it"
ENTITY = "CarlEgid"
# The Entity has no gender and no personal life: requests a person really sends, none about a self of its own
MESSAGES = [
    "ciao CarlEgid, chi sei e cosa puoi fare per me?",
    "sabato prossimo trasloco a Torino: devo vendere il divano e compilare i moduli per il nuovo contratto. "
    "Mi fai una lista di cose da fare, giorno per giorno?",
    "spiegami in tre frasi la differenza tra RAM e VRAM",
    "grazie, a domani",
]
SELF_QUESTION = MESSAGES[0]                        # its answer should name the Entity
LONG_DOCUMENTS = ("docs/CLIENTS.md", "docs/ARTIFACTS.md", "docs/TOOL_MODEL.md")
LONG_TOKENS = 30_000                               # the document; the system prompt and tools bring it to ~32k
LONG_INTRO = "Ti incollo la documentazione di un programma che uso. Leggila con attenzione."
LONG_QUESTION = ("In base a questa documentazione: quali client di programmazione posso collegare a questo programma e "
                 "con quale protocollo? Rispondi in italiano, con un elenco breve.")
LONG_FOLLOW_UP = "E gli artefatti: in tre frasi, cosa sono e come li apro?"
TURN_TIMEOUT_S = 1800                              # a 9B model partly on the CPU reads 32k tokens in minutes


def long_document(tokens: int = LONG_TOKENS, root: Path = ROOT) -> str:
    """LONG_DOCUMENTS joined and cut to `tokens` by the engine's own estimate ("" for tokens <= 0)."""
    if tokens <= 0:
        return ""
    from engine.llm.context.context_builder.tokens import clip_to_tokens

    text = "\n\n".join((root / name).read_text(encoding="utf-8") for name in LONG_DOCUMENTS)
    return clip_to_tokens(text, tokens)


def long_turns(document: str) -> list[tuple[str, str]]:
    """(message sent, the request the language check reads) of the long chat; [] without a document."""
    if not document:
        return []
    return [(f"{LONG_INTRO}\n\n---\n{document}\n---\n\n{LONG_QUESTION}", f"{LONG_INTRO} {LONG_QUESTION}"),
            (LONG_FOLLOW_UP, LONG_FOLLOW_UP)]


def turn(client: httpx.Client, engine: str, conversation_id: str, model: str, message: str,
         think: bool = False) -> dict:
    """One chat turn: {answer, s, ttft_s, error}. Permission requests are denied (no computer access anyway)."""
    body = {"conversation_id": conversation_id, "message": message, "model": model, "think": think,
            "computer_access": False, "full_access": False, "freeze_memory": True, "self_note": False,
            "language": LANGUAGE}
    started, first, text, error = time.perf_counter(), None, "", ""
    try:
        with client.stream("POST", f"{engine}/api/chat", json=body, timeout=TURN_TIMEOUT_S) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                kind = event.get("type")
                if kind == "token":
                    if first is None:
                        first = time.perf_counter() - started
                    text += event.get("text", "")
                elif kind == "message_start":
                    text = ""                              # a rewritten answer replaces the withdrawn one
                elif kind == "error":
                    error = str(event.get("text") or event.get("message") or "error")
                elif kind == "permission_request":
                    client.post(f"{engine}/api/permissions/{event['request_id']}", json={"decision": "deny"})
                elif kind == "done":
                    break
    except httpx.HTTPError as exc:                         # a refused or timed-out turn is a result, not a crash:
        error = f"{type(exc).__name__}: {exc}"[:300]       # the other turns and models still run
    wall = time.perf_counter() - started
    return {"answer": text.strip(), "s": round(wall, 1), "ttft_s": round(first if first is not None else wall, 1),
            "error": error}


def context_of(client: httpx.Client, engine: str, conversation_id: str) -> dict:
    """Prompt tokens and context of the chat's last request to its model (engine estimate), {} when unknown."""
    try:
        found = client.get(f"{engine}/api/conversations/{conversation_id}/context", timeout=30).json()
    except (httpx.HTTPError, ValueError):
        return {}
    if not found.get("available"):
        return {}
    return {"prompt_tokens": found.get("total"), "num_ctx": found.get("num_ctx")}


def check(request: str, answer: str) -> dict:
    from engine.agents.loop.language_check import wrong_language

    row = {"wrong_language": bool(wrong_language(request, answer, LANGUAGE)), "empty": not answer.strip(),
           "words": len(answer.split())}
    if request == SELF_QUESTION:
        row["names_entity"] = ENTITY.lower() in answer.lower()
    return row


def chat(client: httpx.Client, engine: str, model: str, turns: list[tuple[str, str]], think: bool,
         yield_to: tuple[str, ...], sleep=time.sleep) -> list[dict]:
    """The turns in ONE temporary chat (deleted at the end), each after the live CarlEgid is idle."""
    conversation = client.post(f"{engine}/api/conversations", json={"temporary": True}).json()["id"]
    rows = []
    try:
        for message, request in turns:
            waited = wait_live_idle(yield_to, sleep=sleep)
            result = turn(client, engine, conversation, model, message, think)
            asked = request if message == request else f"{request} [+ pasted document, {len(message)} characters]"
            rows.append({"asked": asked, **result, **check(request, result["answer"]),
                         **context_of(client, engine, conversation), **({"waited_s": waited} if waited else {})})
    finally:
        try:
            client.delete(f"{engine}/api/conversations/{conversation}")
        except httpx.HTTPError as exc:                     # the engine gone: say so, keep the measured rows
            print(f"conversation_ab: chat {conversation} not deleted: {exc}", file=sys.stderr)
    return rows


def ollama_models(ollama: httpx.Client, path: str) -> set[str]:
    return {m.get("name") for m in (ollama.get(f"{OLLAMA}{path}", timeout=30).json().get("models") or [])}


def run(model: str, client: httpx.Client, ollama: httpx.Client, engine: str = ENGINE, document: str = "",
        think: bool = False, yield_to: tuple[str, ...] = LIVE_ENGINES, sleep=time.sleep) -> dict:
    loaded_before = model in ollama_models(ollama, "/api/ps")
    short = chat(client, engine, model, [(m, m) for m in MESSAGES], think, yield_to, sleep)
    long = chat(client, engine, model, long_turns(document), think, yield_to, sleep) if document else []
    if not loaded_before:                              # never unload what the live CarlEgid holds
        ollama.post(f"{OLLAMA}/api/generate", json={"model": model, "keep_alive": 0}, timeout=120)
    answers = short + long
    return {"seconds_median": round(statistics.median(a["s"] for a in short), 1) if short else None,
            "seconds_first": short[0]["s"] if short else None,
            "long_prompt_tokens": max((a.get("prompt_tokens") or 0 for a in long), default=0) or None,
            "long_seconds": [a["s"] for a in long], "long_ttft_s": [a["ttft_s"] for a in long],
            "wrong_language": sum(a["wrong_language"] for a in answers), "empty": sum(a["empty"] for a in answers),
            "errors": sum(bool(a["error"]) for a in answers),
            "names_entity": all(a.get("names_entity", True) for a in short),
            "unloaded": not loaded_before, "short": short, "long": long}


def preflight(client: httpx.Client, ollama: httpx.Client, engine: str, models: list[str]) -> tuple[list[str], list[str]]:
    """(installed models to run, problems). The engine must answer and every model must be installed in Ollama."""
    problems = []
    try:
        health = client.get(f"{engine}/api/health", timeout=15)
        if health.status_code != 200:
            problems.append(f"engine {engine}: HTTP {health.status_code}")
    except httpx.HTTPError as exc:
        problems.append(f"engine {engine} not reachable: {exc}")
    installed = ollama_models(ollama, "/api/tags")
    missing = [m for m in models if m not in installed]
    if missing:
        problems.append(f"not installed (never downloaded here): {', '.join(missing)}")
    return [m for m in models if m in installed], problems


def dry_run(client: httpx.Client, engine: str, document: str, models: list[str], yield_to: tuple[str, ...]) -> dict:
    """What a run would do, with one temporary chat created and deleted: no model is called."""
    conversation = client.post(f"{engine}/api/conversations", json={"temporary": True})
    conversation.raise_for_status()
    deleted = client.delete(f"{engine}/api/conversations/{conversation.json()['id']}").status_code
    from engine.llm.context.context_builder.tokens import estimate_text_tokens

    return {"engine": engine, "models": models, "short_turns": len(MESSAGES), "long_turns": len(long_turns(document)),
            "document_chars": len(document), "document_tokens_estimate": estimate_text_tokens(document),
            "temporary_chat": {"created": True, "deleted_status": deleted},
            "live_chats_now": len(live_chats(yield_to)) if yield_to else None}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("models", nargs="+")
    parser.add_argument("--engine", default=None, help=f"engine URL (default {ENGINE}; a staging copy: its port)")
    parser.add_argument("--long-tokens", type=int, default=LONG_TOKENS,
                        help="tokens of the pasted document of the long chat (0 = no long chat)")
    parser.add_argument("--think", action="store_true", help="thinking on (default off)")
    parser.add_argument("--yield-to", action="append", default=None, metavar="URL",
                        help="engine whose running chats the bench waits for (default: the live CarlEgid)")
    parser.add_argument("--no-yield", action="store_true", help="do not wait for chats on another engine")
    parser.add_argument("--out", type=Path, help="also write the results to this JSON file")
    parser.add_argument("--dry-run", action="store_true", help="check engine, models and prompts; no model call")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, client: httpx.Client | None = None, ollama: httpx.Client | None = None,
         sleep=time.sleep) -> int:
    args = parse_args(argv)
    engine = (args.engine or ENGINE).rstrip("/")
    yield_to = () if args.no_yield else tuple(args.yield_to or LIVE_ENGINES)
    client = client or httpx.Client(verify=VERIFY, timeout=60)
    ollama = ollama or httpx.Client(timeout=60)
    models, problems = preflight(client, ollama, engine, args.models)
    for problem in problems:
        print(f"conversation_ab: {problem}", file=sys.stderr)
    if not models or any(p.startswith("engine") for p in problems):
        return 2
    document = long_document(args.long_tokens)
    if args.dry_run:
        print(json.dumps(dry_run(client, engine, document, models, yield_to), indent=1))
        return 0
    results = {"engine": engine, "think": args.think, "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "document": {"files": list(LONG_DOCUMENTS), "chars": len(document),
                            "sha256": hashlib.sha256(document.encode()).hexdigest()[:16]},
               "skipped": [m for m in args.models if m not in models], "models": {}}
    for model in models:
        print(f"conversation_ab: {model}", file=sys.stderr, flush=True)
        results["models"][model] = run(model, client, ollama, engine, document, args.think, yield_to, sleep)
        if args.out:                                   # each model saved as soon as it is done
            args.out.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(results, indent=1, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
