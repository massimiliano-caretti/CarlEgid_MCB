"""
Q16-RAG-a: does the document check (engine/knowledge/grounding.py) catch a statement the documents do NOT support, and
does it leave the true ones alone? Measured independently of the check itself, offline, on the CPU lexical stage (no
embedding model: the stage every answer goes through first).

    python scripts/eval/grounding_perturbations.py --write      (re)build bench/rag_qa/perturbations.json
    python scripts/eval/grounding_perturbations.py              measure: recall per kind, false flags, precision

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


async def _flagged(answer: str, excerpts: list) -> list[str]:
    from engine.knowledge.grounding import check_grounding

    return (await check_grounding(answer, excerpts)).unsupported


async def measure(perturbations: dict) -> dict:
    from engine.knowledge.grounding import checkable_sentences

    questions, references = load()
    true_checked = true_flagged = 0
    flagged_ids: list[str] = []
    with fixture_documents() as documents:
        cache = {qid: excerpts_of(questions[qid], documents) for qid in references}
    for qid, answer in references.items():
        item = questions[qid]
        if item.get("negative") or item.get("gap") or item.get("requires"):
            continue
        flagged = await _flagged(answer, cache[qid])
        true_checked += len(checkable_sentences(answer))
        true_flagged += len(flagged)
        flagged_ids += [qid] * len(flagged)
    per_kind = {kind: {"items": 0, "caught": 0} for kind in KINDS}
    for entry in perturbations["items"]:
        answer = references[entry["question"]].replace(entry["original"], entry["sentence"], 1)
        flagged = await _flagged(answer, cache[entry["question"]])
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--write", action="store_true", help="rebuild bench/rag_qa/perturbations.json")
    parser.add_argument("--json", action="store_true", help="the measure as JSON")
    args = parser.parse_args(argv)
    if args.write:
        data = build()
        OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(data['items'])} perturbations written to {OUT.relative_to(ROOT)}")
        return 0
    found = asyncio.run(measure(json.loads(OUT.read_text("utf-8"))))
    if args.json:
        print(json.dumps(found, indent=1))
        return 0
    print(f"true sentences: {found['true_sentences']}, false flags: {found['false_flags']} "
          f"(rate {found['false_flag_rate']}; questions {', '.join(found['false_flag_questions']) or 'none'})")
    print(f"perturbations: {found['caught']}/{found['perturbations']} caught (recall {found['recall']}, precision "
          f"{found['precision']})")
    for kind, item in found["per_kind"].items():
        print(f"  {kind}: {item['caught']}/{item['items']} (recall {item['recall']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
