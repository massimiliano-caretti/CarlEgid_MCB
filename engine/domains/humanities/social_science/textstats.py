"""
Textometry on an IRaMuTeQ corpus (corpus.py), computed exactly: what IRaMuTeQ's "statistics", "specificities",
concordance and repeated-segment views show, on word FORMS (no lemmatisation: the result says so).

  lexicon(corpus)                       occurrences, forms, hapax, the most frequent forms (and in how many texts)
  specificities(corpus, variable)       per modality of a variable, the over- and under-represented forms: Lafon's
                                        hypergeometric score (log10 of the smaller tail, signed) and the chi-square
  concordance(corpus, form)             key word in context, with the starred variables of each text
  repeated_segments(corpus)             sequences of 2..n forms repeated at least min_freq times (inside sentences)

Function words (articles, prepositions, auxiliaries... of Italian, English and French) can be left out of the
lists (`content_only`): they still count in the totals, as in IRaMuTeQ's "active forms" vs "supplementary forms".
"""

from __future__ import annotations

import re
from collections import Counter

from engine.domains.humanities.social_science.corpus import Corpus, words
from engine.domains.humanities.social_science.stats import chi2_2x2, specificity

FUNCTION_WORDS = frozenset("""
il lo la i gli le l' un uno una un' di a da in con su per tra fra del dello della dei degli delle al allo alla ai agli
alle dal dallo dalla dai dagli dalle nel nello nella nei negli nelle sul sullo sulla sui sugli sulle col coi e ed o od
ma se che chi cui non né ne ci vi si mi ti lui lei noi voi loro io tu egli essa esso esse essi mio mia miei mie tuo
tua suo sua suoi sue nostro nostra vostro vostra questo questa questi queste quello quella quelli quelle è sono era
erano essere stato stata stati ho hai ha abbiamo avete hanno avere aveva anche come più molto poi già quando dove
perché quindi però così ancora sempre solo d' c' n' m' t' s' v' dell' all' dall' nell' sull' quest' quell'
the a an of to in on at by for with from and or but if that this these those it its is are was were be been being
have has had do does did not no as so than then there their they them he she his her we our you your i me my
le la les un une des du de d' l' et ou mais que qui ne pas en au aux dans sur pour par avec est sont été être avoir
""".split())
MAX_FORMS = 200
MAX_LINES = 200


def _tokens(corpus: Corpus) -> list[list[str]]:
    return [words(text.body) for text in corpus.texts]


def lexicon(corpus: Corpus, *, top: int = 50, content_only: bool = True) -> dict:
    tokens = _tokens(corpus)
    counts = Counter(form for text in tokens for form in text)
    in_texts = Counter(form for text in tokens for form in set(text))
    listed = sorted(((form, n) for form, n in counts.items() if not content_only or form not in FUNCTION_WORDS),
                    key=lambda item: (-item[1], item[0]))
    return {"texts": len(tokens), "occurrences": sum(counts.values()), "forms": len(counts),
            "hapax": sum(1 for n in counts.values() if n == 1),
            "mean_occurrences_per_text": round(sum(counts.values()) / len(tokens), 2) if tokens else 0.0,
            "top_forms": [{"form": form, "frequency": n, "texts": in_texts[form]}
                          for form, n in listed[:min(top, MAX_FORMS)]],
            "unit": "word forms (not lemmatised)", "function_words_listed": not content_only}


def specificities(corpus: Corpus, variable: str, *, top: int = 20, min_frequency: int = 3,
                  content_only: bool = True) -> dict:
    """Over- / under-represented forms of each modality of `variable` (Lafon's hypergeometric model)."""
    parts: dict[str, Counter] = {}
    for text in corpus.texts:
        if variable in text.variables:
            parts.setdefault(text.variables[variable], Counter()).update(words(text.body))
    if not parts:
        known = sorted({name for text in corpus.texts for name in text.variables})
        raise ValueError(f"no text has the variable {variable!r}; variables: {', '.join(known) or 'none'}")
    total = Counter()
    for counter in parts.values():
        total.update(counter)
    N = sum(total.values())
    forms = [form for form, K in total.items() if K >= min_frequency and (not content_only or form not in FUNCTION_WORDS)]
    result = {}
    for modality, counter in sorted(parts.items()):
        n = sum(counter.values())
        scored = [{"form": form, "in_part": counter[form], "total": total[form],
                   "specificity": round(specificity(counter[form], N, total[form], n), 3),
                   "chi2": round(chi2_2x2(counter[form], N, total[form], n), 3)} for form in forms]
        scored.sort(key=lambda row: row["specificity"], reverse=True)
        result[modality] = {"occurrences": n,
                            "over": [row for row in scored if row["specificity"] > 0][:top],
                            "under": [row for row in reversed(scored) if row["specificity"] < 0][:top]}
    return {"variable": variable, "occurrences": N, "min_frequency": min_frequency, "parts": result,
            "score": "signed log10 of the hypergeometric tail (|score| >= 2 means p <= 0.01)",
            "unit": "word forms (not lemmatised)"}


def concordance(corpus: Corpus, form: str, *, window: int = 8, limit: int = 50) -> dict:
    target = words(form)
    if len(target) != 1:
        raise ValueError("give one word form (a concordance of a single form)")
    target_form = target[0]
    lines, found = [], 0
    for text in corpus.texts:
        tokens = words(text.body)
        for index, token in enumerate(tokens):
            if token != target_form:
                continue
            found += 1
            if len(lines) < min(limit, MAX_LINES):
                lines.append({"text": text.header(), "left": " ".join(tokens[max(0, index - window):index]),
                              "form": token, "right": " ".join(tokens[index + 1:index + 1 + window])})
    return {"form": target_form, "occurrences": found, "lines": lines}


SENTENCE = re.compile(r"[.!?;:\n]+")


def repeated_segments(corpus: Corpus, *, min_length: int = 2, max_length: int = 5, min_frequency: int = 3,
                      top: int = 50, content_only: bool = True) -> dict:
    """Sequences of forms repeated at least min_frequency times, never across a sentence boundary."""
    if not 2 <= min_length <= max_length <= 10:
        raise ValueError("lengths: 2 <= min_length <= max_length <= 10")
    counts: Counter = Counter()
    for text in corpus.texts:
        for sentence in SENTENCE.split(text.body):
            tokens = words(sentence)
            for size in range(min_length, max_length + 1):
                for start in range(len(tokens) - size + 1):
                    counts[tuple(tokens[start:start + size])] += 1
    rows = [(segment, n) for segment, n in counts.items() if n >= min_frequency
            and (not content_only or not all(token in FUNCTION_WORDS for token in segment))]
    rows.sort(key=lambda item: (-item[1], -len(item[0]), item[0]))
    return {"segments": [{"segment": " ".join(segment), "length": len(segment), "frequency": n}
                         for segment, n in rows[:min(top, MAX_FORMS)]],
            "found": len(rows), "min_frequency": min_frequency}
