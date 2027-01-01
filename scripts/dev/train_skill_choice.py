"""
Makes engine/memory/builtin_skills/choice.npz: the classifier that tells which built-in skill a request asks for
(engine/memory/skill_choice.py). Needed again when a built-in skill is added, removed or changes its job.

    python scripts/dev/train_skill_choice.py                                  Ollama's embedding model, on the CPU
    python scripts/dev/train_skill_choice.py --server http://127.0.0.1:8785   an OpenAI-compatible /v1/embeddings
    python scripts/dev/train_skill_choice.py --check                          only the cross-validation

It learns from the examples and the description of every skill, builtin_skills/ordinary_requests.txt and the invented
requests of bench/skill_requests/train_*.json ("-" = needs no skill). The other files of that folder are the exam and are
never learned from: scripts/bench/skill_selection.py.

Method: ridge regression on the centred unit vectors, the classes balanced; the strength and the two bars are chosen by
cross-validation: the most right skills with at most MAX_DISTURBED of the ordinary requests and MAX_WRONG of the others
loading something they should not. The same input gives the same file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

FOLDS = 8
STRENGTHS = (0.25, 0.5, 1.0, 2.0, 4.0)
LEAST = (0.2, 0.25, 0.3, 0.35, 0.4, 0.45)
LEAD = (0.03, 0.06, 0.1, 0.15)
MAX_DISTURBED, MAX_WRONG = 0.04, 0.04
SEED = 4242


def material() -> list[tuple[str, str]]:
    """(request, skill or "") without duplicates; a text of the exam is refused."""
    from engine.memory.agent_skills import parse_skill_file
    from engine.memory.builtin_skills import FOLDER
    from engine.memory.skill_examples import ordinary_requests
    from skill_selection import CASES, NONE, REQUESTS, request_sets

    rows: list[tuple[str, str]] = [(text, "") for text in ordinary_requests()]
    skills = {}
    for file in sorted(FOLDER.glob("*/SKILL.md")):
        skill = parse_skill_file(file.read_text(encoding="utf-8"))
        if skill.examples:
            skills[skill.name] = skill
            rows += [(text, skill.name) for text in (*skill.examples, skill.description, skill.trigger)]
    for file in sorted(REQUESTS.glob("train_*.json")):
        for name, texts in json.loads(file.read_text(encoding="utf-8")).items():
            if name != NONE and name not in skills:
                raise SystemExit(f"{file.name}: no built-in skill with examples is called {name}")
            rows += [(text, "" if name == NONE else name) for text in texts]
    exam = {text.strip().casefold() for key, requests in request_sets().items()
            if key != CASES for texts in requests.values() for text in texts}
    learned = dict((text, name) for text, name in rows if text.strip().casefold() not in exam)
    return list(learned.items())


def fit(vectors: np.ndarray, classes: np.ndarray, count: int, strength: float) -> tuple[np.ndarray, np.ndarray]:
    """(weights, bias): score = unit vector @ weights + bias."""
    middle = vectors.mean(0)
    centred = vectors - middle
    size = np.bincount(classes, minlength=count)
    weight = np.sqrt(1.0 / size[classes])
    weight = (weight / weight.mean())[:, None]
    target = np.eye(count)[classes]
    usual = target.mean(0)
    inside = centred * weight
    solved = np.linalg.solve(inside @ inside.T + strength * np.eye(len(inside)), weight * (target - usual))
    weights = inside.T @ solved
    return weights, usual - middle @ weights


def folds(classes: np.ndarray) -> np.ndarray:
    """A fold for each row, every class spread over all of them."""
    chance = np.random.default_rng(SEED)
    fold = np.zeros(len(classes), int)
    for name in np.unique(classes):
        rows = chance.permutation(np.flatnonzero(classes == name))
        fold[rows] = np.arange(len(rows)) % FOLDS
    return fold


def outcome(scores: np.ndarray, classes: np.ndarray, least: float, lead: float) -> tuple[float, float, float]:
    """(share right, share wrong, share of the ordinary requests disturbed); class 0 is "no skill"."""
    order = np.argsort(scores, axis=1)
    rows = np.arange(len(scores))
    first, second = order[:, -1], order[:, -2]
    best = scores[rows, first]
    loaded = (first != 0) & (best >= least) & (best - scores[rows, second] >= lead)
    asked = classes != 0
    return (float((loaded & (first == classes))[asked].mean()), float((loaded & (first != classes))[asked].mean()),
            float(loaded[~asked].mean()))


def choose(vectors: np.ndarray, classes: np.ndarray, count: int, log=print) -> tuple[float, float, float]:
    """(strength, least, lead) by cross-validation."""
    fold, found = folds(classes), []
    for strength in STRENGTHS:
        scores = np.zeros((len(classes), count))
        for part in range(FOLDS):
            weights, bias = fit(vectors[fold != part], classes[fold != part], count, strength)
            scores[fold == part] = vectors[fold == part] @ weights + bias
        for least in LEAST:
            for lead in LEAD:
                right, wrong, disturbed = outcome(scores, classes, least, lead)
                if wrong <= MAX_WRONG and disturbed <= MAX_DISTURBED:
                    found.append((right, -wrong - disturbed, strength, least, lead))
    if not found:
        raise SystemExit("no setting keeps the wrong choices low enough: more or clearer requests are needed")
    right, harm, strength, least, lead = max(found)
    log(f"cross-validation: right {right:.1%}, wrong + disturbed {-harm:.1%} (strength {strength}, bars {least} / {lead})")
    return strength, least, lead


def main() -> int:
    from engine.memory.skill_choice import FILE, base_name
    from skill_selection import Embedder

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", default="")
    parser.add_argument("--model", default="bge-m3")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "carlegid_skill_selection")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    rows = material()
    names = ["", *sorted({name for _, name in rows if name})]
    vectors = np.array(asyncio.run(Embedder(args.cache, args.server).embed(args.model, [text for text, _ in rows])))
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    classes = np.array([names.index(name) for _, name in rows])
    print(f"{len(rows)} requests, {len(names) - 1} skills, {int((classes == 0).sum())} that need none")
    strength, least, lead = choose(vectors, classes, len(names))
    if args.check:
        return 0
    weights, bias = fit(vectors, classes, len(names), strength)
    np.savez_compressed(FILE, model=base_name(args.model), names=np.array(names), weights=weights.astype(np.float16),
                        bias=bias.astype(np.float32), least=least, lead=lead)
    print(f"{FILE.relative_to(ROOT)}: {FILE.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
