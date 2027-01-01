"""
Inline tab completion for the VS Code extension (POST /api/editor/complete): fill-in-the-middle (FIM).

The extension sends the text before and after the cursor (already windowed) and a few lines of related open files;
the engine asks a small, fast model that supports FIM through Ollama /api/generate with `suffix`, and returns a short
completion that ends at the end of the line (cursor inside a line) or of the block (cursor on an empty line).

Model choice (hardware- and installation-agnostic):
  - FIM support is detected, never assumed: Ollama lists the models whose template accepts a suffix with the
    "insert" capability (/api/show); only when Ollama reports no capabilities at all (old versions) do the known
    code families (qwen2.5-coder, codellama, deepseek-coder, starcoder...) count as FIM-capable;
  - `editor_completion.model: auto` takes the SMALLEST installed FIM model that can run without evicting the loaded
    model (engine/llm/residency/residency.py); on a big GPU this is simply the smallest FIM model;
  - when nothing fits, the loaded model itself completes if it supports FIM and no turn is running on it
    (`use_resident`), otherwise completion is unavailable ("would_evict") and the extension shows it;
  - nothing runs while an image/video generation holds the GPU, nor on the model a running turn is using.

Short answers: few tokens, low temperature, stop at the line end (single-line) or at a blank line / dedent (block).
The last completions are cached (the same request while the user waits, or after undo).
Owner only (the route requires the owner): network users never reach it.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# Known code-model families with FIM training: used ONLY when Ollama reports no capabilities (old versions)
FIM_FAMILY_HINTS = ("qwen2.5-coder", "qwen3-coder", "codeqwen", "codellama", "code-llama", "deepseek-coder",
                    "starcoder", "codegemma", "codestral", "stable-code", "granite-code")
EMBEDDING_HINTS = ("embed", "bge", "minilm", "e5-")
CHOICE_CACHE_S = 3.0                 # the model choice is reused for a few seconds (latency)
MAX_RELATED_SNIPPETS = 3
SINGLE_LINE_STOPS = ["\n"]
BLOCK_STOPS = ["\n\n\n"]

# Line comment of the languages whose related snippets can be shown to the model as comments
LINE_COMMENT = {
    **dict.fromkeys(("python", "shellscript", "yaml", "ruby", "perl", "r", "toml", "dockerfile", "makefile",
                     "powershell", "julia", "elixir", "coffeescript", "nim"), "#"),
    **dict.fromkeys(("javascript", "typescript", "javascriptreact", "typescriptreact", "java", "c", "cpp", "csharp",
                     "go", "rust", "kotlin", "swift", "php", "scala", "dart", "groovy", "objective-c", "zig",
                     "jsonc", "vue", "svelte"), "//"),
    **dict.fromkeys(("sql", "lua", "haskell", "ada", "elm"), "--"),
    **dict.fromkeys(("latex", "tex", "matlab", "erlang"), "%"),
}


def supports_fim(info: Any) -> bool:
    """True when the model accepts a suffix (Ollama "insert" capability; family hints only without capabilities)."""
    name = str(getattr(info, "name", "") or "").lower()
    if any(hint in name for hint in EMBEDDING_HINTS):
        return False
    capabilities = list(getattr(info, "capabilities", None) or [])
    if capabilities:
        return "insert" in capabilities
    return any(hint in name for hint in FIM_FAMILY_HINTS)


def is_block_position(prefix: str, suffix: str) -> bool:
    """The cursor is on an empty line (or only indentation before it and nothing after it): a block may follow."""
    line_before = prefix.rsplit("\n", 1)[-1]
    line_after = suffix.split("\n", 1)[0]
    return not line_before.strip() and not line_after.strip()


def related_header(related: list[dict], language: str, budget: int) -> str:
    """Snippets of other open files as comments of the language (empty when the language has no line comment)."""
    comment = LINE_COMMENT.get(str(language or "").lower())
    if not comment or budget <= 0:
        return ""
    lines: list[str] = []
    used = 0
    for item in (related or [])[:MAX_RELATED_SNIPPETS]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip("\n")
        path = str(item.get("path") or "").strip()[:200]
        if not text.strip():
            continue
        room = budget - used
        if room <= 80:
            break
        text = text[:room]
        block = [f"{comment} Related file: {path}" if path else f"{comment} Related code:"]
        block += [f"{comment} {line}".rstrip() for line in text.split("\n")]
        used += sum(len(line) + 1 for line in block)
        lines += block + [""]
    return "\n".join(lines) + ("\n" if lines else "")


def trim_prefix(prefix: str, limit: int) -> str:
    """The last `limit` characters, starting at a line boundary when the window cuts a line."""
    if len(prefix) <= limit:
        return prefix
    window = prefix[-limit:]
    newline = window.find("\n")
    return window[newline + 1:] if 0 <= newline < len(window) - 1 else window


def trim_suffix(suffix: str, limit: int) -> str:
    """The first `limit` characters, ending at a line boundary when the window cuts a line."""
    if len(suffix) <= limit:
        return suffix
    window = suffix[:limit]
    newline = window.rfind("\n")
    return window[:newline + 1] if newline > 0 else window


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" \t"))


def clean_completion(text: str, prefix: str, suffix: str, *, block: bool, max_lines: int) -> str:
    """
    The completion as inserted: single line -> up to the line end; block -> at most max_lines, ending before a blank
    line or a line that dedents below the cursor's block; text already present after the cursor is not repeated.
    """
    text = str(text or "").replace("\r\n", "\n")
    if not block:
        text = text.split("\n", 1)[0]
    else:
        lines = text.split("\n")
        start_indent = _indent(prefix.rsplit("\n", 1)[-1]) if prefix.rsplit("\n", 1)[-1].strip() == "" else None
        kept: list[str] = []
        for number, line in enumerate(lines):
            if number >= max_lines:
                break
            if number > 0 and not line.strip():
                break                                        # blank line: end of the block
            if number > 0 and start_indent is not None and _indent(line) < start_indent:
                break                                        # dedent below the block of the cursor
            kept.append(line)
        text = "\n".join(kept)
    # Do not repeat what is already after the cursor on the same line (e.g. the closing bracket)
    after = suffix.split("\n", 1)[0].strip()
    if after and text.rstrip().endswith(after):
        text = text.rstrip()[: -len(after)]
    return text.rstrip() if block else text.rstrip("\n")


@dataclass
class ModelChoice:
    model: str | None
    reason: str                     # ok | resident | disabled | no_fim_model | model_not_fim | would_evict | busy
    options: dict
    loaded: bool = True

    def as_dict(self) -> dict:
        return {"model": self.model, "reason": self.reason, "available": self.model is not None}


class EditorCompletion:
    """FIM completions with residency-aware model choice and a small LRU cache."""

    def __init__(self, settings, ollama, models, residency=None):
        self.settings = settings
        self._ollama = ollama
        self._models = models
        self._residency = residency
        self._cache: OrderedDict[str, str] = OrderedDict()
        self._choice: tuple[float, ModelChoice] | None = None

    # ------------------------------------------------------------------ model choice
    async def _fim_models(self) -> list:
        try:
            models = await self._models.list_models()
        except Exception as exc:
            logger.debug("Completion: models not listed: %s", exc)
            return []
        found = [m for m in models if getattr(m, "source", "ollama") == "ollama" and supports_fim(m)]
        return sorted(found, key=lambda m: (m.size_bytes or float("inf"), m.name))

    async def choose(self, refresh: bool = False) -> ModelChoice:
        cached = self._choice
        if cached and not refresh and time.monotonic() - cached[0] < CHOICE_CACHE_S:
            return cached[1]
        choice = await self._decide()
        self._choice = (time.monotonic(), choice)
        return choice

    async def _decide(self) -> ModelChoice:
        config = self.settings
        if not config.enabled:
            return ModelChoice(None, "disabled", {})
        gpu = getattr(self._ollama, "gpu", None)
        if gpu is not None and getattr(gpu, "generation_busy", False):
            return ModelChoice(None, "busy", {})
        candidates = await self._fim_models()
        wanted = str(config.model or "auto").strip()
        if wanted and wanted != "auto":
            info = await self._models.get(wanted)
            if info is None:
                return ModelChoice(None, "model_missing", {})
            if not supports_fim(info):
                return ModelChoice(None, "model_not_fim", {})
            candidates = [info]
        if not candidates:
            return ModelChoice(None, "no_fim_model", {})
        residency = self._residency
        if residency is None:
            return ModelChoice(candidates[0].name, "ok", {"num_ctx": int(config.num_ctx)}, loaded=False)
        main = await residency.resident_model()
        busy_main = main.name if main is not None and residency.turn_active else None
        main_name = main.name if main is not None else None
        for info in candidates:
            if info.name == busy_main:
                continue                                     # a turn is generating on it: no contention
            if info.name == main_name and not config.use_resident:
                continue
            if await residency.fits_alongside(info.name):    # already loaded, or loading it evicts nothing
                loaded = await residency.is_resident(info.name)
                options = await residency.resident_options(info.name) if loaded else {"num_ctx": int(config.num_ctx)}
                return ModelChoice(info.name, "resident" if info.name == main_name else "ok", options, loaded=loaded)
        if busy_main and any(info.name == busy_main for info in candidates):
            return ModelChoice(None, "busy", {})
        return ModelChoice(None, "would_evict", {})

    async def status(self) -> dict:
        choice = await self.choose(refresh=True)
        candidates = [m.name for m in await self._fim_models()]
        return {**choice.as_dict(), "enabled": bool(self.settings.enabled), "candidates": candidates}

    # ------------------------------------------------------------------ completion
    def _cache_get(self, key: str) -> str | None:
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        return None

    def _cache_put(self, key: str, value: str) -> None:
        self._cache[key] = value
        self._cache.move_to_end(key)
        while len(self._cache) > max(0, int(self.settings.cache_entries)):
            self._cache.popitem(last=False)

    async def complete(self, prefix: str, suffix: str, *, language: str = "", path: str = "",
                       related: list[dict] | None = None, multiline: bool | None = None) -> dict:
        started = time.monotonic()
        choice = await self.choose()
        if choice.model is None:
            return {"completion": "", "model": None, "reason": choice.reason, "cached": False, "elapsed_ms": 0}
        config = self.settings
        prefix = trim_prefix(str(prefix or ""), int(config.prefix_chars))
        suffix = trim_suffix(str(suffix or ""), int(config.suffix_chars))
        block = is_block_position(prefix, suffix) if multiline is None else bool(multiline)
        prompt = related_header(related or [], language, int(config.related_chars)) + prefix
        key = hashlib.sha1("\0".join((choice.model, str(block), prompt, suffix)).encode("utf-8")).hexdigest()
        cached = self._cache_get(key)
        if cached is not None:
            return {"completion": cached, "model": choice.model, "reason": choice.reason, "cached": True,
                    "elapsed_ms": int((time.monotonic() - started) * 1000)}
        options = {
            **choice.options,
            "num_predict": int(config.max_tokens) * (1 if not block else 2),
            "temperature": float(config.temperature),
            "top_p": 0.9,
            "stop": BLOCK_STOPS if block else SINGLE_LINE_STOPS,
        }
        timeout = float(config.timeout_s) if choice.loaded else float(config.load_timeout_s)
        result = await self._ollama.generate(choice.model, prompt, suffix=suffix, options=options, timeout_s=timeout)
        if not choice.loaded and self._residency is not None:
            self._residency.invalidate()                     # a model was loaded: ask Ollama again next time
            self._choice = None
        text = clean_completion(str((result or {}).get("response") or ""), prefix, suffix, block=block,
                                max_lines=int(config.max_lines))
        self._cache_put(key, text)
        elapsed = int((time.monotonic() - started) * 1000)
        logger.debug("Completion with %s in %d ms (%d chars, %s)", choice.model, elapsed, len(text),
                     "block" if block else "line")
        return {"completion": text, "model": choice.model, "reason": choice.reason, "cached": False,
                "elapsed_ms": elapsed}
