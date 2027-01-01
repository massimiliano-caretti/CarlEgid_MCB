"""
Model routes: list, refresh, import of the local GGUF files into Ollama, the remote endpoints' secrets (remote_models),
and the chat options of a model (UNS-13, owner only: its base instructions and chat template overrides, versioned and
never lost, engine/llm/catalogue/model_overrides.py; an Ollama model's template lives in a local copy of the model,
engine/llm/catalogue/ollama_template_copies.py, the old copies deleted only on the owner's yes; the card's family
sampling of chat turns; quantisation and fine-tuned). The "preserve reasoning" switch of the same dialog is a browser preference sent with each chat request.
"""

import asyncio
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.dependencies import get_access, get_services, require_owner
from engine.api.contracts.devices import (ContextChoices, ContextChoiceSet, ModelCard, ModelChatOptions, OverrideSaved,
                                         OverrideVersion, TemplateCopyRemoved)
from engine.api.contracts.system import Model
from engine.api.contracts import Contract, typed
from engine.core.i18n import msg
from engine.core.service_views import ChatModels, ModelAccess, SettingsView
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/models", tags=["models"])


class ImportRequest(BaseModel):
    name: str


def _visible(models):
    """Embedding models only serve the memory: you do not chat with them (bge-m3 too, whose name does not say it: with
    only the embedding model installed the list was not empty and the first-run model guide never opened)."""
    return [m.to_dict() for m in models if not m.embedding_only]


async def _reachable(services: SettingsView, read):
    """A model list from Ollama; Ollama off or unreachable is a clear 503, not an unhandled error (which reached the
    browser without its CORS headers: "Failed to fetch")."""
    try:
        return _visible(await read())
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=msg("Ollama does not answer at {url}",
                                                        url=services.settings.ollama.base_url)) from exc


def _for(access: Access, services: ChatModels, rows: list[dict]) -> list[dict]:
    """The owner sees every model; anyone else not the panel's provider connections (UNS-27) nor the Hugging Face
    folders still to convert, and (FEAT-19) only the models their groups allow, when a group lists some."""
    if access.owner:
        return rows
    from engine.security.auth.user_groups import allowed

    backend = services.remote_models
    permitted = allowed(services, access.user_id, "model")
    return [row for row in rows if row.get("source") != "convertible"
            and not (row.get("source") == "remote" and backend is not None and backend.owner_only(row["name"]))
            and (permitted is None or row["name"] in permitted)]


@router.get("", **typed(list[Model]))
async def list_models(check: bool = False, services: ChatModels = Depends(get_services),
                      access: Access = Depends(get_access)):
    """check=true (the person opened the model list): the names are compared with Ollama's first (one /api/tags)."""
    return _for(access, services, await _reachable(services, lambda: services.models.list_models(check=check)))


@router.post("/refresh", dependencies=[Depends(require_owner)], **typed(list[Model]))
async def refresh_models(services: ModelAccess = Depends(get_services)):
    return await _reachable(services, services.models.refresh)


@router.post("/import", dependencies=[Depends(require_owner)], **typed(Model))
async def import_model(body: ImportRequest, services: ModelAccess = Depends(get_services)):
    try:
        return (await services.models.import_gguf(body.name)).to_dict()
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc


# --------------------------------------------------------------------------- #
# Measured model card (engine/llm/catalogue/model_card.py)
# --------------------------------------------------------------------------- #

@router.get("/card", **typed(ModelCard))
async def model_card(name: str, services: ModelAccess = Depends(get_services)):
    """What CarlEgid measured about this model on this machine: tool calls, edits, speeds, context, benchmarks."""
    from engine.llm.catalogue.model_card import build_card

    if not await services.models.get(name):
        raise HTTPException(status_code=404, detail="Model not found")
    return await build_card(services, name)


@router.get("/cards", **typed(dict[str, dict[str, Any]]))
async def model_cards(services: ModelAccess = Depends(get_services)):
    """
    The measured judgement of every installed model (for the model menu: a warning on a model measured weak at tool
    calls, and on the router's models): {model: {weak, measured, calls, invalid, repaired, reasons, tool_reliability}}.
    tool_reliability: the share of its last steps with tools that called one (None until measured).
    """
    from engine.llm.catalogue.model_card import measured_weak
    from engine.llm.catalogue.tool_reliability import reliability_for

    result = {}
    for info in _visible(await services.models.list_models()):
        if info.get("tools"):
            result[info["name"]] = {**(await measured_weak(services, info["name"])).as_dict(),
                                    "tool_reliability": await reliability_for(services, info["name"])}
    return result


