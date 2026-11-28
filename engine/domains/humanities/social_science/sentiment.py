"""
Sentiment analysis of texts for the social-science agent (social_sentiment; the owner, 2026-11-07: "uno strumento che
aiuta il modello llm, non una cosa precedente agli llm"): the local model is the annotator; the tool HELPS it with
the techniques that measurably raise an LLM's accuracy, and measures it against human labels by code.

  model     (the default) the local chat model ANNOTATES each text as a coder would, in a structured answer (a JSON
            schema): label, polarity, Ekman's six basic emotions, irony, the aspects it speaks of (aspect-based
            sentiment: what is judged, and how), its stated confidence. Helped by:
              - RETRIEVED EXAMPLES (in-context learning with the nearest neighbours, Liu et al. 2022, "What makes
                good in-context examples for GPT-3?"): for each text, the k most similar labelled texts of a pool
                (bge-m3 embeddings, cosine) shown with their human label;
              - SELF-CONSISTENCY (Wang et al. 2023): `samples` independent readings at a temperature, the label by
                majority; the share of agreeing readings is a MEASURED confidence, not a stated one.
            Its answers are annotations, never statistics: the numbers below are computed by code.
  MEASURED (2026-11-07, qwen3.5:9b, the 870 human-labelled Italian tweets of tweet_sentiment_multilingual's test split,
            the examples from its train split): zero-shot accuracy 0.755 / macro-F1 0.775 / kappa 0.642; with k=5
            retrieved examples 0.777 / 0.789 / 0.671 (the default, no text left unanswered); 3 readings at T=0.7 did
            not raise accuracy (300-text sample 0.707 vs 0.767) but their agreement tells what to trust: unanimous
            (75% of texts) 0.790 right, not unanimous 0.461 -- `samples` flags texts to review, it is not the default.
            The lexicon: 0.449 / 0.419 / 0.174.
  lexicon   a transparent BASELINE only (pre-LLM, kept to explain words and to compare): Sentix 3.1.1 (Basile &
            Nissim 2013) with VADER's rules (Hutto & Gilbert 2014), see below.

  the lexicon, in detail: a rule-based scorer over Sentix 3.1.1 (Basile & Nissim 2013; CC-BY-SA 4.0, downloaded by
            scripts/install/install_sentiment_resources.sh into <data_dir>/socialscience/sentiment/, never shipped):
            the polarity of each word found (-1..+1), with the heuristics of VADER (Hutto & Gilbert 2014) adapted to
            Italian: a negation in the three words before flips and damps a word (x NEGATION_SCALAR), an intensifier
            or an attenuator scales it, after a contrast ("ma", "però", "tuttavia") the second part weighs more
            (CONTRAST_AFTER / CONTRAST_BEFORE), exclamation marks add, emoticons and emoji have their own polarity;
            the sum is normalised to -1..+1 as VADER does (x / sqrt(x^2 + ALPHA)). Transparent: every word that
            counted is returned with its weight. Weak on irony and on context, as every lexicon is.

  evaluate  a labelled set (text, label positive | negative | neutral [| mixed]): accuracy, macro-F1, per class
            precision / recall / F1, the confusion matrix and Cohen's kappa (Cohen 1960) of each method against the
            human labels -- the measure the owner asked for before any method is trusted.

The lemma matcher is light on purpose (no lemmatiser installed): a word matches its lemma as written, or by the
Italian endings of nouns, adjectives and regular verbs (LEMMA_ENDINGS); a word that matches several lemmas takes their
mean. A lemmatiser would raise the coverage: measured, not assumed.
"""

from __future__ import annotations

import csv
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

