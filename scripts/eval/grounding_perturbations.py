"""
Q16-RAG-a: does the document check (engine/knowledge/grounding.py) catch a statement the documents do NOT support, and
does it leave the true ones alone? Measured independently of the check itself, offline, on the CPU lexical stage (no
embedding model: the stage every answer goes through first).

    python scripts/eval/grounding_perturbations.py --write      (re)build bench/rag_qa/perturbations.json
    python scripts/eval/grounding_perturbations.py              measure: recall per kind, false flags, precision
    python scripts/eval/grounding_perturbations.py --nli [--split dev|held-out] [--nli-model DIR]
                                                                the same with the NLI stage on (knowledge.claim_nli),
                                                                beside it off, with its latency

The true set: the 35 reference answers of bench/rag_qa/judge.json (written by hand from the fixture documents, before
any answer was scored), each checked against the sections of its question's expected documents, as
scripts/bench/run_rag_bench.py does (static and generated fixtures). A sentence the check flags there is a FALSE flag.
The perturbation set (built once from those answers by fixed rules, then frozen in perturbations.json; expected
"unsupported"): a number swapped for another number of the same documents, a unit changed, a negation added, an
entity swapped for another entity of the documents, two numbers or entities swapped (a relation reversed). Each
perturbed sentence is checked inside its whole answer (the other sentences stay true); it counts as caught when the
check flags that sentence.
Caveat: the rules of engine/knowledge/claim_support.py were written while looking at this set (there is no held-out
set yet), so its recall is in-sample; a set built from other documents would measure it out of sample.

The splits of the NLI stage (RAG-NLI, engine/knowledge/claim_nli.py): its premises and thresholds were frozen on the
development split (the questions with an odd number: their true sentences and their perturbations) and are reported on
the held-out split (even numbers), never tuned there. Its latency: the seconds of each answer's one batched request
(median / p95), and per claim that time divided by the claims it read; the worker's first start apart.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RAG = ROOT / "bench" / "rag_qa"
OUT = RAG / "perturbations.json"
KINDS = ("number_swap", "unit_change", "negation", "entity_swap", "relation_swap")
SPLITS = ("all", "dev", "held-out")
UNITS = (("euros", "dollars"), ("euro", "dollari"), ("EUR", "USD"), ("days", "weeks"), ("giorni", "settimane"),
         ("months", "years"), ("mesi", "anni"), ("hours", "minutes"), ("ore", "minuti"), ("km", "miles"),
         ("minutes", "hours"), ("%", " per mille"), ("weeks", "days"), ("years", "months"))
NEGATE = ((" is ", " is not "), (" was ", " was not "), (" are ", " are not "), (" were ", " were not "),
          (" must ", " must not "), (" can ", " cannot "), (" runs ", " does not run "), (" è ", " non è "),
          (" sono ", " non sono "), (" deve ", " non deve "), (" was ", " was never "))
NUMBER = re.compile(r"\d[\d.,]*\d|\d")
ENTITY = re.compile(r"\b[A-Z][a-zà-ÿ]+(?:\s[A-Z][a-zà-ÿ]+)*\b")
SENTENCE_START = re.compile(r"(?:^|[.;:!?]\s+)([A-Z][a-zà-ÿ]+)")


def load() -> tuple[dict, dict]:
    questions = {item["id"]: item for item in json.loads((RAG / "questions.json").read_text("utf-8"))["questions"]}
    references = json.loads((RAG / "judge.json").read_text("utf-8"))["references"]
    return questions, references


def excerpts_of(item: dict, documents: Path) -> list:
    """The sections of the question's expected documents (static and generated fixtures), as the bench gives them."""
    from engine.knowledge.grounding import Excerpt
    from scripts.bench.run_rag_bench import expected_sources, source_texts

    texts = source_texts(documents, expected_sources(item))
    return [Excerpt(number, f"document {number}", text) for number, text in enumerate(texts, 1)]


@contextmanager
def fixture_documents():
    """Every fixture, the generated ones (PDF, DOCX, PPTX, XLSX, mail) included, in a temporary folder."""
    from scripts.bench.run_rag_bench import export_fixtures

    with tempfile.TemporaryDirectory(prefix="carlegid-perturbations-") as folder:
        export_fixtures(Path(folder))
        yield Path(folder)


def _entities(text: str) -> list[str]:
    starts = {match.group(1) for match in SENTENCE_START.finditer(text)}
    return [e for e in dict.fromkeys(ENTITY.findall(text)) if e not in starts and len(e) > 3]


