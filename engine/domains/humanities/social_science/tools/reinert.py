"""The SocialReinertTool tool."""

from __future__ import annotations

from collections import Counter

from engine.tools.framework.base import ToolContext, ToolResult

from engine.domains.humanities.social_science.tools.common import (
    CORPUS_SOURCE,
    OFFLINE_WRITE,
    _SocialTool,
    _existing,
    _json,
    _outputs,
    _read_text,
    _require,
)


def typical_segments(groups: list, texts: list[str], terms: dict, per_class: int = 3) -> dict:
    """The segments of each class with the highest sum of chi2 of the class's own (positive) terms."""
    from engine.domains.humanities.social_science.corpus import words

    result = {}
    for group, rows in terms.items():
        weights = {str(r.get("feature")): float(r.get("chi2") or 0) for r in rows or []
                   if float(r.get("chi2") or 0) > 0}
        scored = []
        for index, (label, text) in enumerate(zip(groups, texts)):
            if str(label) != str(group):
                continue
            tokens = set(words(text))
            scored.append((sum(w for term, w in weights.items() if term in tokens), index))
        scored.sort(reverse=True)
        result[str(group)] = [{"score": round(score, 2), "segment": texts[index][:400]}
                              for score, index in scored[:per_class]]
    return result


class SocialReinertTool(_SocialTool):
    name = "social_reinert"
    module = "iramuteq"
    description = ("Reinert / ALCESTE classification of an IRaMuTeQ corpus in R (rainette + quanteda, fixed seed): "
                   "classes of text segments, the chi2 of each class's terms, typical segments, the starred "
                   "variables over-represented in each class (v-tests), and the stability check (double "
                   "classification). Needs R with rainette, quanteda and jsonlite (availability: social_modules); runs "
                   "in the sandbox with the network off. Word forms, no lemmatisation. The R script, its parameters "
                   "and results and a class-size SVG are new files in the outputs folder. A corpus with format "
                   "errors is refused (fix it with social_corpus clean).")
    input_schema = {"type": "object", "properties": {
        "path": CORPUS_SOURCE["path"],
        "k": {"type": "integer", "default": 10, "description": "Maximum number of classes"},
        "segment_size": {"type": "integer", "default": 40, "description": "Words per segment"},
        "min_segment_size": {"type": "integer", "default": 10,
                             "description": "rainette min_segment_size (shorter segments are merged; the second "
                                            "classification of the double one uses +5)"},
        "min_docfreq": {"type": "integer", "default": 3, "description": "Terms in at least this many segments"},
        "stopwords": {"type": "string", "default": "it",
                      "description": "Stop-word language: it, en, fr...; '' keeps every word"},
        "double": {"type": "boolean", "default": True, "description": "Stability check by double classification"}},
        "required": ["path"]}
    annotations = OFFLINE_WRITE

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import corpus as iramuteq
        from engine.domains.humanities.social_science import factorial, rengine, svgplot
        from engine.domains.humanities.social_science.runner import settings_of

        source = _existing(arguments, context)
        report = iramuteq.check(_read_text(source))
        if not report["valid"]:
            return ToolResult.failure("the corpus has format errors: fix them first (social_corpus clean):\n"
                                      + _json(report["issues"][:15]))
        problem = _require(context, ["rscript", "r_rainette", "r_quanteda", "r_jsonlite"])
        if problem:
            return ToolResult.failure(problem)
        k = int(arguments.get("k") or 10)
        min_size = int(arguments.get("min_segment_size") or 10)
        parameters = {"corpus": str(source), "seed": int(settings_of(context).seed), "k": k,
                      "segment_size": int(arguments.get("segment_size") or 40), "min_segment_size": min_size,
                      "second_min_segment_size": min_size + 5, "min_docfreq": int(arguments.get("min_docfreq") or 3),
                      "min_chars": 3, "n_terms": 20, "stopwords_language": str(arguments.get("stopwords", "it") or ""),
                      "double": bool(arguments.get("double", True))}
        folder = context.workspace / "outputs"
        answer, script = await rengine.run_fixed(context, rengine.REINERT_SCRIPT, parameters, folder,
                                                 f"{source.stem}_reinert", [source], "Reinert (rainette)")
        groups = list(answer.get("groups") or [])
        texts = list(answer.get("segment_text") or [])
        sizes = Counter(str(g) for g in groups if g is not None)
        terms = {str(group): rows for group, rows in (answer.get("terms") or {}).items()} \
            if isinstance(answer.get("terms"), dict) else {str(i + 1): rows for i, rows in
                                                           enumerate(answer.get("terms") or [])}
        result = {"segments": answer.get("segments"), "terms_kept": answer.get("features"), "k": answer.get("k"),
                  "classified": sum(sizes.values()),
                  "class_sizes": {g: {"segments": n, "percent": round(100 * n / max(len(groups), 1), 2)}
                                  for g, n in sorted(sizes.items(), key=lambda kv: int(kv[0]))},
                  "terms": {g: [{"term": r.get("feature"), "chi2": round(float(r.get("chi2") or 0), 2),
                                 "p": r.get("p"), "in_class": r.get("n_target")} for r in rows[:15]]
                            for g, rows in terms.items()},
                  "typical_segments": typical_segments(groups, texts, terms),
                  "software": f"R rainette {answer.get('rainette_version')} / quanteda {answer.get('quanteda_version')}",
                  "script": str(script), "seed": parameters["seed"],
                  "unit": "word forms (no lemmatisation)"}
        docvars = {name: values for name, values in (answer.get("docvars") or {}).items()
                   if isinstance(values, list) and len(values) == len(groups)
                   and 1 < len({str(v) for v in values}) <= 50}
        rows = [i for i, g in enumerate(groups) if g is not None]
        if docvars and rows:
            description = factorial.describe_classes([groups[i] for i in rows],
                                                     {n: [v[i] for i in rows] for n, v in docvars.items()},
                                                     list(docvars))
            result["variables_by_class"] = {c: d["over"][:8] for c, d in description["classes"].items()}
            result["variable_links"] = description["links"]
        double = answer.get("double")
        if isinstance(double, dict):
            second = list(double.get("groups") or [])
            pairs = Counter((str(a), str(b)) for a, b in zip(groups, second) if a is not None and b is not None)
            agreement = {}
            for b in sorted({b for _a, b in pairs}, key=lambda x: (len(x), x)):
                counts = {a: n for (a, bb), n in pairs.items() if bb == b}
                total = sum(counts.values())
                best = max(counts, key=counts.get)
                agreement[b] = {"segments": total, "main_simple_class": best,
                                "share_in_it": round(100 * counts[best] / total, 1)}
            result["stability"] = {"double_classification_assigned": double.get("assigned"),
                                   "assigned_percent": round(100 * (double.get("assigned") or 0) /
                                                             max(len(groups), 1), 1),
                                   "double_vs_simple": agreement,
                                   "reading": "a stable class keeps most of its segments in the double classification"}
        chart = _outputs(context, f"{source.stem}_reinert_classes", ".svg")
        chart.write_text(svgplot.bar_chart([(f"class {g}", v["segments"]) for g, v in result["class_sizes"].items()],
                                           title="Reinert classes (segments)"), encoding="utf-8")
        return ToolResult(_json(result), files=[script, chart])
