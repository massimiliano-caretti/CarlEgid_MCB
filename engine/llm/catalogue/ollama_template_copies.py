"""
The owner's chat template on an Ollama model (UNS-13 follow-up). Ollama's /api/chat takes no template in a request,
so CarlEgid makes a local copy of the model that carries it: POST /api/create {"model": copy, "from": base,
"template": text}. The copy shares the base's weights (nothing is downloaded, no Modelfile is written, the only new
blob is the template), and while its version is the active template the chat asks Ollama for the copy in place of the
base. The base model is never changed, and a copy is deleted only when the owner says yes.

  copy_name(base, version)    "<base>-carlegid-tpl-<version>", ":" and "/" made "-" (qwen3.5:9b v2 ->
                              qwen3.5-9b-carlegid-tpl-2); is_copy(name) recognises one (the model list hides them)
  TemplateCopies(folder, overrides, base_url)
    wire(model)               the name a request asks Ollama for: the copy while its version is the active
                              template, else the model itself (no copy, no override: exactly as before)
    as_base(entries)          /api/ps entries with an active copy's name written as its base (the rest of CarlEgid,
                              the residency, the warm state, the model bar, knows the base)
    sync(base, version, text) after a save or a restore: makes the copy of the active version when it is missing;
                              the copy it replaces, or the copy of a cleared template, becomes "old" and is returned
                              as `replaced`, for the owner to remove (remove) or keep
    remove(base, name)        ollama delete of one old copy of `base`: refused for any other name, the base above all
    view(base)                {"active": name | None, "old": [names]}

The record is <data_dir>/ollama_template_copies.json {base: {"active": {"name", "version"} | None, "old": [names]}},
rewritten atomically and read again only when its mtime changes (the per-call lookup is a stat). A model whose prompt
Ollama formats in its own code (RENDERER) gets no copy: the template would not be used (the route decides).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from engine.llm.catalogue.model_overrides import CHAT_TEMPLATE, ModelOverrides, overrides_for

logger = logging.getLogger(__name__)

FILE_NAME = "ollama_template_copies.json"
MARK = "-carlegid-tpl-"
COPY = re.compile(rf"{MARK}\d+(:latest)?$")
UNSAFE = re.compile(r"[^a-z0-9._-]+")
CREATE_TIMEOUT_S = 600.0                     # /api/create copies no weights: seconds; a slow disk gets room
CALL_TIMEOUT_S = 30.0


class CopyError(Exception):
    """A copy that could not be made or removed (the message says why, for the panel)."""


def copy_name(base: str, version: int) -> str:
    stem = UNSAFE.sub("-", base.lower().removesuffix(":latest")).strip("-._") or "model"
    return f"{stem[:120]}{MARK}{int(version)}"


def is_copy(name: str) -> bool:
    return bool(COPY.search(str(name or "")))


def _bare(name: str) -> str:
    return str(name or "").removesuffix(":latest")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TemplateCopies:
    def __init__(self, folder: Path | str | None, overrides: ModelOverrides, base_url: str,
                 transport: httpx.AsyncBaseTransport | None = None):
        self._dir = Path(folder) if folder else None
        self._overrides = overrides
        self._base_url = base_url.rstrip("/")
        self._transport = transport                  # tests: a fake Ollama
        self._cache: tuple[int, dict] | None = None

    @property
    def path(self) -> Path | None:
        return self._dir / FILE_NAME if self._dir else None

    # ------------------------------------------------------------------ #
    # The record
    # ------------------------------------------------------------------ #

    def _data(self) -> dict:
        path = self.path
        if path is None:
            return {}
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return {}                                # no file: no copy (the default)
        if self._cache is None or self._cache[0] != stamp:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                logger.warning("Template copies not read (%s): the base models are used", exc)
                data = {}
            self._cache = (stamp, data if isinstance(data, dict) else {})
        return self._cache[1]

    def _write(self, data: dict) -> None:
        from engine.core.atomic_write import atomic_write

        if self.path is None:
            raise CopyError("no data folder")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=1))
        self._cache = None

    def _entry(self, base: str) -> dict:
        entry = self._data().get(base)
        return entry if isinstance(entry, dict) else {}

    def view(self, base: str) -> dict[str, Any]:
        entry = self._entry(base)
        active = entry.get("active") if isinstance(entry.get("active"), dict) else None
        return {"active": active.get("name") if active else None, "old": [str(n) for n in entry.get("old") or []]}

    # ------------------------------------------------------------------ #
    # Per call (a stat or two)
    # ------------------------------------------------------------------ #

    def wire(self, model: str) -> str:
        active = self._entry(model).get("active")
        if not isinstance(active, dict) or not active.get("name"):
            return model
        if self._overrides.active_version(model, CHAT_TEMPLATE) != active.get("version"):
            return model                             # another version, or back to default: the base
        return str(active["name"])

    def as_base(self, entries: list[dict]) -> list[dict]:
        data = self._data()
        if not data:
            return entries
        bases = {str(e["active"]["name"]): base for base, e in data.items()
                 if isinstance(e, dict) and isinstance(e.get("active"), dict) and e["active"].get("name")}
        out = []
        for entry in entries:
            base = bases.get(_bare(entry.get("name") or entry.get("model") or ""))
            out.append({**entry, "name": base, "model": base} if base and self.wire(base) != base else entry)
        return out

    # ------------------------------------------------------------------ #
    # Ollama
    # ------------------------------------------------------------------ #

    def _http(self, timeout: float) -> httpx.AsyncClient:
        from engine.core.platform.http_client import LOCAL, make_client

        return make_client(LOCAL, timeout=httpx.Timeout(timeout, connect=10), transport=self._transport)

    async def _exists(self, http: httpx.AsyncClient, name: str) -> bool:
        response = await http.post(f"{self._base_url}/api/show", json={"model": name})
        return response.status_code == 200

    @staticmethod
    def _reason(response: httpx.Response) -> str:
        try:
            return str(response.json().get("error") or response.text)[:300]
        except ValueError:
            return response.text[:300]

    async def _create(self, base: str, name: str, text: str) -> None:
        async with self._http(CREATE_TIMEOUT_S) as http:
            if await self._exists(http, name):
                raise CopyError(f"a model named {name} already exists in Ollama and is not CarlEgid's copy: "
                                "nothing was changed")
            response = await http.post(f"{self._base_url}/api/create",
                                       json={"model": name, "from": base, "template": text, "stream": False})
        if response.status_code != 200:
            raise CopyError(f"Ollama did not make the copy {name}: {self._reason(response)}")

    # ------------------------------------------------------------------ #
    # The owner's changes
    # ------------------------------------------------------------------ #

    async def sync(self, base: str, version: int | None, text: str) -> dict[str, Any]:
        """
        The copy of the active version (version None or no text = none). {"copy", "replaced", "created", "error"}:
        a copy Ollama refused leaves the base in use (copy None) and says why; the copy it would have replaced is
        old all the same (the chat no longer asks for it).
        """
        data = json.loads(json.dumps(self._data()))
        entry = data.setdefault(base, {"active": None, "old": []})
        old = [str(n) for n in entry.get("old") or []]
        active = entry.get("active") if isinstance(entry.get("active"), dict) else None
        wanted = copy_name(base, version) if version and text.strip() else None
        replaced, created, error = None, False, ""
        if active and active.get("name") != wanted:
            replaced = str(active["name"])
            old.append(replaced)
            active = None
        if wanted:
            ours = active is not None or wanted in old          # made by CarlEgid for this base before
            old = [name for name in old if name != wanted]
            try:
                async with self._http(CALL_TIMEOUT_S) as http:
                    present = ours and await self._exists(http, wanted)
                if not present:
                    await self._create(base, wanted, text)
                    created = True
                active = {"name": wanted, "version": int(version or 0), "made_at": _now()}
            except (CopyError, httpx.HTTPError) as exc:
                error = str(exc) if isinstance(exc, CopyError) else f"Ollama not reached: {type(exc).__name__}"
                active, wanted = None, None
        entry["active"], entry["old"] = active, list(dict.fromkeys(old))
        self._write(data)
        if created:
            logger.info("Chat template copy of %s made in Ollama: %s", base, wanted)
        return {"copy": wanted, "replaced": replaced, "created": created, "error": error}

    async def remove(self, base: str, name: str) -> None:
        """Deletes one old copy of `base` (never the base, never a name CarlEgid did not make for it)."""
        entry = self._entry(base)
        if name == base or _bare(name) == _bare(base) or not is_copy(name) or name not in (entry.get("old") or []):
            raise CopyError(f"{name} is not an old template copy of {base}: nothing was deleted")
        async with self._http(CALL_TIMEOUT_S) as http:
            response = await http.request("DELETE", f"{self._base_url}/api/delete", json={"model": name})
        if response.status_code not in (200, 404):   # 404: already gone (removed outside CarlEgid)
            raise CopyError(f"Ollama did not delete {name}: {self._reason(response)}")
        data = json.loads(json.dumps(self._data()))
        data[base]["old"] = [n for n in data[base].get("old") or [] if n != name]
        self._write(data)
        logger.info("Chat template copy of %s deleted from Ollama: %s", base, name)


_stores: dict[str, TemplateCopies] = {}


def copies_for(settings: Any) -> TemplateCopies:
    """The copies of these settings' data folder (one per folder: the mtime cache is shared with the client's hook)."""
    try:
        folder = str(settings.paths.data_dir)
    except AttributeError:
        folder = ""
    base_url = str(getattr(getattr(settings, "ollama", None), "base_url", "") or "http://127.0.0.1:11434")
    store = _stores.get(folder)
    if store is None or store._base_url != base_url.rstrip("/"):
        store = _stores[folder] = TemplateCopies(folder or None, overrides_for(settings), base_url)
    return store


__all__ = ["CopyError", "TemplateCopies", "copies_for", "copy_name", "is_copy"]