def perturb(sentence: str, corpus: str) -> dict[str, str]:
    """The perturbed versions of one true sentence (a kind is missing when its rule does not apply)."""
    found: dict[str, str] = {}
    numbers = [n for n in NUMBER.findall(sentence) if len(re.sub(r"\D", "", n)) >= 2]
    others = [n for n in dict.fromkeys(NUMBER.findall(corpus)) if len(re.sub(r"\D", "", n)) >= 2
              and n not in sentence and re.sub(r"\D", "", n) not in re.sub(r"\D", " ", sentence).split()]
    if numbers and others:
        same = [n for n in others if len(n) == len(numbers[0])] or others
        found["number_swap"] = sentence.replace(numbers[0], same[0], 1)
    for unit, other in UNITS:
        if re.search(rf"(?<!\w){re.escape(unit)}(?!\w)", sentence):
            found["unit_change"] = re.sub(rf"(?<!\w){re.escape(unit)}(?!\w)", other, sentence, count=1)
            break
    for plain, negated in NEGATE:
        if plain in sentence:
            found["negation"] = sentence.replace(plain, negated, 1)
            break
    mine = _entities(sentence)
    theirs = [e for e in _entities(corpus) if e not in sentence and not any(e in m or m in e for m in mine)]
    if mine and theirs:
        found["entity_swap"] = sentence.replace(mine[0], theirs[0], 1)
    if len(numbers) >= 2 and numbers[0] != numbers[1]:
        a, b = numbers[0], numbers[1]
        found["relation_swap"] = sentence.replace(a, "\0", 1).replace(b, a, 1).replace("\0", b, 1)
    elif len(mine) >= 2:
        a, b = mine[0], mine[1]
        found["relation_swap"] = sentence.replace(a, "\0", 1).replace(b, a, 1).replace("\0", b, 1)
    return found


def build() -> dict:
    from engine.knowledge.grounding import checkable_sentences

    questions, references = load()
    items = []
    with fixture_documents() as documents:
        excerpts = {qid: excerpts_of(questions[qid], documents) for qid in references}
    for qid, answer in references.items():
        item = questions[qid]
        if item.get("negative") or item.get("gap") or item.get("requires"):
            continue
        corpus = "\n".join(e.text for e in excerpts[qid])
        for sentence in checkable_sentences(answer):
            for kind, changed in perturb(sentence, corpus).items():
                if changed != sentence:
                    items.append({"id": f"{qid}-{len(items) + 1:03d}", "question": qid, "kind": kind,
                                  "original": sentence, "sentence": changed})
    return {"version": 1, "about": __doc__.strip().split("\n\n")[2].replace("\n", " "), "items": items}


def in_split(qid: str, split: str) -> bool:
    """dev: the questions with an odd number; held-out: the even ones; all: every question."""
    return split == "all" or (int(re.sub(r"\D", "", qid)) % 2 == 1) == (split == "dev")


class TimedScorer:
    """The NLI worker, timed: seconds and claims of each answer's one request."""

    def __init__(self, worker):
        self.worker, self.requests = worker, []

    def score(self, pairs):
        import time

        started = time.monotonic()
        probs = self.worker.score(pairs)
        self.requests.append((time.monotonic() - started, len({hypothesis for _, hypothesis in pairs}), len(pairs)))
        return probs


async def _flagged(answer: str, excerpts: list, nli=None) -> list[str]:
    from engine.knowledge.grounding import check_grounding

    report = await check_grounding(answer, excerpts, nli=nli)
    if nli is not None and report.nli.startswith("skipped"):
        raise RuntimeError(f"the NLI stage was skipped: {report.nli}")
    return report.unsupported


async def measure(perturbations: dict, split: str = "all", nli=None) -> dict:
    from engine.knowledge.grounding import checkable_sentences

    questions, references = load()
    true_checked = true_flagged = 0
    flagged_ids: list[str] = []
    with fixture_documents() as documents:
        cache = {qid: excerpts_of(questions[qid], documents) for qid in references}
    for qid, answer in references.items():
        item = questions[qid]
        if item.get("negative") or item.get("gap") or item.get("requires") or not in_split(qid, split):
            continue
        flagged = await _flagged(answer, cache[qid], nli)
        true_checked += len(checkable_sentences(answer))
        true_flagged += len(flagged)
        flagged_ids += [qid] * len(flagged)
    per_kind = {kind: {"items": 0, "caught": 0} for kind in KINDS}
    for entry in perturbations["items"]:
        if not in_split(entry["question"], split):
            continue
        answer = references[entry["question"]].replace(entry["original"], entry["sentence"], 1)
        flagged = await _flagged(answer, cache[entry["question"]], nli)
        per_kind[entry["kind"]]["items"] += 1
        per_kind[entry["kind"]]["caught"] += any(entry["sentence"] in text or text in entry["sentence"]
                                                 for text in flagged)
    items = sum(k["items"] for k in per_kind.values())
    caught = sum(k["caught"] for k in per_kind.values())
    for kind in per_kind.values():
        kind["recall"] = round(kind["caught"] / kind["items"], 3) if kind["items"] else None
    return {"true_sentences": true_checked, "false_flags": true_flagged, "false_flag_questions": flagged_ids,
            "false_flag_rate": round(true_flagged / true_checked, 3) if true_checked else None,
            "perturbations": items, "caught": caught, "recall": round(caught / items, 3) if items else None,
            # precision of a flag on the mixed set (every perturbed sentence + every true sentence)
            "precision": round(caught / (caught + true_flagged), 3) if caught + true_flagged else None,
            "per_kind": per_kind}


