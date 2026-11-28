"""
The panel's remote provider connections (UNS-27, Settings > Models > Remote providers): owner only, OFF by default.

  GET    /api/models/providers                    each provider: on or off, where its key comes from (never the key),
                                                  its models ("<model>@<name>"), the last error, its keys page
  PUT    /api/models/providers/{name}             {api_key?, connected?}: the key to the secret store (mode 600, never
                                                  logged); connected written as remote_models.<name> into
                                                  config/settings.local.yaml (a backup first) and applied at once
  POST   /api/models/providers/{name}/test        reads the provider's model list now: {ok, models, ms, error}
  DELETE /api/models/providers/{name}/key         removes the stored key (the panel asks first)

A connected provider's models appear in the model menu with the "leaves this computer" mark and are used only when
the owner picks one for a chat (engine/llm/backends/openai_compatible/providers.py says who else never uses them).
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import Contract, typed
from engine.api.contracts.chat import Ok
from engine.api.dependencies import get_services, require_owner
from engine.core.i18n import msg
from engine.core.service_views import ModelAccess

router = APIRouter(prefix="/api/models/providers", tags=["models"], dependencies=[Depends(require_owner)])
BACKUP_TAG = "providers"


class ProviderChange(BaseModel):
    api_key: str | None = Field(default=None, max_length=1000)     # None = kept as stored
    connected: bool | None = None                                   # None = left as it is


class Provider(Contract):
    name: str
    label: str
    connected: bool
    key_source: str | None          # env | file | None
    models: list[str]
    error: str
    keys_page: str
    leaves_computer: bool


class ProviderTest(Contract):
    ok: bool
    models: int
    ms: int
    error: str


def ensure_backend(services: ModelAccess, *, transport: Any = None):
    """
    The remote backend, attached now if the engine started without one (no endpoint was on), else told to read its
    endpoints again (the panel switched a connection on or off: no restart). None when nothing is on.
    """
    backend = services.remote_models
    if backend is not None:
        backend.reload(services.settings.remote_models)
        services.models.sync_extra()
        return backend
    from engine.agents.loop.remote_gate import attach_settings, before_send
    from engine.integrations.remote_model_secrets import reader
    from engine.llm.backends.openai_compatible.backend import attach_remote_models

    attach_settings(services.settings)
    backend = attach_remote_models(services, credentials=reader(services.settings), gate=before_send,
                                   transport=transport)
    services.remote_models = backend
    if services.residency is not None:
        services.residency.remote = backend             # a remote model takes no memory here
    return backend


def _preset(name: str):
    from engine.llm.backends.openai_compatible.providers import PRESETS

    if name not in PRESETS:
        raise HTTPException(status_code=404, detail=msg("Unknown provider: {name}", name=name))
    return PRESETS[name]


def _row(services: ModelAccess, name: str) -> dict:
    from engine.integrations.remote_model_secrets import sources
    from engine.llm.backends.openai_compatible.providers import PRESETS, switched_on

    preset, backend = PRESETS[name], services.remote_models
    entry = backend.endpoints.get(name) if backend is not None else None
    on = switched_on(services.settings.remote_models, name) and entry is not None and entry.owner_only
    return {"name": name, "label": preset.label, "connected": on, "key_source": sources(services.settings, name)["api_key"],
            "models": [f"{model}@{name}" for model, _ in backend.offered(entry)] if on else [],
            "error": backend.errors.get(name, "") if on else "", "keys_page": preset.keys_page, "leaves_computer": True}


@router.get("", **typed(list[Provider]))
async def providers(services: ModelAccess = Depends(get_services)):
    from engine.llm.backends.openai_compatible.providers import PRESETS

    return [_row(services, name) for name in PRESETS]


def _write_switch(name: str, on: bool, data_dir) -> None:
    from engine.app.launch import config_file
    from engine.core.settings.config_files import local_config_path
    from engine.core.settings.local_edit import write_local_values

    try:
        write_local_values([(("remote_models", name), bool(on))], local_config_path(config_file()),
                           data_dir / "settings_backups", BACKUP_TAG)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@router.put("/{name}", **typed(Provider))
async def change(name: str, body: ProviderChange, services: ModelAccess = Depends(get_services)):
    from engine.integrations.remote_model_secrets import save

    _preset(name)
    if body.api_key is not None:
        await asyncio.to_thread(save, services.settings, name, None, body.api_key)
    if body.connected is not None and body.connected != bool(getattr(services.settings.remote_models, name)):
        await asyncio.to_thread(_write_switch, name, body.connected, services.settings.paths.data_dir)
        setattr(services.settings.remote_models, name, bool(body.connected))
    backend = ensure_backend(services)
    if backend is not None and name in backend.endpoints and body.connected is not False:
        await backend.refresh()                         # its model list read once now (no key: the error says so)
        services.models.sync_extra()
    return _row(services, name)


@router.post("/{name}/test", **typed(ProviderTest))
async def test(name: str, services: ModelAccess = Depends(get_services)) -> Any:
    _preset(name)
    backend = services.remote_models
    if backend is None or name not in backend.endpoints:
        raise HTTPException(status_code=409, detail=msg("Connect {name} first", name=_preset(name).label))
    result = await backend.probe(name)
    services.models.sync_extra()
    return {"ok": result["ok"], "models": result["models"], "ms": result["ms"], "error": str(result.get("error") or "")}


@router.delete("/{name}/key", **typed(Ok))
async def remove_key(name: str, services: ModelAccess = Depends(get_services)):
    from engine.integrations.remote_model_secrets import save

    _preset(name)
    await asyncio.to_thread(save, services.settings, name, None, "")
    return {"ok": True}
