"""
TM-7: a live model's choice of tool with CarlEgid's real tool definitions (natural requests, ambiguity, requests that
need no tool, the five flat domain tools, the catalogue-on-demand flow of find_tools "<tool> <operation>").

tool_selector_eval.py / tool_search_eval.py measure the selection offline; this harness asks a model. For each case
of eval/tool_choice/cases.jsonl (written before any run) it builds the turn's tool list the way a chat turn does
(ToolSelector.select on the request, the registry's tools with the settings' variants; a flat case adds its domain
tools), sends ONE request to Ollama's /api/chat (the definitions through provider_tools, temperature 0, a fixed
seed, no thinking unless --think), and scores the model's first reply:

  hit           the first tool call is an accepted tool (ambiguous: either of its two)
  alternative   ambiguous only: the hit is the second accepted tool
  found         the first call is find_tools and its query reaches an accepted tool: names it first ("<tool>
                <operation>", the catalogue detail) or has it in find_tools' first results (tool_search.py)
  reached       hit or found (the request is on its way)
  false_call    no_tool only: any tool call
  no_call       a tool case answered without calling a tool
  unknown       the call names a tool that was not offered (a made-up name)
  args_valid    the hit's arguments pass the engine's strict check (arguments.tool_argument_check: the operation
                catalogue's per-operation schema included)
  offered       an accepted tool is in the list the turn starts with
  ms            wall time of the request; prompt_tokens / eval_tokens from Ollama

No engine runs and no chat is sent to CarlEgid: the tool definitions are read in process and the model is called
directly. The selection's semantic extras need the embedding model through Ollama, placed as the engine places it
(performance.embedding_device: the copy CarlEgid already holds is used, not reloaded; --no-dense: base and keywords
only), with the description embeddings copied from --embeddings-cache (read only). --extras core is the CORE arm of
the tool-count A/B (I217 M0 e): the base set alone, as a turn with tool_extras "core" gets it (no keyword and no
semantic extra; a flat case still adds its domain tools); full (default) = the selection as before. The GPU is shared: the run does not start, and stops between cases, while a chat is
in progress on CarlEgid (GET /api/chat-active/all, as scripts/training/lora_backend_bench.py), stops after
--max-minutes, and unloads the model afterwards when it was not loaded before. Run it under the GPU lock.

    python scripts/eval/tool_choice_live_eval.py --validate
    python scripts/eval/tool_choice_live_eval.py --model qwen3.5:4b [--kind natural,no_tool] [--limit N]
        [--no-dense] [--think] [--extras core|full] [--max-minutes 9] [--json out.json]
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import re
import shutil
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

CASES = ROOT / "eval" / "tool_choice" / "cases.jsonl"
EMBEDDINGS = ROOT / "data" / "cache" / "tool_embeddings.npz"
KINDS = ("natural", "ambiguous", "no_tool", "flat", "catalogue")
# The five tools whose model-facing schema shows only argument names (TM-6 report section 8): domain tools, made
# here as a domain run makes them (outside the registry)
FLAT_TOOLS = {
    "business_calc": "engine.domains.professional.business.main_tools:BusinessCalcTool",
    "business_crm": "engine.domains.professional.business.tools:BusinessCrmTool",
    "fin_rates": "engine.domains.professional.finance.tools:FinRatesTool",
    "legal_source": "engine.domains.professional.legal.tools:LegalSourceTool",
    "legal_employment": "engine.domains.professional.legal.tools:LegalEmploymentTool",
}
SYSTEM = ("You are CarlEgid, a local assistant on the user's computer. You have tools: call one only when the "
          "request needs it (files, the web, the computer, programs, data, media, the user's accounts); answer "
          "directly when your own knowledge is enough. If a capability you need is not among your tools, use "
          "find_tools. Answer in the user's language.")
OPTIONS = {"temperature": 0, "seed": 7, "num_ctx": 16384, "num_predict": 512}
CHECK_CHATS_EVERY = 1        # cases between two checks of the chats in progress (a local GET: every case)


# --------------------------------------------------------------------------- #
# Cases
# --------------------------------------------------------------------------- #

def load_cases(path: Path = CASES) -> list[dict]:
    cases = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                cases.append(json.loads(line))
            except json.JSONDecodeError as exc:
                cases.append({"_error": f"line {number}: {exc}"})
    return cases


def validate(cases: list[dict], known: set[str]) -> list[str]:
    """What is wrong with the cases ([] = fine): ids, kinds, accepted tools, the shape of each kind."""
    problems, seen = [], set()
    for number, case in enumerate(cases, 1):
        if "_error" in case:
            problems.append(case["_error"])
            continue
        label = case.get("id") or f"line {number}"
        if not case.get("id") or case["id"] in seen:
            problems.append(f"{label}: missing or duplicate id")
        seen.add(case.get("id"))
        kind, accept = case.get("kind"), case.get("accept")
        if kind not in KINDS:
            problems.append(f"{label}: unknown kind {kind!r}")
        if not str(case.get("request") or "").strip():
            problems.append(f"{label}: no request")
        if case.get("lang") not in ("it", "en"):
            problems.append(f"{label}: lang must be it or en")
        if not isinstance(accept, list):
            problems.append(f"{label}: accept must be a list")
            continue
        expected = {"no_tool": 0, "ambiguous": 2}.get(kind, 1)
        if len(accept) != expected:
            problems.append(f"{label}: a {kind} case accepts {expected} tool(s), not {len(accept)}")
        extra = case.get("extra_tools") or []
        if kind == "flat" and not set(accept) <= set(extra):
            problems.append(f"{label}: a flat case offers its tool in extra_tools")
        for name in [*accept, *extra]:
            if name not in known:
                problems.append(f"{label}: unknown tool {name!r}")
    return problems


def counts(cases: list[dict]) -> dict[str, int]:
    return {kind: sum(1 for case in cases if case.get("kind") == kind) for kind in KINDS}


# --------------------------------------------------------------------------- #
# The turn's tools
# --------------------------------------------------------------------------- #

def flat_tool(name: str):
    module, _, attribute = FLAT_TOOLS[name].partition(":")
    return getattr(importlib.import_module(module), attribute)()


class Toolset:
    """The registry, the selector and the flat tools, with the settings' variants (tool_variants.py)."""

    def __init__(self, settings, selector, registry, extras: str = "full"):
        from engine.tools.framework.tool_variants import apply_variants, sync_tool_variants

        self.settings, self.selector, self.registry = settings, selector, registry
        self.extras = extras                        # full | core: the arm of the tool-count A/B (selector.extras_mode)
        sync_tool_variants(SimpleNamespace(settings=settings, tools=registry))
        self.flat = {name: flat_tool(name) for name in FLAT_TOOLS}
        apply_variants(self.flat.values(), settings)

    def known(self) -> set[str]:
        return {tool.name for tool in self.registry.all()} | set(self.flat)

    def get(self, name: str):
        return self.flat.get(name) or self.registry.get(name)

    async def offered(self, case: dict) -> list:
        options = {"extras": "core"} if self.extras == "core" else {}       # full: the call exactly as before
        tools = await self.selector.select(case["request"], computer_access=True, **options)
        names = {tool.name for tool in tools}
        return tools + [self.flat[name] for name in case.get("extra_tools") or [] if name not in names]


