"""
Calibration of the similarity offers of the Agent Gate (engine/domains/framework/on_demand.py SimilarityRule).

The routing corpus and the offline evals run without embeddings, so they never see what similarity alone offers. This
tool measures it with a REAL embedding model and keeps the measurement as a test fixture, so CI checks the rule
without Ollama:

  --refresh   embeds the evaluation sentences, every built-in agent's description and examples and the reference texts
              with the embedding model (Ollama /api/embed, the call the engine makes; no chat model is loaded) and
              writes tests/fixtures/similarity_offers_<model>.json: per sentence its cosine against every agent (the
              best of the agent's texts, as the engine scores it) and against the reference texts.
  (default)   reads the fixture and prints, for the legacy and the calibrated rule (or the values given on the command
              line), the share of everyday / near-miss messages that get an offer, the recall on the positive
              requests (similarity alone, no trigger) and the precision of all the offers.

The evaluation sentences: every near-miss of the routing corpus, the first positives of each agent that are not one
of its own examples (an example scores ~1.0 against itself), and EVERYDAY: greetings, thanks, "repeat X", "which file
did you read", short follow-ups and generic questions in English and Italian, with the messages of the live smoke
test (scripts/release/smoke_live.py) that drew false offers.

Usage:
    python scripts/dev/similarity_calibration.py --refresh [--model bge-m3] [--url http://127.0.0.1:11434]
    python scripts/dev/similarity_calibration.py [--model bge-m3] [--z 4.5 --min-words 6 --max-offers 2]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FIXTURES = ROOT / "tests" / "fixtures"
POSITIVES_PER_AGENT = 4
SCALE = 1000                                  # cosines stored as integer thousandths

EVERYDAY = [
    # the live smoke test (scripts/release/smoke_live.py)
    "In two or three sentences, what is photosynthesis?", "And why does it matter for animals? Answer in two sentences.",
    "Summarise our conversation in one sentence.", "Read the attached text file: what is the secret code word?",
    "Also, what is the main color of the attached image? Answer briefly.", "Repeat only the secret code word.",
    "Thanks. Which file did you read? Answer in one short sentence.", "Name one primary color, in one sentence.",
    "Name another one.", "Name a secondary color instead, in one sentence.",
    "Thanks. Now name one warm color, in one sentence.",
    "Write a detailed story of about 600 words about a lighthouse keeper and a storm.",
    "Never mind. Just say hello in one short sentence.", "Explain in about 120 words how a bicycle works.",
    "Thanks. In one sentence: what do the gears do?", "Thanks. In one sentence, what does app.py print without arguments?",
    "What is the capital of France? One sentence.", "And of Italy? One sentence.",
    "Name a planet of the solar system, in one sentence.",
    # greetings and thanks
    "hi", "hello!", "good morning", "hey, how are you?", "thanks", "thank you very much", "ok", "okay, got it",
    "great, thanks!", "perfect", "cool", "bye", "see you tomorrow", "sorry, my mistake",
    "ciao", "buongiorno", "ciao, come stai?", "grazie", "grazie mille", "va bene", "perfetto, grazie",
    "ok capito", "a domani", "scusa, ho sbagliato", "buonanotte",
    # repeat, which file, short follow-ups
    "Repeat that.", "Say it again, shorter.", "Repeat only the last word.", "What did you just say?",
    "Which file did you read?", "Which file was attached?", "Can you summarise the file I sent?",
    "What is written in the attached document?", "Read the file and tell me what it says.",
    "Shorter please.", "More details.", "Why?", "And then?", "Can you explain that again?", "Give me an example.",
    "Are you sure?", "Try again.", "Continue.", "In one sentence.", "Answer in English.", "Make it a list.",
    "What do you mean?", "Is that correct?", "What was my first question?", "Translate it into Italian.",
    "Ripeti.", "Ripeti solo la parola segreta.", "Quale file hai letto?", "Cosa c'è scritto nel file allegato?",
    "Leggi il file allegato e dimmi la parola chiave.", "Riassumi il documento che ti ho mandato.",
    "Più breve per favore.", "Spiegami meglio.", "Perché?", "E poi?", "Fammi un esempio.", "Sei sicuro?",
    "Riprova.", "Continua.", "In una frase.", "Rispondi in italiano.", "Fai un elenco puntato.",
    "Cosa intendi?", "È giusto?", "Qual era la mia prima domanda?", "Traducilo in inglese.",
    # generic questions no domain agent owns
    "What time is it?", "Che giorno è oggi?", "Tell me a joke.", "Raccontami una barzelletta.",
    "Who are you?", "Chi sei?", "What can you do?", "Cosa sai fare?", "Help me write a short email to say I'm late.",
    "Scrivi un messaggio di auguri per il compleanno di mio fratello.", "What is the meaning of the word serendipity?",
    "Correggi gli errori di questa frase: io ha andato al mare.", "Summarise this paragraph in two lines.",
    "Give me three name ideas for a cat.", "Dammi tre idee per il nome di un gatto.",
    "How do I say good morning in Spanish?", "Remind me what we talked about yesterday.",
    "Do you remember my name?", "Ti ricordi come mi chiamo?", "Open the last chat.",
    "What is the secret word in the text?", "The code word is BLUE. Remember it.",
]


def fixture_path(model: str) -> Path:
    return FIXTURES / f"similarity_offers_{model.replace(':', '_').replace('/', '_')}.json"


def _settings(**agent: object) -> SimpleNamespace:
    return SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[], **agent),
                           memory=SimpleNamespace(embedding_model=""))


def sentences() -> list[tuple[str, str, list[str]]]:
    """(text, kind, expected agents) of the evaluation set."""
    from engine.domains.framework import registry
    from tests.unit.domains.framework import test_domain_routing_corpus as corpus

    examples = {text for c in registry.candidates(_settings(), restricted=False) for text in c.examples}
    rows = []
    for name, texts in corpus.POSITIVE.items():
        rows += [(text, "positive", [name]) for text in [t for t in texts if t not in examples][:POSITIVES_PER_AGENT]]
    rows += [(text, "near-miss", []) for text in corpus.NEAR_MISS]
    rows += [(text, "everyday", []) for text in EVERYDAY]
    return rows


def _embed(url: str, model: str, texts: list[str]) -> list[list[float]]:
    vectors = []
    for start in range(0, len(texts), 32):
        body = json.dumps({"model": model, "input": texts[start:start + 32]}).encode()
        request = urllib.request.Request(f"{url}/api/embed", data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            vectors += json.loads(response.read())["embeddings"]
    return vectors


def refresh(model: str, url: str) -> Path:
    import numpy as np

    from engine.domains.framework import on_demand, registry

    candidates = registry.candidates(_settings(), restricted=False)
    references = registry.reference_texts()
    rows = sentences()
    texts = list(dict.fromkeys([t for c in candidates for t in on_demand._texts_of(c)] + references
                               + [text[:on_demand.QUERY_CHARS] for text, _, _ in rows]))
    matrix = np.asarray(_embed(url, model, texts), dtype=float)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    vector = dict(zip(texts, matrix))
    agents = [np.stack([vector[t] for t in on_demand._texts_of(c)]) for c in candidates]
    reference = np.stack([vector[t] for t in references])
    out = []
    for text, kind, expected in rows:
        query = vector[text[:on_demand.QUERY_CHARS]]
        scores = [round(float(np.max(a @ query)) * SCALE) for a in agents]
        out.append({"text": text, "kind": kind, "expected": expected, "scores": scores,
                    "reference": [round(float(s) * SCALE) for s in reference @ query]})
    path = fixture_path(model)
    head = {"model": model, "scale": SCALE, "agents": [c.name for c in candidates],
            "note": "cosines of each sentence against every built-in agent (best of its description and examples) and "
                    "against the reference texts; written by scripts/dev/similarity_calibration.py --refresh"}
    lines = [json.dumps(head, ensure_ascii=False)[:-1] + ', "rows": ['] + \
            [json.dumps(row, ensure_ascii=False, separators=(",", ":")) + ("," if i < len(out) - 1 else "")
             for i, row in enumerate(out)] + ["]}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def offers(fixture: dict, row: dict, settings: SimpleNamespace) -> list:
    """The similarity offers the gate's real matching code makes for a fixture row (agent_gate.gather)."""
    from engine.domains.framework import agent_gate, on_demand
    from engine.domains.framework.on_demand import Candidate

    scale = float(fixture.get("scale", SCALE))
    names = fixture["agents"]
    scores = {name: value / scale for name, value in zip(names, row["scores"])}
    reference = [value / scale for value in row["reference"]] + list(scores.values())

    async def cached(services, text, candidates, reference_texts):
        return {c.name: scores[c.name] for c in candidates}, reference

    original = on_demand.similarity_scores
    on_demand.similarity_scores = cached
    try:
        candidates = [Candidate(name, "-", "domain") for name in names]
        services = SimpleNamespace(settings=settings)
        decision = asyncio.run(agent_gate.gather(services, candidates, row["text"], [], [], max_offers=99))
    finally:
        on_demand.similarity_scores = original
    return [o for o in decision.offered if o.reason == on_demand.R_SIMILARITY]


