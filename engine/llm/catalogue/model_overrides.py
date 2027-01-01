"""
The owner's own texts for one model (UNS-13): its base instructions and its chat template, versioned, never lost.

  system_prompt   instructions added to the stable part of the system prompt of every turn with this model, as a
                  section of their own after the agent's (engine/agents/prompts/caller_instructions.py). They are
                  added, never a replacement: CarlEgid's rules, tools and permissions stay. Ollama and llama.cpp
                  models alike (the text travels in the request, no Modelfile).
  chat_template   the chat template of the model. A llama.cpp model is started with it (Jinja, llama-server
                  --chat-template-file, at its next start). Ollama's /api/chat takes no template in a request: an
                  Ollama model gets a local copy that carries it (a Go template, the syntax of Ollama's own,
                  engine/llm/catalogue/ollama_template_copies.py), asked for in place of the model while that version
                  is active. template_dialect tells the two apart: a Go template never goes to llama-server, a Jinja
                  one never to Ollama (each keeps its own then).

Every save appends a version; "back to default" only clears the active one, the versions stay and any of them can be
made active again. No override (the default, and a missing or unreadable file) = the turn exactly as before.

The file is data_dir/model_overrides.json, rewritten atomically; it is read again only when its mtime changes, so the
per-turn lookup is a stat.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SYSTEM_PROMPT, CHAT_TEMPLATE = "system_prompt", "chat_template"
KINDS = (SYSTEM_PROMPT, CHAT_TEMPLATE)
MAX_CHARS = {SYSTEM_PROMPT: 20_000, CHAT_TEMPLATE: 200_000}
FILE_NAME = "model_overrides.json"
TEMPLATE_DIR = "model_templates"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


GO_ACTION = re.compile(r"\{\{-?\s*(\.|\$|range\b|if\b|end\b|else\b|with\b|template\b|block\b|define\b|slice\b|len\b)")


def template_dialect(text: str) -> str:
    """'jinja' (llama.cpp, Hugging Face), 'go' (Ollama: {{ .Prompt }}, {{ range .Messages }}) or '' (neither)."""
    if "{%" in text or "{#" in text:
        return "jinja"
    return "go" if GO_ACTION.search(text) else ""


def safe_name(model: str) -> str:
    """A file name for a model name ("qwen3.5:9b" -> "qwen3.5_9b")."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model).strip("._") or "model"