def wire_tools(tools: list) -> list[dict]:
    """The definitions as Ollama receives them from the engine (OllamaClient._chat_payload)."""
    from engine.llm.backends.schema_subset import OLLAMA, provider_tools

    return provider_tools([tool.schema() for tool in tools], OLLAMA)


# --------------------------------------------------------------------------- #
# The model
# --------------------------------------------------------------------------- #

def _post(base_url: str, path: str, payload: dict, timeout: float) -> dict:
    request = urllib.request.Request(base_url.rstrip("/") + path, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _get(base_url: str, path: str, timeout: float = 10) -> dict:
    with urllib.request.urlopen(base_url.rstrip("/") + path, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def ollama_chat(base_url: str, timeout: float = 300) -> Callable[[dict], dict]:
    """payload -> Ollama's /api/chat answer (stream off)."""
    return lambda payload: _post(base_url, "/api/chat", payload, timeout)


def chat_payload(model: str, request: str, tools: list[dict], think: bool) -> dict:
    return {"model": model, "stream": False, "think": think, "keep_alive": "5m", "options": dict(OPTIONS),
            "tools": tools, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": request}]}


def tool_calls(answer: dict) -> list[tuple[str, Any]]:
    """[(name, arguments)] of the answer's tool calls (arguments as a dict when they are JSON)."""
    calls = []
    for call in (answer.get("message") or {}).get("tool_calls") or []:
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                pass
        calls.append((str(function.get("name") or ""), arguments))
    return calls


# --------------------------------------------------------------------------- #
# Scoring
# --------------------------------------------------------------------------- #

def find_tools_reaches(query: str, accept: list[str], index) -> bool:
    """find_tools' query names an accepted tool first ("<tool> <operation>") or finds it in its first results."""
    from engine.agents.tool_choice import tool_search

    words = [word for word in re.split(r"[\s.:/,]+", str(query or "").strip()) if word]
    if words and words[0] in accept:
        return True
    return index is not None and any(name in accept for name in
                                     tool_search.ranked(index.scores(str(query)))[:tool_search.MAX_RESULTS])


def score(case: dict, answer: dict, offered: list, toolset, index, ms: float) -> dict:
    from engine.tools.framework.arguments import tool_argument_check

    accept = case["accept"]
    calls = tool_calls(answer)
    names = {tool.name for tool in offered}
    first, arguments = calls[0] if calls else (None, None)
    row = {"id": case["id"], "kind": case["kind"], "lang": case["lang"], "first": first, "calls": len(calls),
           "offered": any(name in names for name in accept), "offered_count": len(offered), "ms": round(ms),
           "prompt_tokens": answer.get("prompt_eval_count"), "eval_tokens": answer.get("eval_count")}
    row["hit"] = first in accept
    row["alternative"] = case["kind"] == "ambiguous" and row["hit"] and first != accept[0]
    row["found"] = first == "find_tools" and isinstance(arguments, dict) and find_tools_reaches(
        arguments.get("query"), accept, index)
    row["reached"] = row["hit"] or row["found"]
    row["false_call"] = case["kind"] == "no_tool" and bool(calls)
    row["no_call"] = case["kind"] != "no_tool" and not calls
    row["unknown"] = first is not None and first not in names
    row["args_valid"] = None
    if row["hit"]:
        check = tool_argument_check(toolset.get(first), arguments, strict=True)
        row["args_valid"] = not check.malformed and not check.violations
        if not row["args_valid"]:
            row["violations"] = (check.violations or ["not a JSON object"])[:3]
    if first is not None:
        row["arguments"] = arguments
    return row


def _rate(rows: list[dict], key: str) -> float | None:
    values = [row[key] for row in rows if row.get(key) is not None]
    return round(sum(bool(v) for v in values) / len(values), 3) if values else None


def summarize(rows: list[dict]) -> dict:
    summary: dict[str, Any] = {"cases": len(rows)}
    for kind in KINDS:
        part = [row for row in rows if row["kind"] == kind]
        if not part:
            continue
        if kind == "no_tool":
            summary[kind] = {"cases": len(part), "false_call": _rate(part, "false_call"),
                             "called": sorted({row["first"] for row in part if row["first"]})}
            continue
        summary[kind] = {"cases": len(part), **{key: _rate(part, key) for key in (
            "hit", "found", "reached", "no_call", "unknown", "args_valid", "offered")}}
        if kind == "ambiguous":
            summary[kind]["alternative"] = _rate(part, "alternative")
        summary[kind]["misses"] = [row["id"] for row in part if not row["reached"]]
    latencies = sorted(row["ms"] for row in rows)
    if latencies:
        summary["ms_median"] = latencies[len(latencies) // 2]
        summary["ms_p90"] = latencies[min(len(latencies) - 1, int(len(latencies) * 0.9))]
    tokens = [row["prompt_tokens"] for row in rows if row.get("prompt_tokens")]
    if tokens:
        summary["prompt_tokens_mean"] = round(statistics.mean(tokens))
    return summary


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #

def chats_in_progress() -> list:
    """CarlEgid's chats in progress (none when it is not running): the shared-GPU check of the training bench."""
    from scripts.training.lora_backend_bench import chats_active

    return chats_active()


async def run(cases: list[dict], toolset, chat: Callable[[dict], dict], model: str, think: bool = False,
              index=None, deadline: float | None = None, busy: Callable[[], list] = lambda: [],
              log: Callable[[str], None] = print) -> dict:
    rows, stopped = [], ""
    for number, case in enumerate(cases):
        if deadline is not None and time.monotonic() > deadline:
            stopped = f"time limit after {number} cases"
            break
        if number and number % CHECK_CHATS_EVERY == 0 and busy():
            stopped = f"a chat started on CarlEgid after {number} cases"
            break
        offered = await toolset.offered(case)
        payload = chat_payload(model, case["request"], wire_tools(offered), think)
        started = time.perf_counter()
        try:
            answer = await asyncio.to_thread(chat, payload)
        except Exception as exc:                    # one failed request is a row, not the end of the run
            answer = {"error": str(exc)[:200]}
        row = score(case, answer, offered, toolset, index, (time.perf_counter() - started) * 1000)
        if "error" in answer:
            row["error"] = answer["error"]
        rows.append(row)
        log(f"{case['id']:4} {case['kind']:9} -> {row['first'] or '(no call)':24} "
            f"{'ok' if (row['reached'] if case['kind'] != 'no_tool' else not row['false_call']) else '--'} "
            f"{row['ms']} ms")
    return {"model": model, "think": think, "complete": not stopped and len(rows) == len(cases), "stopped": stopped,
            "summary": summarize(rows), "rows": rows}


async def build_toolset(dense: bool, embeddings: Path, folder: Path, extras: str = "full"):
    from engine.agents.tool_choice import tool_search
    from engine.agents.tool_choice.tool_selector import ToolSelector
    from engine.core.settings.loading import get_settings
    from engine.tools.framework.registry import ToolRegistry

    settings = get_settings()
    registry = ToolRegistry()
    cache = folder / "tool_embeddings.npz"
    if dense and embeddings.is_file():
        shutil.copy(embeddings, cache)              # the engine's cache is only read
    if dense:
        from engine.llm.backends.ollama_client import OllamaClient

        client = OllamaClient(settings.ollama.base_url)
        # the engine's own placement (performance.embedding_device, "auto"): the embedding model CarlEgid already
        # holds is used where it is, never reloaded elsewhere under the live engine
        client.embedding_device = getattr(getattr(settings, "performance", None), "embedding_device", "auto") or "auto"
    else:
        client = SimpleNamespace(embed=_no_embeddings)
    selector = ToolSelector(registry, client, settings.memory.embedding_model, cache_path=cache)
    toolset = Toolset(settings, selector, registry, extras)
    index = tool_search.LexicalIndex((d.name, d.description) for d in (t.definition() for t in registry.all()))
    return toolset, index, settings


async def _no_embeddings(model, texts):
    raise RuntimeError("no embeddings (--no-dense)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--validate", action="store_true", help="check the case file only (no model)")
    parser.add_argument("--model", default="")
    parser.add_argument("--kind", default="", help="comma-separated kinds")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-dense", action="store_true")
    parser.add_argument("--embeddings-cache", type=Path, default=EMBEDDINGS)
    parser.add_argument("--think", action="store_true")
    parser.add_argument("--extras", choices=("full", "core"), default="full",
                        help="tool extras of every case: full = keyword + semantic extras (as a turn today), core = the "
                             "base set alone (the CORE arm of the tool-count A/B)")
    parser.add_argument("--max-minutes", type=float, default=9.0)
    parser.add_argument("--keep-loaded", action="store_true", help="do not unload the model afterwards")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args(argv)
    cases = load_cases(args.cases)
    if args.kind:
        wanted = set(args.kind.split(","))
        cases = [case for case in cases if case.get("kind") in wanted]
    if args.limit:
        cases = cases[:args.limit]
    with tempfile.TemporaryDirectory() as folder:
        toolset, index, settings = asyncio.run(build_toolset(not args.no_dense, args.embeddings_cache, Path(folder),
                                                             args.extras))
        problems = validate(cases, toolset.known())
        if problems or args.validate:
            print("\n".join(problems) or f"{len(cases)} cases, valid: {counts(cases)}")
            return 1 if problems else 0
        if not args.model:
            parser.error("--model is needed for a live run")
        busy = chats_in_progress()
        if busy:
            print(f"not started: {len(busy)} chat(s) in progress on CarlEgid")
            return 3
        base_url = settings.ollama.base_url
        loaded = {item.get("name") for item in _get(base_url, "/api/ps").get("models") or []}
        deadline = time.monotonic() + args.max_minutes * 60
        try:
            result = asyncio.run(run(cases, toolset, ollama_chat(base_url), args.model, args.think, index, deadline,
                                     chats_in_progress))
        finally:
            if not args.keep_loaded and args.model not in loaded:
                try:
                    _post(base_url, "/api/generate", {"model": args.model, "keep_alive": 0}, 60)
                except Exception as exc:
                    print(f"model not unloaded: {exc}")
    result["dense"] = not args.no_dense
    result["extras"] = args.extras
    print(json.dumps(result["summary"], indent=1))
    if result["stopped"]:
        print(f"stopped: {result['stopped']}")
    if args.json:
        args.json.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
