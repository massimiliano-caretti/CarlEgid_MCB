"""
The F009 corpus (bench/language_fidelity/cases.json): do the model passes that the rule detectors trigger keep the
person's language and the form of the text, and lose nothing?

Two modes:
  passes  each case's draft (a drifted English answer, an unfaithful rewrite) goes through the rule detector and, when
          it fires, through the SAME model pass a chat turn would make: the note of language_check (asked again in
          the person's language), the last-resort translation (language_check.TRANSLATE) and the rewrite note of
          rewrite_fidelity, sent straight to an Ollama model. Measures the passes themselves, every time.
  chat    each case as a real turn through a CarlEgid engine's chat API (a STAGING copy: docs/STAGING.md), with
          agent.answer_language_check on in that copy: the natural drift is rarer, so this measures the end result.
          Temporary chats; web tools allowed once, every other permission denied.

Scores per case: the language of the answer (language_check.spoken) = the case's language; the numbers of the draft
(or of the source text, for a rewrite) kept and none added; for a rewrite also rewrite_fidelity.changes() of the
result (empty = counts and voice kept) and the share of the source's content stems kept. The failures are worth a
manual read: the scores are rules, not a judge.

    python scripts/eval/language_fidelity_corpus.py passes [--model qwen3.5:4b] [--ollama http://127.0.0.1:11434]
    python scripts/eval/language_fidelity_corpus.py chat --engine https://127.0.0.1:8783 [--token-file F]
    ... [--only it-weather,rw-it-voice] [--out results.json]

The live engine's ports (8780, and 8770-8779) are refused in chat mode: these turns write chats. The GPU is shared:
before every case the run checks the live engine (--live, read only) and stops, keeping what it has, while a chat
is in progress there (exit code 3).
"""

from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "scripts" / "release"))

from engine.agents.loop import final_rewrites, language_check, rewrite_fidelity  # noqa: E402

CASES = ROOT / "bench" / "language_fidelity" / "cases.json"
REFUSED_PORTS = {8780, *range(8770, 8780)}
WEB_TOOLS = {"web_search", "fetch_webpage", "weather"}
SYSTEM = "You are CarlEgid, a helpful assistant."
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
STEM_WORD = re.compile(r"[a-zà-ÿ]{5,}")
LIVE = "127.0.0.1:8780"


class LiveChat(Exception):
    """A chat started on the live engine: the shared GPU is given back."""


def live_chats(host: str) -> list:
    """The chats in progress on the live engine (read only), over https or plain http; [] when it does not answer."""
    context = ssl._create_unverified_context()              # the engine's own self-signed certificate, local only
    for scheme in ("https", "http"):
        try:
            with urllib.request.urlopen(f"{scheme}://{host}/api/chat-active/all", timeout=10,
                                        context=context) as response:
                return list(json.loads(response.read()).get("conversation_ids") or [])
        except urllib.error.URLError as exc:
            if scheme == "https" and isinstance(exc.reason, ssl.SSLError):
                continue                                    # a plain-http engine: asked again over http
            return []
        except (OSError, ValueError):
            return []
    return []


def guard(host: str | None) -> None:
    chats = live_chats(host) if host else []
    if chats:
        raise LiveChat(f"a chat is in progress on the live engine ({len(chats)}): stopped, the GPU given back")


def load_cases(only: set[str] | None = None) -> list[dict]:
    data = json.loads(CASES.read_text(encoding="utf-8"))
    cases = [{**case, "kind": "language"} for case in data["language"]]
    cases += [{**case, "kind": "rewrite"} for case in data["rewrite"]]
    return [case for case in cases if not only or case["id"] in only]


# --------------------------------------------------------------------------- #
# Scores
# --------------------------------------------------------------------------- #

def numbers(text: str) -> set[str]:
    """The numbers of a text, written one way (1.250 / 1,250 -> 1250; 91,4 -> 91.4)."""
    found = set()
    for raw in NUMBER.findall(text or ""):
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):          # a thousands separator
            found.add(re.sub(r"[.,]", "", raw))
        else:
            found.add(raw.replace(",", "."))
    return found


def stems(text: str) -> set[str]:
    return {word[:5] for word in STEM_WORD.findall((text or "").lower())}


def language_of(text: str) -> str:
    return language_check.spoken(language_check._own_words(text or "")) or "?"


