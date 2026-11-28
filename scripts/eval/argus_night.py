"""
Argus's night run (the owner, 2026-11-19: after midnight, at most 2 hours). Never started by CarlEgid: the owner (or
the coordinator) launches it.

    python scripts/eval/argus_night.py --estimate               # the plan and its duration, no model used
    python scripts/eval/argus_night.py --model qwen3.5:9b       # the run (resumable: run it again to continue)

What it does, in order, until the HARD CAP (--hours, at most 2; waiting included):
  1. Argus's own labelled corpus (eval/argus/corpus.jsonl, 84 texts, mirrored pairs included) at --depth (fast);
  2. then the public samples (LOGIC, LogicClimate, MAFALDA: stratified, seeded; <data>/eval/argus_public), one text
     of each dataset in turn, as many as fit.
  Before EACH text it waits until CarlEgid has no active chat (GET https://127.0.0.1:8781/api/chat-active ==
  {"conversation_ids": []}); a text that would not finish before the cap is not started (its estimate x 1.5), and
  one that runs past it is cancelled. Each finished text is appended to <out-dir>/results.jsonl (a second run skips
  the texts already there). At the end (also on Ctrl-C) the model is unloaded, the metrics are written to
  <out-dir>/metrics.json and a short summary to eval/results/argus/argus-night-<date>.json.
  The synthesis call is skipped by default (--synthesis to keep it): the scores and the techniques do not use it,
  and it is ~80 % of a text's time (measured 2026-11-19).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from argus_bench import CORPUS, carlegid_idle  # noqa: E402

MAX_HOURS = 2.0
POLL_S = 30
# Seconds per model call on qwen3.5:9b (measured 2026-11-19 on this laptop): a fast-depth call ~ 8 s + 0.12 s per
# word; the synthesis ~ 100 s + 0.1 s per word; the model's first load ~ 15 s
FAST_BASE_S, FAST_PER_WORD_S = 8.0, 0.12
SYNTHESIS_BASE_S, SYNTHESIS_PER_WORD_S = 100.0, 0.1
LOAD_S = 15.0


def estimate_s(words: int, synthesis: bool, chunk_words: int = 450, arguments: bool = False) -> float:
    chunks = max(1, -(-words // chunk_words))
    seconds = (chunks * FAST_BASE_S + FAST_PER_WORD_S * words) * (2 if arguments else 1)   # arguments: one more call per chunk (a guess until measured)
    return seconds + ((SYNTHESIS_BASE_S + SYNTHESIS_PER_WORD_S * words) if synthesis else 0.0)


def plan(args) -> list[dict]:
    """The queue: the own corpus, then the public samples interleaved (each row tagged with its set)."""
    from engine.domains.humanities.argus import evaluation, public_data

    queue = [dict(row, set="corpus") for row in evaluation.load(CORPUS)]
    folder = Path(args.public_dir) if args.public_dir else public_data.default_folder(_settings())
    samples = []
    for name in [item.strip() for item in args.public.split(",") if item.strip()]:
        try:
            rows = public_data.sample(public_data.load(name, folder), args.sample, args.seed)
        except FileNotFoundError:
            print(f"{name}: not found under {folder}, left out", file=sys.stderr)
            continue
        samples.append([dict(row, set=name) for row in rows])
    while any(samples):
        for rows in samples:
            if rows:
                queue.append(rows.pop(0))
    return queue


def _settings():
    from engine.core.settings import get_settings

    return get_settings()


def done_ids(results: Path) -> dict[str, dict]:
    found: dict[str, dict] = {}
    if results.is_file():
        for line in results.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except ValueError:
                continue                                  # a line cut by a hard stop
            found[item["id"]] = item
    return found


def metrics(queue: list[dict], done: dict[str, dict]) -> dict:
    from engine.domains.humanities.argus import evaluation, public_data

    rows = {row["id"]: row for row in queue}
    by_set: dict[str, list] = {}
    for item in done.values():
        if item["id"] in rows and "report" in item:
            by_set.setdefault(item["set"], []).append((rows[item["id"]], item["report"]))
    out: dict = {}
    for name, results in by_set.items():
        out[name] = (evaluation.score(results) if name == "corpus" else public_data.score(results, name))
        out[name].pop("per_technique", None) if name == "corpus" else None
    return out


async def wait_idle(deadline: float) -> bool:
    while time.monotonic() < deadline:
        if carlegid_idle():
            return True
        await asyncio.sleep(POLL_S)
    return False


async def run(args) -> int:
    from engine.domains.humanities.argus.gateway import OllamaGateway
    from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse
    from engine.llm.backends.ollama_client import OllamaClient

    hours = min(MAX_HOURS, max(0.05, args.hours))
    started, deadline = time.monotonic(), time.monotonic() + hours * 3600
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = out_dir / "results.jsonl"
    queue, done = plan(args), done_ids(results)
    settings = _settings()
    model = args.model or settings.argus.model or settings.ollama.default_model
    client = OllamaClient(settings.ollama.base_url)
    gateway = OllamaGateway(client, model, num_ctx=settings.argus.num_ctx)
    config = ArgusConfig(synthesis=args.synthesis, argument_pass=args.arguments)
    reason, ran = "queue finished", 0
    try:
        for row in queue:
            if row["id"] in done:
                continue
            words = len(row["text"].split())
            need = estimate_s(words, args.synthesis, arguments=args.arguments) * 1.5
            if time.monotonic() + need > deadline:
                reason = "hard cap reached"
                break
            if not await wait_idle(deadline - need):
                reason = "CarlEgid busy until the cap"
                break
            gateway.calls = []
            clock = time.monotonic()
            try:
                report = await asyncio.wait_for(analyse(row["text"], gateway, config=config, depth=args.depth,
                                                        language=row.get("lang", "")), deadline - time.monotonic())
            except asyncio.TimeoutError:
                reason = "hard cap reached (a text cancelled)"
                break
            report["method"]["eval_seconds"] = round(time.monotonic() - clock, 2)
            item = {"id": row["id"], "set": row["set"], "report": report}
            with results.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            done[row["id"]] = item
            ran += 1
            print(f"{row['id']}: {report['overall_manipulation_score']}/100, {report['method']['eval_seconds']} s",
                  file=sys.stderr, flush=True)
    except (KeyboardInterrupt, asyncio.CancelledError):
        reason = "interrupted"
    finally:
        try:
            await client.unload_model(model)
        except Exception as exc:                          # never lose the results for an unload
            print(f"model not unloaded: {exc}", file=sys.stderr)
        await client.aclose()
    measured = metrics(queue, done)
    summary = {"date": datetime.now().isoformat(timespec="seconds"), "model": model, "depth": args.depth,
               "synthesis": args.synthesis, "argument_pass": args.arguments, "hours_cap": hours, "stopped": reason, "texts_this_run": ran,
               "texts_done": len(done), "texts_planned": len(queue),
               "minutes": round((time.monotonic() - started) / 60, 1), "metrics": measured}
    (out_dir / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    short = Path(args.summary_dir) / f"argus-night-{datetime.now():%Y-%m-%d}.json"
    short.parent.mkdir(parents=True, exist_ok=True)
    short.write_text(json.dumps(_short(summary), ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(_short(summary), ensure_ascii=False, indent=1))
    return 0


def _short(summary: dict) -> dict:
    """The headline numbers only (the full metrics stay in data/results/argus-night/metrics.json)."""
    rows = {}
    for name, value in summary["metrics"].items():
        if name == "corpus":
            rows[name] = {"texts": value["texts"], "micro": value["micro"], "controls": value["controls"],
                          "manipulative": {k: value["manipulative"][k] for k in ("mean_score", "detection_rate")},
                          "mirrored": value["mirrored"], "asymmetric_cost_per_text": value["asymmetric_cost_per_text"],
                          "seconds": value["seconds"]}
        else:
            rows[name] = {k: value[k] for k in ("texts", "micro", "hit_rate", "controls")}
    return {key: value for key, value in summary.items() if key != "metrics"} | {"results": rows}


def estimate(args) -> int:
    queue = plan(args)
    hours = min(MAX_HOURS, max(0.05, args.hours))
    budget, used, fits = hours * 3600, LOAD_S, {}
    total_by_set: dict[str, float] = {}
    for row in queue:
        seconds = estimate_s(len(row["text"].split()), args.synthesis, arguments=args.arguments)
        total_by_set[row["set"]] = total_by_set.get(row["set"], 0.0) + seconds
        if used + seconds <= budget:
            used += seconds
            fits[row["set"]] = fits.get(row["set"], 0) + 1
    planned = {name: sum(1 for row in queue if row["set"] == name) for name in total_by_set}
    print(json.dumps({"model_call_rates": {"fast_s": f"{FAST_BASE_S} + {FAST_PER_WORD_S}/word",
                                           "synthesis": args.synthesis},
                      "cap_hours": hours, "planned_texts": planned,
                      "minutes_for_everything": round((LOAD_S + sum(total_by_set.values())) / 60, 1),
                      "texts_that_fit_in_the_cap": fits, "minutes_used_by_them": round(used / 60, 1),
                      "note": "waiting for CarlEgid to be idle comes on top, inside the cap"}, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Argus night run (hard cap, resumable)")
    parser.add_argument("--estimate", action="store_true", help="print the plan and its duration; no model")
    parser.add_argument("--hours", type=float, default=MAX_HOURS, help=f"hard cap, at most {MAX_HOURS}")
    parser.add_argument("--model", default="")
    parser.add_argument("--depth", default="fast", choices=["fast", "full"])
    parser.add_argument("--synthesis", action="store_true", help="keep the synthesis call (slow)")
    parser.add_argument("--arguments", action="store_true",
                        help="add the argument pass (argus.argument_pass); give it its own --out-dir for the A/B")
    parser.add_argument("--public", default="mafalda,logic,logic_climate")
    parser.add_argument("--public-dir", default="")
    parser.add_argument("--sample", type=int, default=150, help="texts per public dataset (stratified, seeded)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--out-dir", default=str(PROJECT / "data" / "results" / "argus-night"))
    parser.add_argument("--summary-dir", default=str(PROJECT / "eval" / "results" / "argus"))
    args = parser.parse_args(argv)
    return estimate(args) if args.estimate else asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())
