"""
Two or more sources on the same topic (docs/ARGUS.md section 7, compare_sources):

  differences(texts, language)  COMPUTED, no model: for each source the words that distinguish it from the others
                                (weighted log-odds with an informative Dirichlet prior, Monroe, Colaresi & Quinn
                                2008, z-scores), the names and numbers only some sources mention (candidate
                                omissions), and the lexical profile of each
  compare(...)                  each source analysed (its own report), the differences, and one comparative model
                                call (frames, emphasis, omissions, shared facts, disputed points)
  opposite(...)                 one source: a clearly labelled steelman of the opposite framing (a reading aid)
"""

from __future__ import annotations

import math
import re
from collections import Counter

from engine.domains.humanities.argus import prompts, schemas
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.lexical import top_terms
from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse, output_language
from engine.domains.humanities.argus.lexicon import detect_language

MAX_SOURCES = 6
NAME = re.compile(r"(?<![.!?]\s)(?<!^)\b[A-ZÀ-Ý][a-zà-ÿ]{2,}(?:\s+[A-ZÀ-Ý][a-zà-ÿ]{2,})*")
NUMBER = re.compile(r"\b\d+(?:[.,]\d+)?\s?(?:%|per cent|per cento|million|milioni|billion|miliardi)?")


def log_odds(counts: list[Counter], top: int = 8) -> list[list[tuple[str, float]]]:
    """For each source, its most distinctive words against all the others (z-score of the log-odds ratio)."""
    prior = Counter()
    for counter in counts:
        prior.update(counter)
    alpha0 = sum(prior.values()) or 1
    result = []
    for index, counter in enumerate(counts):
        rest = Counter()
        for other, other_counts in enumerate(counts):
            if other != index:
                rest.update(other_counts)
        n_i, n_j = sum(counter.values()) or 1, sum(rest.values()) or 1
        scores = []
        for word, alpha in prior.items():
            a = alpha * 1.0
            y_i, y_j = counter.get(word, 0), rest.get(word, 0)
            delta = (math.log((y_i + a) / (n_i + alpha0 - y_i - a)) - math.log((y_j + a) / (n_j + alpha0 - y_j - a)))
            variance = 1.0 / (y_i + a) + 1.0 / (y_j + a)
            scores.append((word, round(delta / math.sqrt(variance), 2)))
        result.append([row for row in sorted(scores, key=lambda r: -r[1])[:top] if row[1] > 1.0])
    return result


def _mentions(text: str) -> tuple[set[str], set[str]]:
    names = {match.group(0) for match in NAME.finditer(text)}
    numbers = {" ".join(match.group(0).split()) for match in NUMBER.finditer(text) if len(match.group(0).strip()) > 1}
    return names, numbers


def differences(texts: list[str], language: str = "") -> list[dict]:
    language = language or detect_language(" ".join(texts))
    counts = [top_terms(text, language) for text in texts]
    distinctive = log_odds(counts)
    mentions = [_mentions(text) for text in texts]
    rows = []
    for index, text in enumerate(texts):
        names, numbers = mentions[index]
        others = [m for i, m in enumerate(mentions) if i != index]
        all_other_names = set().union(*(m[0] for m in others)) if others else set()
        all_other_numbers = set().union(*(m[1] for m in others)) if others else set()
        rows.append({"source": index + 1, "distinctive_words": [{"word": w, "z": z} for w, z in distinctive[index]],
                     "names_only_here": sorted(names - all_other_names)[:12],
                     "names_absent_here": sorted(all_other_names - names)[:12],
                     "numbers_only_here": sorted(numbers - all_other_numbers)[:10],
                     "numbers_absent_here": sorted(all_other_numbers - numbers)[:10]})
    return rows


async def compare(sources: list[dict], gateway: Gateway | None, *, config: ArgusConfig | None = None,
                  depth: str = "fast", language: str = "") -> dict:
    """sources: [{"title", "text"}], 2..MAX_SOURCES. Returns {"comparison": {...}, "reports": [...]}."""
    sources = [s for s in sources if str(s.get("text") or "").strip()][:MAX_SOURCES]
    if len(sources) < 2:
        raise ValueError("compare_sources needs at least two texts")
    texts = [str(s["text"]) for s in sources]
    language = output_language(language, detect_language(" ".join(texts)))
    reports = [await analyse(text, gateway, config=config, depth=depth, language=language,
                             title=str(s.get("title") or f"#{i}")) for i, (s, text) in enumerate(zip(sources, texts), 1)]
    computed = differences(texts, language)
    comparison = {"sources": [{"source": i, "title": r["title"], "score": r["overall_manipulation_score"],
                               "subtlety": r["subtlety_score"],
                               "techniques": [t["id"] for t in r["detected_techniques"]],
                               "emotional_share": r["emotional_vs_rational_ratio"]["emotional_share"]}
                              for i, r in enumerate(reports, 1)],
                  "computed_differences": computed, "score_spread": _spread(reports), "model_view": None}
    if gateway is not None and depth != "lexical":
        tag = prompts.nonce()
        blocks = "\n\n".join(f"SOURCE {i} ({s.get('title') or '-'})\n<<<TEXT {tag}>>>\n{prompts.fenced(t[:6000], tag)}\n"
                             f"<<<END {tag}>>>" for i, (s, t) in enumerate(zip(sources, texts), 1))
        import json
        view = await gateway.ask("compare", prompts.system(language, tag), prompts.COMPARE.format(
            language=prompts.language_name(language), differences=json.dumps(computed, ensure_ascii=False)[:4000],
            sources=blocks), schemas.COMPARE_SCHEMA, max_tokens=2000)
        comparison["model_view"] = view
    return {"comparison": comparison, "reports": reports, "language": language}


def _spread(reports: list[dict]) -> dict:
    scores = [r["overall_manipulation_score"] for r in reports]
    sets = [set(t["id"] for t in r["detected_techniques"]) for r in reports]
    union = set().union(*sets) if sets else set()
    shared = set.intersection(*sets) if sets else set()
    return {"max_minus_min": max(scores) - min(scores) if scores else 0,
            "technique_jaccard": round(len(shared) / len(union), 2) if union else 1.0}


async def opposite(text: str, gateway: Gateway | None, *, language: str = "") -> dict:
    """The opposite-source reading aid (always marked hypothetical)."""
    language = output_language(language, detect_language(text))
    if gateway is None:
        raise ValueError("the opposite-source mode needs the model (depth lexical has none)")
    tag = prompts.nonce()
    data = await gateway.ask("opposite", prompts.system(language, tag), prompts.OPPOSITE.format(
        language=prompts.language_name(language), nonce=tag, text=prompts.fenced(text[:9000], tag)),
        schemas.OPPOSITE_SCHEMA, max_tokens=1600)
    return {"mode": "opposite", "hypothetical": True, "language": language, "view": data,
            "note": "A generated reading aid: not a real source, not facts." if language != "it"
            else "Un aiuto alla lettura generato: non è una fonte reale né un insieme di fatti."}