def evaluate(fixture: dict, settings: SimpleNamespace) -> dict:
    """Offer rates per kind, recall on the positives, precision of every offer, confident offers that are wrong."""
    seen = {kind: {"cases": 0, "offered": 0, "offers": 0, "hits": 0, "right": 0} for kind in
            ("positive", "near-miss", "everyday")}
    wrong_confident = []
    for row in fixture["rows"]:
        found = offers(fixture, row, settings)
        names = {o.name for o in found}
        count = seen[row["kind"]]
        count["cases"] += 1
        count["offered"] += bool(names)
        count["offers"] += len(names)
        count["hits"] += bool(names & set(row["expected"]))
        count["right"] += len(names & set(row["expected"]))
        wrong_confident += [(row["kind"], row["text"], o.name) for o in found
                            if o.confident and o.name not in row["expected"]]
    total = sum(count["offers"] for count in seen.values())
    return {"offer_rate": {kind: count["offered"] / max(count["cases"], 1) for kind, count in seen.items()},
            "recall": seen["positive"]["hits"] / max(seen["positive"]["cases"], 1),
            "precision": seen["positive"]["right"] / total if total else 1.0,
            "offers": total, "wrong_confident": wrong_confident, "counts": seen}


def load(model: str) -> dict:
    return json.loads(fixture_path(model).read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--refresh", action="store_true", help="embed the sentences again and rewrite the fixture")
    parser.add_argument("--model", default="bge-m3")
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--z", type=float)
    parser.add_argument("--min-words", type=int)
    parser.add_argument("--max-offers", type=int)
    args = parser.parse_args()
    if args.refresh:
        print("written:", refresh(args.model, args.url))
    fixture = load(args.model)
    calibrated = {key: value for key, value in (("similarity_offer_z", args.z), ("similarity_min_words", args.min_words),
                                                ("similarity_max_offers", args.max_offers)) if value is not None}
    for label, settings in (("legacy", _settings(similarity_offers="legacy")),
                            ("calibrated", _settings(similarity_offers="calibrated", **calibrated))):
        result = evaluate(fixture, settings)
        rates = ", ".join(f"{kind} {rate:.1%}" for kind, rate in result["offer_rate"].items())
        print(f"{label:10s} offered: {rates} | recall {result['recall']:.1%} | precision {result['precision']:.1%} "
              f"({result['offers']} offers) | wrong confident {len(result['wrong_confident'])}")


if __name__ == "__main__":
    main()