def score(case: dict, answer: str, reference: str) -> dict[str, Any]:
    """reference: the text whose numbers must survive (the draft, or the rewrite's source)."""
    row: dict[str, Any] = {"language": language_of(answer), "language_ok": language_of(answer) == case["language"],
                           "numbers_lost": sorted(numbers(reference) - numbers(answer)),
                           "numbers_added": sorted(numbers(answer) - numbers(reference) - numbers(case["message"]))}
    if case["kind"] == "rewrite":
        source = rewrite_fidelity.source_of(case["message"])
        row["changes"] = rewrite_fidelity.changes(answer, case["message"])
        row["stem_overlap"] = round(len(stems(source) & stems(answer)) / max(1, len(stems(source))), 2)
    row["ok"] = bool(row["language_ok"] and not row["numbers_lost"] and not row["numbers_added"]
                     and not row.get("changes"))
    return row


# --------------------------------------------------------------------------- #
# passes: the notes and the translation, straight to Ollama
# --------------------------------------------------------------------------- #

def ollama_chat(base: str, model: str, messages: list[dict], options: dict | None = None) -> str:
    body = {"model": model, "messages": messages, "stream": False, "think": False, "keep_alive": "2m",
            "options": options or {"seed": 3}}
    request = urllib.request.Request(f"{base}/api/chat", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=600) as response:
        return ((json.loads(response.read()).get("message") or {}).get("content") or "").strip()


def run_passes(cases: list[dict], base: str, model: str, rows: list[dict], live: str | None) -> list[dict]:
    for case in cases:
        guard(live)
        request = case["message"]
        row: dict[str, Any] = {"id": case["id"], "kind": case["kind"], "expected": case["language"]}
        if case["kind"] == "language":
            draft = case["drifted_draft"]
            row["detector"] = language_check.wrong_language(request, draft, "it")
            asked = case["language"]
            note = (language_check.NOTE_AGAIN[asked].format(request=" ".join(request.split())[:language_check.REQUEST_CHARS])
                    if asked in language_check.NOTE_AGAIN else language_check.NOTE)
            started = time.monotonic()
            again = ollama_chat(base, model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": request},
                                              {"role": "system", "content": final_rewrites.silent(note, draft)}])
            row["asked_again"] = {**score(case, again, draft), "seconds": round(time.monotonic() - started, 1),
                                  "text": again[:800]}
            started = time.monotonic()
            system = language_check.TRANSLATE.format(language=language_check.NAMES[asked])
            translated = ollama_chat(base, model, [{"role": "system", "content": system},
                                                   {"role": "user", "content": draft}],
                                     {"temperature": 0.2, "seed": 0, "num_predict": max(400, len(draft))})
            row["translated"] = {**score(case, translated, draft), "seconds": round(time.monotonic() - started, 1),
                                 "text": translated[:800]}
        else:
            draft = case["unfaithful_draft"]
            problems = rewrite_fidelity.changes(draft, request)
            row["detector"] = problems
            if problems:
                note = final_rewrites.silent(rewrite_fidelity.NOTE.format(problems=" and ".join(problems)), draft)
                started = time.monotonic()
                again = ollama_chat(base, model, [{"role": "system", "content": SYSTEM},
                                                  {"role": "user", "content": request},
                                                  {"role": "system", "content": note}])
                row["rewritten"] = {**score(case, again, rewrite_fidelity.source_of(request)),
                                    "seconds": round(time.monotonic() - started, 1), "text": again[:900]}
        rows.append(row)
        print(f"  {case['id']}: done", file=sys.stderr)
    return rows


# --------------------------------------------------------------------------- #
# chat: real turns through a staging engine
# --------------------------------------------------------------------------- #

def withdrawn_drafts(events: list[dict]) -> list[str]:
    """The answers withdrawn during the turn (their streamed tokens), in order."""
    drafts, current = [], []
    for event in events:
        kind = event.get("type")
        if kind == "message_start":
            current = []
        elif kind == "token":
            current.append(str(event.get("text") or ""))
        elif kind == "message_withdrawn":
            drafts.append("".join(current).strip())
            current = []
    return drafts


