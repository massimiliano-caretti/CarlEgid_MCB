"""The SocialSentimentTool tool (engine/domains/humanities/social_science/sentiment.py)."""

from __future__ import annotations

import json
from pathlib import Path

from engine.core.service_views import ModelAccess
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec

from engine.domains.humanities.social_science.tools.common import OFFLINE_READ, _SocialTool, _existing, _json, \
    _read_text, flat_schema

METHODS = ("lexicon", "model", "both")
LABELS = ("negative", "neutral", "positive")
MAX_TEXTS = 2000
_TEXTS = {
    "texts": {"type": "array", "items": {"type": "string"}, "description": "Texts"},
    "path": {"type": "string", "description": ".txt (one per line), .csv/.tsv/.jsonl[.gz]"},
    "text_key": {"type": "string", "description": "Text column (text)"},
    "method": {"type": "string", "enum": list(METHODS), "default": "model", "description": "model | lexicon | both"},
    "examples_path": {"type": "string", "description": "Labelled examples (none: zero-shot)"},
    "k": {"type": "integer", "description": "Examples per text (3)"},
    "samples": {"type": "integer", "description": "Readings 1-5; their agreement flags doubts"},
    "limit": {"type": "integer", "description": f"Texts at most (200, max {MAX_TEXTS})"},
}


class SocialSentimentTool(_SocialTool):
    name = "social_sentiment"
    module = "core"
    read_only = True
    path_arguments = ("path", "examples_path")
    description = ("Sentiment of texts: the local model annotates (label, polarity, Ekman emotions, irony, aspects) "
                   "helped by similar labelled examples; lexicon = pre-LLM baseline. evaluate: accuracy, F1, kappa vs "
                   "human labels. Annotations, not statistics.")
    operations = {
        "analyze": OperationSpec("Sentiment of each text, totals", {"type": "object", "properties": _TEXTS}),
        "evaluate": OperationSpec("Agreement of each method with a labelled set", {"type": "object", "properties": {
            **_TEXTS, "label_key": {"type": "string", "default": "label", "description": "Column / key of the label"},
            "label_map": {"type": "object", "additionalProperties": {"type": "string", "enum": list(LABELS)},
                          "description": "Code -> label, e.g. {\"0\": \"negative\"}"}},
            "required": ["path"]}),
        "status": OperationSpec("What is installed", {"type": "object", "properties": {}}),
    }
    operation_key = "action"
    input_schema = flat_schema(operations)
    annotations = OFFLINE_READ

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        import csv
        import zlib

        from engine.domains.humanities.social_science import sentiment
        try:
            return await self._execute(arguments, context)
        except (sentiment.UnreadableFile, OSError, EOFError, zlib.error, UnicodeDecodeError, csv.Error) as exc:
            return ToolResult.failure(f"the file cannot be read: {exc}")

    async def _execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.humanities.social_science import sentiment

        action = str(arguments.get("action") or "")
        services: ModelAccess = context.services
        lexicon_path = sentiment.resource_dir(services.settings.paths.data_dir) / sentiment.LEXICON_FILE
        model = _model(services)
        if action == "status":
            return ToolResult(_json({"lexicon": str(lexicon_path), "lexicon_installed": lexicon_path.exists(),
                                     "model": model, "methods": list(METHODS)}))
        method = str(arguments.get("method") or "model")
        if method not in METHODS:
            return ToolResult.failure("method: lexicon | model | both")
        limit = max(1, min(MAX_TEXTS, int(arguments.get("limit") or 200)))
        if action == "evaluate":
            rows = sentiment.read_labelled(_existing(arguments, context), str(arguments.get("text_key") or "text"),
                                           str(arguments.get("label_key") or "label"),
                                           {str(k).lower(): str(v).lower() for k, v in (arguments.get("label_map")
                                                                                       or {}).items()}, limit)
            if not rows:
                return ToolResult.failure("no labelled row (labels must be, or map to, negative | neutral | positive)")
            texts, gold = [text for text, _ in rows], [label for _, label in rows]
        elif action == "analyze":
            texts, gold = _texts(arguments, context, limit), None
            if not texts:
                return ToolResult.failure("give texts or a path")
        else:
            return ToolResult.failure("action: analyze | evaluate | status")
        lexicon_rows = model_rows = None
        if method in ("lexicon", "both"):
            lexicon = sentiment.load_lexicon(lexicon_path)
            lexicon_rows = [sentiment.lexicon_score(text, lexicon) for text in texts]
        if method in ("model", "both"):
            examples = await _examples(arguments, context, services, lexicon_path.parent)
            model_rows = await sentiment.model_annotations(texts, _asker(services, model), examples=examples,
                                                           samples=max(1, min(5, int(arguments.get("samples") or 1))))
        if gold is not None:
            result = {"n": len(texts), "model": model if model_rows is not None else None,
                      **({"lexicon": sentiment.agreement(gold, [row["label"] for row in lexicon_rows])}
                         if lexicon_rows is not None else {}),
                      **({"model_annotation": sentiment.agreement(gold, [row.get("label", "") for row in model_rows])}
                         if model_rows is not None else {})}
            if lexicon_rows is not None and model_rows is not None:
                result["lexicon_vs_model"] = sentiment.agreement([row["label"] for row in lexicon_rows],
                                                                 [row.get("label", "") for row in model_rows])
            return ToolResult(_json(result))
        items = [{"text": text[:200], **({"lexicon": lexicon_rows[index]} if lexicon_rows else {}),
                  **({"model": model_rows[index]} if model_rows else {})} for index, text in enumerate(texts)]
        return ToolResult(_json({"n": len(texts), "totals": _totals(lexicon_rows, model_rows), "items": items,
                                 "note": "model = an annotation by the local model, not a measurement; its agreement "
                                         "with human labels: action evaluate"}))