LABELS = ("negative", "neutral", "positive")
EMOTIONS = ("joy", "sadness", "anger", "fear", "disgust", "surprise")          # Ekman 1992
NEUTRAL_BAND = 0.05                                     # VADER's threshold on the compound score
ALPHA = 15.0                                            # VADER's normalisation constant
NEGATION_SCALAR = -0.74                                 # VADER's N_SCALAR
CONTRAST_BEFORE, CONTRAST_AFTER = 0.5, 1.5              # VADER's "but" rule
EXCLAMATION_BOOST, EXCLAMATION_MAX = 0.292, 4           # VADER: each "!" adds, at most four
MIN_WORD_SCORE = 0.125                                  # Sentix scores closer to 0 than this are neutral words
BATCH = 10                                              # texts per model call
LEXICON_FILE = "sentix_v3.1.1.csv"
RESOURCE_DIR = ("socialscience", "sentiment")

NEGATIONS = frozenset("non né neanche nemmeno neppure mai nessuno nessuna niente nulla senza no".split())
BOOSTERS = {"molto": 0.293, "davvero": 0.293, "veramente": 0.293, "troppo": 0.293, "tanto": 0.293, "tantissimo": 0.4,
            "estremamente": 0.4, "incredibilmente": 0.4, "assolutamente": 0.4, "super": 0.293, "proprio": 0.15,
            "parecchio": 0.2, "decisamente": 0.293, "poco": -0.293, "abbastanza": -0.15, "leggermente": -0.293,
            "appena": -0.2, "quasi": -0.15, "piuttosto": -0.1}
CONTRASTS = frozenset("ma però tuttavia eppure invece comunque".split())
EMOTICONS = {":)": 0.6, ":-)": 0.6, ":d": 0.7, ":-d": 0.7, ";)": 0.5, "<3": 0.7, ":(": -0.6, ":-(": -0.6,
             ":'(": -0.7, ":/": -0.3, "😂": 0.5, "🤣": 0.5, "😊": 0.6, "😍": 0.8, "❤️": 0.7, "❤": 0.7, "👍": 0.5,
             "😁": 0.6, "😃": 0.6, "🙂": 0.4, "😢": -0.6, "😭": -0.6, "😡": -0.8, "😠": -0.7, "👎": -0.5, "🙁": -0.4,
             "😞": -0.6, "🤬": -0.9, "💩": -0.5, "😒": -0.4}
LEMMA_ENDINGS = (("issimi", "o"), ("issime", "a"), ("issimo", "o"), ("issima", "a"), ("mente", ""),
                 ("ando", "are"), ("endo", "ere"), ("ato", "are"), ("ata", "are"), ("ati", "are"), ("ate", "are"),
                 ("uto", "ere"), ("ita", "ire"), ("ito", "ire"), ("i", "o"), ("i", "e"), ("e", "a"), ("a", "o"),
                 ("o", "are"), ("a", "are"), ("i", "are"), ("e", "ere"))
TOKEN = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?|[:;][-']?[()dD/]|<3|[\U0001F300-\U0001FAFF❤☹☺]️?|!",
                   re.UNICODE)


class ResourceMissing(RuntimeError):
    """The lexicon is not installed (the lexicon method cannot run)."""


# --------------------------------------------------------------------------- #
# The lexicon method
# --------------------------------------------------------------------------- #

@dataclass
class Lexicon:
    words: dict[str, float] = field(default_factory=dict)            # lemma (lower case) -> score -1..+1
    source: str = ""

    def score(self, word: str) -> float | None:
        """The polarity of a word: its lemma as written, else the mean over its candidate lemmas (LEMMA_ENDINGS)."""
        found = self.words.get(word)
        if found is not None:
            return found
        candidates = [self.words[base + lemma] for ending, lemma in LEMMA_ENDINGS
                      if word.endswith(ending) and len(word) > len(ending) + 2
                      and (base := word[:-len(ending)]) + lemma in self.words]
        return sum(candidates) / len(candidates) if candidates else None


def resource_dir(data_dir: Path) -> Path:
    return Path(data_dir).joinpath(*RESOURCE_DIR)