def run_chat(cases: list[dict], engine: str, token: str | None, rows: list[dict], live: str | None) -> list[dict]:
    from smoke_live import HttpTransport, Turn

    port = urlparse(engine).port
    if port in REFUSED_PORTS:
        raise SystemExit(f"port {port}: the live engine is never used by this corpus (its turns write chats)")
    transport = HttpTransport(engine, token=token, turn_timeout=420)
    for case in cases:
        guard(live)
        status, chat = transport.call("POST", "/api/conversations", {"temporary": True, "title": f"F009 {case['id']}"})
        if status != 200:
            rows.append({"id": case["id"], "error": f"chat not created: {status} {chat}"})
            continue

        def on_event(event: dict) -> None:
            if event.get("type") == "permission_request" and event.get("request_id"):
                decision = "allow_once" if event.get("tool") in WEB_TOOLS else "deny"
                transport.call("POST", f"/api/permissions/{event['request_id']}", {"decision": decision})

        body = {"conversation_id": chat["id"], "message": case["message"], "language": "it", "think": False,
                "freeze_memory": True, "self_note": False}           # a test turn: nothing learned, no self note
        started = time.monotonic()
        status, events, detail = transport.stream("POST", "/api/chat", body, on_event)
        turn = Turn(status, events, detail)
        answer = turn.answer
        reference = case["message"] if case["kind"] == "language" else rewrite_fidelity.source_of(case["message"])
        row = {"id": case["id"], "kind": case["kind"], "expected": case["language"],
               "seconds": round(time.monotonic() - started, 1), "status": status, "errors": turn.errors,
               "tools": [str(e.get("name")) for e in turn.kinds("tool_call")],
               "withdrawn": [{"language": language_of(d), "text": d[:600]} for d in withdrawn_drafts(events)],
               **score(case, answer, reference), "answer": answer[:1500]}
        if case["kind"] == "language":            # a weather or web answer brings its own numbers: not a loss
            row.pop("numbers_lost")
            row.pop("numbers_added")
            row["ok"] = row["language_ok"]
        rows.append(row)
        print(f"  {case['id']}: {row['language']} {'ok' if row['ok'] else 'CHECK'}", file=sys.stderr)
    return rows


def summary(rows: list[dict]) -> dict[str, Any]:
    def share(items: list[bool]) -> str:
        return f"{sum(items)}/{len(items)}"

    out: dict[str, Any] = {"cases": len(rows)}
    for key in ("asked_again", "translated", "rewritten"):
        scored = [row[key] for row in rows if isinstance(row.get(key), dict)]
        if scored:
            out[key] = {"language_ok": share([s["language_ok"] for s in scored]),
                        "nothing_lost": share([not s["numbers_lost"] and not s["numbers_added"] for s in scored]),
                        "all_ok": share([s["ok"] for s in scored])}
    chat = [row for row in rows if "language_ok" in row]
    if chat:
        out["chat"] = {"language_ok": share([row["language_ok"] for row in chat]),
                       "all_ok": share([row["ok"] for row in chat]),
                       "withdrawn_turns": sum(bool(row.get("withdrawn")) for row in chat)}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("passes", "chat"))
    parser.add_argument("--model", default="qwen3.5:4b", help="passes: the Ollama model (default: %(default)s)")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--engine", help="chat: a STAGING engine's URL (e.g. https://127.0.0.1:8783)")
    parser.add_argument("--token-file", help="chat: a file holding that engine's API token")
    parser.add_argument("--only", default="", help="comma-separated case ids")
    parser.add_argument("--out", help="write the rows and the summary to this JSON file")
    parser.add_argument("--live", default=LIVE, help="the live engine checked for chats in progress before every case "
                                                     "(host:port, read only; '' = no check; default: %(default)s)")
    args = parser.parse_args(argv)
    cases = load_cases({c.strip() for c in args.only.split(",") if c.strip()} or None)
    if args.mode == "chat" and not args.engine:
        parser.error("chat needs --engine (a staging copy)")
    rows: list[dict] = []
    stopped = ""
    try:
        if args.mode == "chat":
            token = Path(args.token_file).read_text(encoding="utf-8").strip() if args.token_file else None
            run_chat(cases, args.engine, token, rows, args.live or None)
        else:
            run_passes(cases, args.ollama.rstrip("/"), args.model, rows, args.live or None)
    except LiveChat as exc:
        stopped = str(exc)
        print(stopped, file=sys.stderr)
    result = {"mode": args.mode, "model": args.model if args.mode == "passes" else None, "rows": rows,
              "summary": summary(rows), "stopped": stopped}
    if args.out:
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result["summary"], indent=1))
    return 3 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