def _model(services: ModelAccess) -> str:
    router = getattr(services.settings, "router", None)
    return str(getattr(router, "conversation_model", "") or getattr(router, "fast_model", "")
               or getattr(services.settings.ollama, "default_model", ""))


def _asker(services: ModelAccess, model: str):
    async def ask(messages: list[dict], schema: dict, temperature: float = 0.0) -> dict:
        reply = await services.ollama.chat(model, messages, None, False, {"temperature": temperature},
                                           format=schema)
        return json.loads(str((reply or {}).get("content") or "{}"))
    return ask


EMBED_MODEL = "bge-m3"
DEFAULT_POOL = "it_train.jsonl.gz"
POOL_LIMIT = 5000


async def _examples(arguments: dict, context: ToolContext, services: ModelAccess, folder: Path):
    """The retriever of the labelled neighbours ("" examples_path: none), its embeddings cached next to the pool."""
    import hashlib

    import numpy as np

    from engine.domains.humanities.social_science import sentiment

    raw = str(arguments.get("examples_path") or "").strip()
    if not raw:                                         # measured: the installed examples raise F1 0.775 -> 0.789
        raw = "default" if (folder / DEFAULT_POOL).exists() else ""
    if raw == "none" or not raw:
        return None
    path = folder / DEFAULT_POOL if raw == "default" else _existing({"path": raw}, context)
    pool = sentiment.read_labelled(path, label_map={"0": "negative", "1": "neutral", "2": "positive"},
                                   limit=POOL_LIMIT)
    if not pool:
        raise ValueError(f"no labelled row in {path}")

    async def embed(texts: list[str]) -> list[list[float]]:
        found: list[list[float]] = []
        for start in range(0, len(texts), 64):
            reply = await services.ollama.embed(EMBED_MODEL, texts[start:start + 64])
            found += list(reply)
        return found

    digest = hashlib.sha256("\n".join(text for text, _ in pool).encode()).hexdigest()[:16]
    cache = folder / f".{path.name}.{EMBED_MODEL}.{digest}.npy"
    if cache.exists():
        vectors = np.load(cache).tolist()
    else:
        vectors = await embed([text for text, _ in pool])
        folder.mkdir(parents=True, exist_ok=True)
        np.save(cache, np.asarray(vectors, dtype=np.float32))
    k = max(1, min(8, int(arguments.get("k") or 3)))
    return lambda texts: sentiment.nearest(texts, pool, vectors, embed, k)


def _texts(arguments: dict, context: ToolContext, limit: int) -> list[str]:
    from engine.domains.humanities.social_science import sentiment

    texts = [str(item) for item in arguments.get("texts") or [] if str(item).strip()]
    if not texts and arguments.get("path"):
        path = _existing(arguments, context)
        name = path.name[:-3] if path.suffix == ".gz" else path.name
        if name.endswith((".csv", ".tsv", ".tab", ".jsonl", ".json")):
            texts = [text for text, _ in sentiment.read_labelled(path, str(arguments.get("text_key") or "text"),
                                                                 "\x00no-label", None, 0)] or _column(path, arguments)
        else:
            texts = [line.strip() for line in _read_text(Path(path)).splitlines() if line.strip()]
    return texts[:limit]


def _column(path: Path, arguments: dict) -> list[str]:
    import csv
    import gzip

    opener = gzip.open if path.suffix == ".gz" else open
    key = str(arguments.get("text_key") or "text")
    with opener(path, "rt", encoding="utf-8", newline="") as handle:
        if path.name.removesuffix(".gz").endswith((".jsonl", ".json")):
            return [str(json.loads(line).get(key) or "") for line in handle if line.strip()]
        delimiter = "\t" if path.name.removesuffix(".gz").endswith((".tsv", ".tab")) else ","
        return [str(row.get(key) or "") for row in csv.DictReader(handle, delimiter=delimiter)]


def _totals(lexicon_rows: list[dict] | None, model_rows: list[dict] | None) -> dict:
    from collections import Counter

    found = {}
    for name, rows in (("lexicon", lexicon_rows), ("model", model_rows)):
        if rows:
            ok = [row for row in rows if "label" in row]
            found[name] = {"labels": dict(Counter(row["label"] for row in ok)),
                           "mean_polarity": round(sum(row["polarity"] for row in ok) / len(ok), 4) if ok else None}
    return found