def load_lexicon(path: Path) -> Lexicon:
    """Sentix 3.1.1's CSV (lemma, score, polarity, poly): the words whose |score| >= MIN_WORD_SCORE."""
    if not path.exists():
        raise ResourceMissing(f"the Sentix lexicon is not installed ({path}): run "
                              "scripts/install/install_sentiment_resources.sh")
    words: dict[str, float] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            lemma = str(row.get("lemma") or "").strip().lower().replace("_", " ")
            try:
                score = float(row.get("score") or 0.0)
            except ValueError:
                continue
            if lemma and " " not in lemma and abs(score) >= MIN_WORD_SCORE:
                words[lemma] = score
    return Lexicon(words, path.name)


def tokens(text: str) -> list[str]:
    return [item.lower() for item in TOKEN.findall(text or "")]


def lexicon_score(text: str, lexicon: Lexicon) -> dict:
    """{polarity -1..+1, label, words: [[word, weight]...], coverage}: the VADER-like score of one text."""
    found = tokens(text)
    weights: list[float] = []
    counted: list[list] = []
    contrast_at = next((index for index, word in enumerate(found) if word in CONTRASTS), None)
    exclamations = 0
    for index, word in enumerate(found):
        if word == "!":
            exclamations += 1
            continue
        value = EMOTICONS.get(word)
        if value is None and word not in NEGATIONS and word not in BOOSTERS and word not in CONTRASTS:
            value = lexicon.score(word)
        if value is None:
            continue
        before = found[max(0, index - 3):index]
        for near in before:                               # an intensifier or an attenuator scales it
            if near in BOOSTERS:
                value += math.copysign(BOOSTERS[near], value) if BOOSTERS[near] > 0 else value * BOOSTERS[near]
        if any(near in NEGATIONS for near in before):     # a negation in the three words before
            value *= NEGATION_SCALAR
        if contrast_at is not None:                       # the contrast rule: what follows "ma" weighs more
            value *= CONTRAST_AFTER if index > contrast_at else CONTRAST_BEFORE
        weights.append(value)
        counted.append([word, round(value, 3)])
    total = sum(weights)
    if total:
        total += math.copysign(EXCLAMATION_BOOST * min(exclamations, EXCLAMATION_MAX), total)
    polarity = total / math.sqrt(total * total + ALPHA) if total else 0.0
    words = [word for word in found if word != "!"]
    return {"polarity": round(polarity, 4), "label": label_of(polarity), "words": counted,
            "coverage": round(len(counted) / len(words), 3) if words else 0.0}


def label_of(polarity: float) -> str:
    return "positive" if polarity > NEUTRAL_BAND else "negative" if polarity < -NEUTRAL_BAND else "neutral"


# --------------------------------------------------------------------------- #
# The model method (annotations, never statistics)
# --------------------------------------------------------------------------- #

SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {
    "type": "object", "properties": {
        "i": {"type": "integer"},
        "label": {"type": "string", "enum": ["positive", "negative", "neutral", "mixed"]},
        "polarity": {"type": "number"},
        "emotions": {"type": "object", "properties": {name: {"type": "number"} for name in EMOTIONS}},
        "irony": {"type": "boolean"},
        "aspects": {"type": "array", "items": {"type": "object", "properties": {
            "target": {"type": "string"}, "label": {"type": "string", "enum": ["positive", "negative", "neutral"]}},
            "required": ["target", "label"]}},
        "confidence": {"type": "number"}},
    "required": ["i", "label", "polarity", "irony", "confidence"]}}}, "required": ["items"]}
INSTRUCTION = (
    "You annotate the sentiment of texts as a careful human coder would. For each numbered text give: label "
    "(positive, negative, neutral, or mixed when both are clearly present), polarity from -1 (very negative) to 1 "
    "(very positive), the intensity 0..1 of each basic emotion (joy, sadness, anger, fear, disgust, surprise), irony "
    "(true when the literal words say the opposite of what is meant), the aspects it judges (each target and its "
    "label; none when nothing specific is judged), and your confidence 0..1. Judge what the writer expresses, not "
    "whether you agree. When labelled examples are given, they show how human coders labelled similar texts. "
    "Answer only with the JSON object.")

Ask = Callable[..., Awaitable[dict]]     # ask(messages, schema, temperature) -> the parsed JSON answer
Examples = Callable[[list[str]], Awaitable[list[list[tuple[str, str]]]]]   # texts -> their nearest labelled examples
SAMPLE_TEMPERATURE = 0.7                                # the readings of self-consistency