def _percentile(values: list[float], share: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(share * len(ordered)))], 3)


def latency(scorer: TimedScorer) -> dict:
    """Seconds per answer (one batched request) and per claim read (that time / its claims), median and p95."""
    answers = [seconds for seconds, _, _ in scorer.requests]
    claims = [seconds / max(1, count) for seconds, count, _ in scorer.requests]
    return {"requests": len(answers), "pairs": sum(pairs for _, _, pairs in scorer.requests),
            "claims": sum(count for _, count, _ in scorer.requests),
            "answer_s": {"median": _percentile(answers, 0.5), "p95": _percentile(answers, 0.95)},
            "claim_s": {"median": _percentile(claims, 0.5), "p95": _percentile(claims, 0.95)},
            "first_start_s": round(float(getattr(scorer.worker, "started_s", 0.0)), 2)}


def nli_scorer(model: str = "") -> TimedScorer:
    """The real NLI worker of the settings (knowledge.claim_nli_python / _model; --nli-model wins), timed."""
    from types import SimpleNamespace

    from engine.core.settings import get_settings
    from engine.knowledge import claim_nli

    settings = get_settings()
    knowledge = SimpleNamespace(claim_nli=True, claim_nli_python=settings.knowledge.claim_nli_python,
                                claim_nli_model=model or settings.knowledge.claim_nli_model)
    worker, reason = claim_nli.worker_for(SimpleNamespace(knowledge=knowledge, paths=settings.paths))
    if worker is None:
        raise SystemExit(f"the NLI stage cannot run here: {reason}")
    return TimedScorer(worker)


def _print(title: str, found: dict) -> None:
    print(f"{title}: true sentences {found['true_sentences']}, false flags {found['false_flags']} "
          f"(rate {found['false_flag_rate']}; questions {', '.join(found['false_flag_questions']) or 'none'}); "
          f"perturbations {found['caught']}/{found['perturbations']} caught (recall {found['recall']}, precision "
          f"{found['precision']})")
    for kind, item in found["per_kind"].items():
        print(f"  {kind}: {item['caught']}/{item['items']} (recall {item['recall']})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rebuild bench/rag_qa/perturbations.json")
    parser.add_argument("--json", action="store_true", help="the measure as JSON")
    parser.add_argument("--split", choices=SPLITS, default="all", help="dev = odd questions, held-out = even ones")
    parser.add_argument("--nli", action="store_true", help="also measure with the NLI stage on (knowledge.claim_nli)")
    parser.add_argument("--nli-model", default="", help="the NLI model folder (default: the settings')")
    args = parser.parse_args(argv)
    if args.write:
        data = build()
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(data['items'])} perturbations written to {OUT.relative_to(ROOT)}")
        return 0
    perturbations = json.loads(OUT.read_text("utf-8"))
    found = {"split": args.split, "off": asyncio.run(measure(perturbations, args.split))}
    if args.nli:
        scorer = nli_scorer(args.nli_model)
        try:
            found["on"] = asyncio.run(measure(perturbations, args.split, scorer))
        finally:
            scorer.worker.kill()
        found["latency"] = latency(scorer)
    if args.json:
        print(json.dumps(found if args.nli else found["off"], indent=1))
        return 0
    print(f"split: {args.split}")
    _print("NLI off" if args.nli else "measure", found["off"])
    if args.nli:
        _print("NLI on", found["on"])
        timing = found["latency"]
        print(f"NLI latency: {timing['requests']} answers, {timing['claims']} claims, {timing['pairs']} pairs; per "
              f"answer median {timing['answer_s']['median']} s, p95 {timing['answer_s']['p95']} s; per claim median "
              f"{timing['claim_s']['median']} s, p95 {timing['claim_s']['p95']} s; first start "
              f"{timing['first_start_s']} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