@router.get("/queue", dependencies=[Depends(require_owner)])
async def model_queue(services: ModelAccess = Depends(get_services)):
    """
    Owner only: turns running and turns queued because two users need two models that cannot stay loaded together
    (engine/llm/catalogue/model_queue.py). Models and waiting times only, never who is waiting.
    """
    from engine.llm.catalogue.model_queue import queue_enabled, queue_for

    return {"enabled": queue_enabled(services.settings), **queue_for(services).snapshot()}


# --------------------------------------------------------------------------- #
# Manual context window (model menu): auto / 8k / 16k / 32k / 64k / model max
# --------------------------------------------------------------------------- #

class ContextChoice(BaseModel):
    model: str                      # model name, or "*" for every model without its own choice ("Auto" in the menu)
    context: str | int = "auto"


@router.get("/context", **typed(ContextChoices))
async def context_choices(services: ModelAccess = Depends(get_services)):
    from engine.llm.residency.memory_planner import CONTEXT_CHOICES

    planner = services.memory_planner
    decisions = planner.context_decisions() if hasattr(planner, "context_decisions") else {}
    # decisions: the context chosen for each model this session and why (shown under the menu)
    return {"choices": list(CONTEXT_CHOICES), "overrides": planner.context_overrides(), "decisions": decisions,
            "yarn": getattr(getattr(planner, "policy", None), "yarn", "off")}


@router.post("/context", dependencies=[Depends(require_owner)], **typed(ContextChoiceSet))
async def set_context_choice(body: ContextChoice, services: ModelAccess = Depends(get_services)):
    """
    Sets the context of a model. The context is decided once per load: when the choice changes a loaded
    model is reloaded at the next message (warning in the answer); a rough check warns when it will not fit in VRAM.
    """
    from engine.core.i18n import msg
    from engine.llm.residency.memory_planner import ALL_MODELS

    planner = services.memory_planner
    model = None if body.model == ALL_MODELS else await services.models.get(body.model)
    if body.model != ALL_MODELS and model is None:
        raise HTTPException(status_code=404, detail=msg("Model not available: {model}. Import it or choose another one.",
                                                         model=body.model))
    try:
        changed = planner.set_context_override(body.model, body.context)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=msg("Unknown context choice: {choice}", choice=str(body.context))) from exc
    choice = planner.context_overrides().get(body.model, "auto")
    warnings, fit = [], None
    loaded = {entry.get("name") for entry in (await planner.resources()).get("models", [])} if changed else set()
    if changed and (body.model in loaded or (body.model == ALL_MODELS and loaded)):
        warnings.append(msg("The model will be reloaded with the new context at the next message (a few seconds; "
                            "its prompt cache is lost)"))
    if model is not None and choice != "auto":
        tokens = planner.override_tokens(choice, model.context_length or 0, services.context_builder.context_window(model))
        try:
            details = (await services.ollama.show_model(model.name)).get("model_info") or {}
        except Exception:
            details = {}
        fit = {"context": tokens, **await planner.fit_estimate(model, tokens, details)}
        if fit["fits"] is False:
            warnings.append(msg("With a {context} context the model needs about {needed} MB of VRAM but about {available} MB "
                                "are available: part of it will run on the CPU (slower)",
                                context=tokens, needed=fit["needed_mb"], available=fit["available_mb"]))
    return {"model": body.model, "context": choice, "changed": changed, "fit": fit, "warnings": warnings}


# --------------------------------------------------------------------------- #
# Remote endpoints (remote_models): status and secrets (engine/integrations/remote_model_secrets.py)
# --------------------------------------------------------------------------- #

class RemoteSecret(BaseModel):
    base_url: str | None = None     # None = kept as stored; "" = removed
    api_key: str | None = None


class RemoteEndpoint(Contract):
    name: str
    configured: bool                # listed in remote_models.endpoints (and remote_models.enabled)
    base_url_source: str | None     # env | file | settings | None: where the address comes from (never the values)
    api_key_source: str | None
    models: list[str]
    error: str