async def model_annotations(texts: list[str], ask: Ask, batch: int = BATCH, examples: Examples | None = None,
                            samples: int = 1) -> list[dict]:
    """One annotation per text, in order ({label, polarity, emotions, irony, aspects, confidence[, agreement]} or
    {"failed": why}); with `examples`, each batch shows the labelled neighbours of its texts; with samples > 1, the
    label by majority of the readings and "agreement" = the share of readings that gave it."""
    found: list[dict] = []
    for start in range(0, len(texts), batch):
        chunk = texts[start:start + batch]
        shown = await examples(chunk) if examples is not None else []
        pairs = list(dict.fromkeys(pair for near in shown for pair in near))
        listing = "\n".join(f"{index + 1}. {json.dumps(text, ensure_ascii=False)}" for index, text in enumerate(chunk))
        if pairs:
            listing = ("Labelled examples (human coders):\n" + "\n".join(
                f"- {json.dumps(text, ensure_ascii=False)} -> {label}" for text, label in pairs)
                + "\n\nTexts to annotate:\n" + listing)
        messages = [{"role": "system", "content": INSTRUCTION}, {"role": "user", "content": listing}]
        readings: list[dict] = []
        error = "not annotated"
        for reading in range(max(1, samples)):
            try:
                answer = await ask(messages, SCHEMA, 0.0 if samples <= 1 else SAMPLE_TEMPERATURE)
                readings.append({int(item.get("i") or 0): item for item in (answer or {}).get("items") or []
                                 if isinstance(item, dict)})
            except Exception as exc:                      # a failed call: those texts are marked, never guessed
                error = f"{type(exc).__name__}: {exc}"[:200]
        for index in range(len(chunk)):
            got = [_clean(reading[index + 1]) for reading in readings if reading.get(index + 1)]
            found.append(_majority(got) if got else {"failed": error})
    return found


def _majority(got: list[dict]) -> dict:
    """The readings of one text: the majority label (ties: the first reading's), its readings averaged."""
    from collections import Counter

    if len(got) == 1:
        return got[0]
    label = Counter(item["label"] for item in got).most_common(1)[0][0]
    agree = [item for item in got if item["label"] == label]
    mean = lambda key: round(sum(item[key] for item in agree) / len(agree), 3)
    return {**agree[0], "polarity": mean("polarity"), "confidence": mean("confidence"),
            "irony": sum(item["irony"] for item in got) * 2 > len(got),
            "agreement": round(len(agree) / len(got), 3), "readings": len(got)}


async def nearest(texts: list[str], pool: list[tuple[str, str]], pool_vectors: list[list[float]],
                  embed: Callable[[list[str]], Awaitable[list[list[float]]]], k: int = 3) -> list[list[tuple[str, str]]]:
    """The k labelled examples of `pool` most similar to each text (cosine of their embeddings), the text itself
    excluded when it is in the pool."""
    import numpy as np

    if not pool or k <= 0:
        return [[] for _ in texts]
    matrix = np.asarray(pool_vectors, dtype=float)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-12
    queries = np.asarray(await embed(texts), dtype=float)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True) + 1e-12
    found = []
    for text, row in zip(texts, queries @ matrix.T):
        order = [index for index in np.argsort(-row) if pool[index][0] != text][:k]
        found.append([pool[index] for index in order])
    return found


def _clean(item: dict) -> dict:
    label = str(item.get("label") or "neutral")
    emotions = item.get("emotions") if isinstance(item.get("emotions"), dict) else {}
    return {"label": label if label in (*LABELS, "mixed") else "neutral",
            "polarity": round(max(-1.0, min(1.0, float(item.get("polarity") or 0.0))), 3),
            "emotions": {name: round(max(0.0, min(1.0, float(emotions.get(name) or 0.0))), 3) for name in EMOTIONS},
            "irony": bool(item.get("irony")),
            "aspects": [{"target": str(aspect.get("target") or "")[:60], "label": str(aspect.get("label") or "neutral")}
                        for aspect in (item.get("aspects") or []) if isinstance(aspect, dict)][:6],
            "confidence": round(max(0.0, min(1.0, float(item.get("confidence") or 0.0))), 3)}