class ModelOverrides:
    def __init__(self, data_dir: Path | str | None):
        self._dir = Path(data_dir) if data_dir else None
        self._cache: tuple[int, dict] | None = None

    @property
    def path(self) -> Path | None:
        return self._dir / FILE_NAME if self._dir else None

    # ------------------------------------------------------------------ #
    # Reading
    # ------------------------------------------------------------------ #

    def _data(self) -> dict:
        path = self.path
        if path is None:
            return {}
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return {}                                   # no file: no override (the default)
        if self._cache is None or self._cache[0] != stamp:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("Model overrides not read (%s): none applied", exc)
                data = {}
            self._cache = (stamp, data if isinstance(data, dict) else {})
        return self._cache[1]

    def _entry(self, data: dict, model: str, kind: str) -> dict:
        entry = ((data.get("models") or {}).get(model) or {}).get(kind)
        return entry if isinstance(entry, dict) else {}

    def current(self, model: str, kind: str) -> str:
        """The active text ("" = the default: nothing changes)."""
        entry = self._entry(self._data(), model, kind)
        active = entry.get("active")
        if not active:
            return ""
        return next((str(v.get("text") or "") for v in entry.get("versions") or [] if v.get("version") == active), "")

    def active_version(self, model: str, kind: str) -> int | None:
        """The active version's number (None = the default)."""
        active = self._entry(self._data(), model, kind).get("active")
        return int(active) if active else None

    def view(self, model: str) -> dict[str, Any]:
        """{kind: {active, text, versions: [{version, saved_at, chars}]}} newest version first."""
        data = self._data()
        out = {}
        for kind in KINDS:
            entry = self._entry(data, model, kind)
            versions = [{"version": v.get("version"), "saved_at": v.get("saved_at"), "chars": len(v.get("text") or "")}
                        for v in entry.get("versions") or []]
            out[kind] = {"active": entry.get("active") or None, "text": self.current(model, kind),
                         "versions": sorted(versions, key=lambda v: v["version"] or 0, reverse=True)}
        return out

    def version_text(self, model: str, kind: str, version: int) -> str | None:
        entry = self._entry(self._data(), model, kind)
        return next((str(v.get("text") or "") for v in entry.get("versions") or [] if v.get("version") == version), None)

    # ------------------------------------------------------------------ #
    # Writing (owner routes only)
    # ------------------------------------------------------------------ #

    def _write(self, data: dict) -> None:
        from engine.core.atomic_write import atomic_write

        path = self.path
        if path is None:
            raise ValueError("no data folder")
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=1))
        self._cache = None

    def _editable(self, model: str, kind: str) -> tuple[dict, dict]:
        if kind not in KINDS:
            raise ValueError(f"unknown override: {kind}")
        if not model.strip():
            raise ValueError("a model name is needed")
        data = json.loads(json.dumps(self._data()))     # a copy: the cache changes only after the write
        entry = data.setdefault("models", {}).setdefault(model, {}).setdefault(kind, {"active": None, "versions": []})
        return data, entry

    def save(self, model: str, kind: str, text: str) -> int:
        """A new version, made active (the active text again = no new version). Returns the active version."""
        if len(text) > MAX_CHARS.get(kind, 0):
            raise ValueError(f"{kind}: at most {MAX_CHARS.get(kind, 0)} characters")
        if not text.strip():
            raise ValueError(f"{kind}: the text is empty (use back to default)")
        data, entry = self._editable(model, kind)
        versions = entry.setdefault("versions", [])
        same = next((v for v in versions if v.get("text") == text), None)
        if same is not None and same.get("version") == entry.get("active"):
            return int(same["version"])
        number = max((int(v.get("version") or 0) for v in versions), default=0) + 1
        versions.append({"version": number, "text": text, "saved_at": _now()})
        entry["active"] = number
        self._write(data)
        return number

    def restore(self, model: str, kind: str, version: int | None) -> int | None:
        """version None = back to the default (the versions stay); a number = that version active again."""
        data, entry = self._editable(model, kind)
        if version is not None and not any(v.get("version") == version for v in entry.get("versions") or []):
            raise KeyError(version)
        entry["active"] = version
        self._write(data)
        return version

    def template_file(self, model: str) -> str:
        """The active chat template written to its own file for llama-server ("" = none: its own template; an Ollama
        Go template is never given to it)."""
        text = self.current(model, CHAT_TEMPLATE)
        if not text or self._dir is None or template_dialect(text) == "go":
            return ""
        path = self._dir / TEMPLATE_DIR / f"{safe_name(model)}.jinja"
        try:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                from engine.core.atomic_write import atomic_write

                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, text)
        except OSError as exc:
            logger.warning("Chat template of %s not written (%s): its own is used", model, exc)
            return ""
        return str(path)


_stores: dict[str, ModelOverrides] = {}


def overrides_for(settings: Any) -> ModelOverrides:
    """The store of these settings' data folder (one per folder: its mtime cache is shared)."""
    try:
        folder = str(settings.paths.data_dir)
    except AttributeError:
        folder = ""
    store = _stores.get(folder)
    if store is None:
        store = _stores[folder] = ModelOverrides(folder or None)
    return store


__all__ = ["CHAT_TEMPLATE", "KINDS", "MAX_CHARS", "ModelOverrides", "SYSTEM_PROMPT", "overrides_for", "safe_name",
           "template_dialect"]