def _endpoint_names(services: SettingsView) -> set[str]:
    """The owner's own endpoints (the panel's provider connections have their routes: model_providers.py)."""
    from engine.llm.backends.openai_compatible.endpoints import own_endpoints

    return set(own_endpoints(services.settings.remote_models))


@router.get("/remote", dependencies=[Depends(require_owner)], **typed(list[RemoteEndpoint]))
async def remote_endpoints(services: ModelAccess = Depends(get_services)):
    """Owner only: the configured remote endpoints, where their secrets come from, their models (no secret value)."""
    from engine.integrations.remote_model_secrets import sources

    backend = services.remote_models
    rows = []
    for name in sorted(_endpoint_names(services)):
        found = sources(services.settings, name)
        entry = backend.endpoints.get(name) if backend is not None else None
        if found["base_url"] is None and entry is not None and entry.base_url:
            found["base_url"] = "settings"
        rows.append({"name": name, "configured": entry is not None, "base_url_source": found["base_url"],
                     "api_key_source": found["api_key"],
                     "models": [f"{model}@{name}" for model, _ in backend.offered(entry)] if entry else [],
                     "error": (backend.errors.get(name, "") if backend is not None else "")})
    return rows


@router.put("/remote/{name}/secret", dependencies=[Depends(require_owner)])
async def save_remote_secret(name: str, body: RemoteSecret, services: ModelAccess = Depends(get_services)):
    """Owner only: stores the address and / or the API key of an endpoint in the protected secret file."""
    from engine.integrations.remote_model_secrets import save

    if name not in _endpoint_names(services):
        raise HTTPException(status_code=404, detail=msg("Unknown remote endpoint: {endpoint}", endpoint=name))
    save(services.settings, name, body.base_url, body.api_key)
    if services.remote_models is not None:
        await services.remote_models.refresh()
        services.models.sync_extra()
    return {"ok": True}