# --------------------------------------------------------------------------- #
# Agreement with human labels (code only)
# --------------------------------------------------------------------------- #

def agreement(gold: list[str], predicted: list[str], labels: tuple[str, ...] = LABELS) -> dict:
    """Accuracy, macro-F1, per-class P/R/F1, the confusion matrix and Cohen's kappa (pairs with no prediction left
    out and counted). A "mixed" prediction counts as wrong against a 3-way gold."""
    pairs = [(g, p) for g, p in zip(gold, predicted) if p]
    n = len(pairs)
    if not n:
        return {"n": 0}
    names = list(labels) + sorted({p for _, p in pairs} - set(labels))
    confusion = {g: {p: 0 for p in names} for g in labels}
    for g, p in pairs:
        if g in confusion:
            confusion[g][p] += 1
    correct = sum(1 for g, p in pairs if g == p)
    per_class = {}
    for label in labels:
        tp = confusion[label][label]
        predicted_n = sum(confusion[g][label] for g in labels)
        gold_n = sum(confusion[label].values())
        precision = tp / predicted_n if predicted_n else 0.0
        recall = tp / gold_n if gold_n else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        per_class[label] = {"precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4),
                            "support": gold_n}
    observed = correct / n
    expected = sum((sum(confusion[label].values()) / n) * (sum(confusion[g].get(label, 0) for g in labels) / n)
                   for label in labels)
    kappa = (observed - expected) / (1 - expected) if expected < 1 else 0.0
    return {"n": n, "unanswered": len(gold) - n, "accuracy": round(observed, 4),
            "macro_f1": round(sum(item["f1"] for item in per_class.values()) / len(labels), 4),
            "cohen_kappa": round(kappa, 4), "per_class": per_class, "confusion": confusion}


def read_labelled(path: Path, text_key: str = "text", label_key: str = "label",
                  label_map: dict[str, str] | None = None, limit: int = 0) -> list[tuple[str, str]]:
    """(text, label) rows of a CSV / TSV / JSONL (optionally .gz) file; `label_map` turns codes into labels
    ("0" -> negative...)."""
    import gzip

    opener = gzip.open if path.suffix == ".gz" else open
    name = path.name[:-3] if path.suffix == ".gz" else path.name
    import zlib

    rows: list[tuple[str, str]] = []
    try:
        with opener(path, "rt", encoding="utf-8", newline="") as handle:
            if name.endswith(".jsonl") or name.endswith(".json"):
                records = (json.loads(line) for line in handle if line.strip())
            else:
                records = csv.DictReader(handle, delimiter="\t" if name.endswith((".tsv", ".tab")) else ",")
            for record in records:
                if not isinstance(record, dict):              # a JSON line that is not an object: not a row
                    continue
                text, label = str(record.get(text_key) or ""), str(record.get(label_key) or "").strip().lower()
                label = (label_map or {}).get(label, label)
                if text.strip() and label in LABELS:
                    rows.append((text, label))
                if limit and len(rows) >= limit:
                    break
    except (OSError, EOFError, zlib.error, UnicodeDecodeError, ValueError, csv.Error) as exc:
        packed = " (gzip)" if opener is not open else ""
        raise UnreadableFile(f"{path.name} cannot be read as UTF-8 CSV / TSV / JSONL{packed}: {exc}") from exc
    return rows


class UnreadableFile(ValueError):
    """A corrupted or wrongly encoded input file (the tool answers it as a failure, never a crash)."""


__all__ = ["BATCH", "EMOTIONS", "LABELS", "Lexicon", "ResourceMissing", "SCHEMA", "agreement", "label_of",
           "lexicon_score", "load_lexicon", "model_annotations", "nearest", "read_labelled", "resource_dir", "tokens"]
