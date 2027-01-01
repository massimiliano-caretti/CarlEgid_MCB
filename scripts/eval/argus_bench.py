"""
Argus on its labelled corpus (eval/argus/corpus.jsonl) and on samples of public benchmarks (LOGIC, LogicClimate,
MAFALDA: engine/domains/humanities/argus/public_data.py; scorer of the own corpus: evaluation.py).

    python scripts/eval/argus_bench.py                         # own corpus, lexical layer only, offline, seconds
    python scripts/eval/argus_bench.py --public logic,mafalda --sample 60 --seed 7      # + public samples (lexical)
    python scripts/eval/argus_bench.py --live --limit 8        # the local model (CarlEgid idle only), minutes
    python scripts/eval/argus_bench.py --live --depth fast --no-synthesis --public mafalda --sample 30 --no-corpus

Own corpus: per-technique precision / recall, false alarms on the controls, misses, mirrored-pair symmetry.
Public samples (stratified by gold label, seeded): per dataset label precision / recall, MAFALDA's no-fallacy
texts as controls (false alarms), the labels no Argus technique maps to. --live refuses to start while CarlEgid has
an active chat (GET https://127.0.0.1:8781/api/chat-active) unless --no-idle-check. Metrics to stdout and, with
--out, to a JSON file (the reports included); each finished text is appended to <out>.partial.jsonl.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import ssl
import sys
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))
CORPUS = PROJECT / "eval" / "argus" / "corpus.jsonl"
ACTIVE = "https://127.0.0.1:8781/api/chat-active"


def carlegid_idle() -> bool:
    try:
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        with urllib.request.urlopen(ACTIVE, context=context, timeout=5) as answer:
            return not json.loads(answer.read()).get("conversation_ids")
    except OSError:
        return True                                  # CarlEgid is not running: nobody is chatting


def pick(rows: list[dict], ids: str, limit: int) -> list[dict]:
    if ids:
        wanted = [item.strip() for item in ids.split(",") if item.strip()]
        rows = [row for row in rows if row["id"] in wanted]
    elif limit:                                      # a spread: controls, manipulative, one mirrored pair
        kinds: dict[str, list[dict]] = {}
        for row in rows:
            kinds.setdefault(row["kind"], []).append(row)
        chosen: list[dict] = []
        while len(chosen) < limit and any(kinds.values()):
            for kind in ("manipulative", "neutral", "mirrored", "legitimate"):
                if kinds.get(kind) and len(chosen) < limit:
                    chosen.append(kinds[kind].pop(0))
        rows = chosen
    return rows


def gateway_for(args):
    from engine.core.settings import get_settings
    from engine.domains.humanities.argus.gateway import OllamaGateway
    from engine.llm.backends.ollama_client import OllamaClient

    settings = get_settings()
    model = args.model or settings.argus.model or settings.ollama.default_model
    return OllamaGateway(OllamaClient(settings.ollama.base_url), model, num_ctx=settings.argus.num_ctx)


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--depth", default="full", choices=["full", "fast"])
    parser.add_argument("--no-synthesis", action="store_true", help="live: skip the synthesis call (scores unchanged)")
    parser.add_argument("--arguments", action="store_true", help="live: add the argument pass (argus.argument_pass, its A/B)")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--ids", default="")
    parser.add_argument("--no-corpus", action="store_true", help="only the public samples")
    parser.add_argument("--corpus-file", default=str(CORPUS),
                        help="the labelled texts (also eval/argus/realistic.jsonl: dev + held-out long texts)")
    parser.add_argument("--public", default="", help="comma list: logic, logic_climate, mafalda, ptc, semeval2023")
    parser.add_argument("--public-dir", default="", help="default: <data>/eval/argus_public")
    parser.add_argument("--sample", type=int, default=50, help="texts per public dataset (stratified)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--model", default="")
    parser.add_argument("--threshold", type=int, default=20)
    parser.add_argument("--min-confidence", type=float, default=0.0)
    parser.add_argument("--out", default="")
    parser.add_argument("--no-idle-check", action="store_true")
    return parser.parse_args(argv)


async def main(argv: list[str] | None = None) -> int:
    args = arguments(argv)
    from engine.domains.humanities.argus import evaluation, public_data
    from engine.domains.humanities.argus.pipeline import ArgusConfig

    gateway, depth = None, "lexical"
    if args.live:
        if not args.no_idle_check and not carlegid_idle():
            print("CarlEgid has an active chat: live run refused (try later)", file=sys.stderr)
            return 2
        gateway, depth = gateway_for(args), args.depth
    config = ArgusConfig(synthesis=not args.no_synthesis, argument_pass=args.arguments)
    partial = Path(args.out).with_suffix(".partial.jsonl") if args.out else None

    def keep(row: dict, report: dict) -> None:            # a live run interrupted keeps the texts it finished
        if partial is not None:
            with partial.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"id": row["id"], "report": report}, ensure_ascii=False) + "\n")
        print(f"{row['id']}: score {report['overall_manipulation_score']}, {report['method']['seconds']} s",
              file=sys.stderr, flush=True)

    metrics: dict = {"depth": depth, "model": getattr(gateway, "model", ""), "synthesis": config.synthesis,
                     "argument_pass": config.argument_pass}
    saved: list[dict] = []
    if not args.no_corpus:
        rows = pick(evaluation.load(args.corpus_file), args.ids, args.limit)
        results = await evaluation.run(rows, gateway, depth, config, on_result=keep)
        metrics["corpus"] = evaluation.score(results, args.threshold, args.min_confidence)
        saved += [{"id": row["id"], "report": report} for row, report in results]
    folder = Path(args.public_dir) if args.public_dir else public_data.default_folder()
    for dataset in [name.strip() for name in args.public.split(",") if name.strip()]:
        rows = public_data.sample(public_data.load(dataset, folder), args.sample, args.seed)
        results = await evaluation.run(rows, gateway, depth, config, on_result=keep)
        metrics[dataset] = public_data.score(results, dataset, args.min_confidence or 0.45, args.threshold)
        metrics[dataset]["coverage"] = public_data.coverage(dataset, rows)
        saved += [{"id": row["id"], "report": report} for row, report in results]
    shown = {key: ({k: v for k, v in value.items() if k not in ("per_technique",)} if isinstance(value, dict) else value)
             for key, value in metrics.items()}
    print(json.dumps(shown, ensure_ascii=False, indent=1))
    if args.out:
        Path(args.out).write_text(json.dumps({"metrics": metrics, "reports": saved}, ensure_ascii=False, indent=1),
                                  encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