@router.delete("/remote/{name}/secret", dependencies=[Depends(require_owner)])
async def delete_remote_secret(name: str, services: SettingsView = Depends(get_services)):
    from engine.integrations.remote_model_secrets import delete

    if name not in _endpoint_names(services):
        raise HTTPException(status_code=404, detail=msg("Unknown remote endpoint: {endpoint}", endpoint=name))
    delete(services.settings, name)
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Chat options of a model (the model panel's "Chat options" dialog, UNS-13): owner only
# --------------------------------------------------------------------------- #

Kind = Literal["system_prompt", "chat_template"]


class OverrideText(BaseModel):
    model: str = Field(max_length=300)
    kind: Kind
    text: str = Field(max_length=200_000)


class OverrideRestore(BaseModel):
    model: str = Field(max_length=300)
    kind: Kind
    version: int | None = None           # None = back to the default (the versions are kept)


class CopyRemoval(BaseModel):
    model: str = Field(max_length=300)
    name: str = Field(max_length=400)    # one old template copy of the model


async def _model(services: ModelAccess, name: str):
    model = await services.models.get(name)
    if model is None:
        raise HTTPException(status_code=404, detail=msg("Model not available: {model}. Import it or choose another one.",
                                                        model=name))
    return model


async def _own_template(services: ModelAccess, model) -> tuple[str, str]:
    """(the model's own template, where an override applies)."""
    from engine.llm.catalogue.model_traits import renderer_of_modelfile

    if model.source == "llamacpp" and model.gguf_path:
        from engine.llm.backends.llamacpp.gguf_header import read_header

        try:
            header = await asyncio.to_thread(read_header, model.gguf_path)
        except (OSError, ValueError):
            return "", "llamacpp"
        return str(header.get("template") or ""), "llamacpp"
    if model.source != "ollama":
        return "", "none"
    try:
        shown = await services.ollama.show_model(model.name)
    except Exception:
        return "", "ollama"
    renderer = renderer_of_modelfile(shown.get("modelfile"))
    return str(shown.get("template") or ""), ("renderer" if renderer else "ollama")


@router.get("/chat-options", dependencies=[Depends(require_owner)], **typed(ModelChatOptions))
async def chat_options(name: str, services: ModelAccess = Depends(get_services)):
    from engine.llm.catalogue.family_chat_sampling import panel_view
    from engine.llm.catalogue.model_overrides import overrides_for

    from engine.llm.catalogue.ollama_template_copies import copies_for

    model = await _model(services, name)
    template, applies = await _own_template(services, model)
    return {"model": model.name, "source": model.source, "quantization": model.quantization,
            "fine_tuned": model.fine_tuned, "overrides": overrides_for(services.settings).view(model.name),
            "default_template": template, "template_applies": applies,
            "template_copy": copies_for(services.settings).view(model.name),
            "family_sampling": panel_view(model, services.settings)}


async def _template_copy(services: ModelAccess, name: str, kind: str) -> dict | None:
    """After a chat template change of an Ollama model: its copy follows the active version (None for anything else).
    A RENDERER model gets none (the template would not be used), nor does a template in llama.cpp's Jinja syntax."""
    from engine.llm.catalogue.model_overrides import CHAT_TEMPLATE, overrides_for, template_dialect
    from engine.llm.catalogue.ollama_template_copies import copies_for

    if kind != CHAT_TEMPLATE:
        return None
    model = await services.models.get(name)
    if model is None or model.source != "ollama":
        return None
    copies = copies_for(services.settings)
    store = overrides_for(services.settings)
    version, text = store.active_version(name, CHAT_TEMPLATE), store.current(name, CHAT_TEMPLATE)
    _, applies = await _own_template(services, model)
    error = ""
    if version and applies != "ollama":
        version, error = None, msg("Ollama formats this model's prompt in its own code (RENDERER): no copy was made.")
    elif version and template_dialect(text) == "jinja":
        version, error = None, msg("This template is written for llama.cpp (Jinja): Ollama needs its own syntax, like "
                                   "the model's own template shown here. No copy was made.")
    if not version and not copies.view(name)["active"]:
        return {"copy": None, "replaced": None, "created": False, "error": error} if error else None
    result = await copies.sync(name, version, text)
    return {**result, "error": result.get("error") or error}


@router.get("/chat-options/version", dependencies=[Depends(require_owner)], **typed(OverrideVersion))
async def override_version(name: str, kind: Kind, version: int, services: ModelAccess = Depends(get_services)):
    from engine.llm.catalogue.model_overrides import overrides_for

    text = overrides_for(services.settings).version_text(name, kind, version)
    if text is None:
        raise HTTPException(status_code=404, detail=msg("Version not found"))
    return {"version": version, "text": text}


@router.put("/chat-options", dependencies=[Depends(require_owner)], **typed(OverrideSaved))
async def save_override(body: OverrideText, services: ModelAccess = Depends(get_services)):
    """A new version of the text, made active (the previous ones are kept)."""
    from engine.llm.catalogue.model_overrides import overrides_for

    await _model(services, body.model)
    try:
        active = overrides_for(services.settings).save(body.model, body.kind, body.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": body.model, "kind": body.kind, "active": active,
            "template_copy": await _template_copy(services, body.model, body.kind)}


@router.post("/chat-options/restore", dependencies=[Depends(require_owner)], **typed(OverrideSaved))
async def restore_override(body: OverrideRestore, services: ModelAccess = Depends(get_services)):
    """Back to the default (version null) or a saved version active again; nothing is deleted."""
    from engine.llm.catalogue.model_overrides import overrides_for

    try:
        active = overrides_for(services.settings).restore(body.model, body.kind, body.version)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=msg("Version not found")) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"model": body.model, "kind": body.kind, "active": active,
            "template_copy": await _template_copy(services, body.model, body.kind)}


@router.post("/chat-options/copy/remove", dependencies=[Depends(require_owner)], **typed(TemplateCopyRemoved))
async def remove_template_copy(body: CopyRemoval, services: ModelAccess = Depends(get_services)):
    """The owner said yes: one OLD template copy of the model is deleted from Ollama (the model itself never)."""
    from engine.llm.catalogue.ollama_template_copies import CopyError, copies_for

    try:
        await copies_for(services.settings).remove(body.model, body.name)
    except CopyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail=msg("Ollama does not answer at {url}",
                                                        url=services.settings.ollama.base_url)) from exc
    return {"model": body.model, "name": body.name}
