"""
The Synthetic data page (UNS-5, interface/js/components/data_builder_page.js), owner only, mounted with the
fine-tuning feature. A recipe of blocks is validated, previewed on a few rows, then run in full as a background job
(engine/domains/science/mlresearch/data_builder/jobs.py) that writes a NEW training-ready dataset folder through the
dataset importer; a full run and a resume need the page's explicit confirmation (`confirm: true`, else 428 with what
the run would do). The data builder's modules are imported at the first call, never at the engine's start.

A recipe is given as `recipe` (a mapping), `text` (YAML / JSON) or `name` (a saved one, or a shipped example with
`example: true`); relative seed paths start from the owner's recipes folder (an example's from its own folder).

  GET    /api/data-builder/catalog                  block kinds, recipes (the owner's, then the examples), formats
  GET    /api/data-builder/recipes/{name}           ?example=true for a shipped example
  PUT    /api/data-builder/recipes/{name}           {recipe | text, overwrite}   409 when it exists and not overwrite
  DELETE /api/data-builder/recipes/{name}           to CarlEgid's Trash (recoverable)
  POST   /api/data-builder/validate                 {recipe | text | name}   every problem, the run order
  POST   /api/data-builder/preview                  {..., rows}   the first rows and the full run's estimate
  POST   /api/data-builder/runs                     {..., confirm}   queued (one run at a time)
  GET    /api/data-builder/runs                     every run newest first (polled by the page only while one runs)
  GET    /api/data-builder/runs/{id}                its state, progress and first rows
  POST   /api/data-builder/runs/{id}/stop
  POST   /api/data-builder/runs/{id}/resume         {confirm}
"""

from __future__ import annotations

import asyncio
import importlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.data_builder import (DataBuilderCatalog, DataBuilderPreview, DataBuilderRecipe,
                                               DataBuilderRemoved, DataBuilderReport, DataBuilderRun, DataBuilderRuns,
                                               DataBuilderSaved)
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView, ToolTurn
from engine.security.auth.access_policy import Access

router = APIRouter(prefix="/api/data-builder", tags=["data-builder"], dependencies=[Depends(require_owner)])
PACKAGE = "engine.domains.science.mlresearch.data_builder"


class _Later:
    """A module of the data builder imported at its first attribute read (nothing of it at the engine's start)."""

    def __init__(self, name: str):
        self._name, self._module = name, None

    def __getattr__(self, attribute: str):
        if self._module is None:
            self._module = importlib.import_module(f"{PACKAGE}.{self._name}")
        return getattr(self._module, attribute)


blocks, jobs, recipes, store = _Later("blocks"), _Later("jobs"), _Later("recipe"), _Later("store")
wiring = _Later("wiring")


class BuilderRecipeBody(BaseModel):
    recipe: dict[str, Any] | None = None
    text: str | None = None
    name: str | None = None
    example: bool = False


class BuilderPreviewBody(BuilderRecipeBody):
    rows: int = 5


class BuilderRunBody(BuilderRecipeBody):
    confirm: bool = False


class BuilderSaveBody(BaseModel):
    recipe: dict[str, Any] | None = None
    text: str | None = None
    overwrite: bool = False


class BuilderConfirmBody(BaseModel):
    confirm: bool = False


# --------------------------------------------------------------------------- #
# The recipe of a request
# --------------------------------------------------------------------------- #

def _recipe(services: SettingsView, body: BuilderRecipeBody | BuilderSaveBody) -> tuple[dict, Path]:
    """(the recipe's data, the folder its relative paths start from); 400 / 404 with the reason."""
    try:
        if body.recipe is not None:
            return body.recipe, store.folder(services.settings)
        if body.text is not None:
            return recipes.parse(body.text), store.folder(services.settings)
        if isinstance(body, BuilderRecipeBody) and body.name:
            return store.read(services.settings, body.name, body.example)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"no recipe named {body.name}") from None
    except ValueError as exc:                          # RecipeError, a bad name
        raise HTTPException(status_code=400, detail=str(exc)) from None
    raise HTTPException(status_code=400, detail="give the recipe (recipe, text or name)")


def _lookup(function, *args):
    try:
        return function(*args)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


# --------------------------------------------------------------------------- #
# Catalogue and recipes
# --------------------------------------------------------------------------- #

@router.get("/catalog", **typed(DataBuilderCatalog))
async def catalog(services: SettingsView = Depends(get_services)):
    listed = await asyncio.to_thread(store.listing, services.settings)
    return {"kinds": blocks.describe(), "recipes": listed, "formats": list(recipes.FORMATS),
            "defaults": {**recipes.TOP_LEVEL, "output": recipes.OUTPUT_OPTIONS}}


@router.get("/recipes/{name}", **typed(DataBuilderRecipe))
async def read_recipe(name: str, example: bool = False, services: SettingsView = Depends(get_services)):
    data, _ = _recipe(services, BuilderRecipeBody(name=name, example=example))
    return {"name": name, "recipe": data, "text": recipes.dump(data), "example": example}


@router.put("/recipes/{name}", **typed(DataBuilderSaved))
async def save_recipe(name: str, body: BuilderSaveBody, services: SettingsView = Depends(get_services)):
    data, _ = _recipe(services, body)
    try:
        path = await asyncio.to_thread(store.save, services.settings, name, data, body.overwrite)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"name": name, "path": str(path)}


@router.delete("/recipes/{name}", **typed(DataBuilderRemoved))
async def delete_recipe(name: str, services: SettingsView = Depends(get_services)):
    try:
        removed = await asyncio.to_thread(store.to_trash, services.settings, services, name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if not removed:
        raise HTTPException(status_code=404, detail=f"no recipe named {name}")
    return {"removed": True, "name": name}


# --------------------------------------------------------------------------- #
# Validate, preview, run
# --------------------------------------------------------------------------- #

@router.post("/validate", **typed(DataBuilderReport))
async def validate(body: BuilderRecipeBody, access: Access = Depends(require_owner),
                   services: ToolTurn = Depends(get_services)):
    data, base = _recipe(services, body)
    checked = await asyncio.to_thread(wiring.check, services, access.user_id, data, base)
    return {"report": checked.to_dict(), "recipe": checked.recipe, "text": recipes.dump(data)}


@router.post("/preview", **typed(DataBuilderPreview))
async def preview(body: BuilderPreviewBody, access: Access = Depends(require_owner),
                  services: ToolTurn = Depends(get_services)):
    data, base = _recipe(services, body)
    return await jobs.preview(services, access.user_id, data, base, body.rows)


@router.post("/runs", **typed(DataBuilderRun))
async def start_run(body: BuilderRunBody, access: Access = Depends(require_owner),
                    services: ToolTurn = Depends(get_services)):
    data, base = _recipe(services, body)
    checked, summary = await asyncio.to_thread(jobs.summary, services, access.user_id, data, base)
    if not checked.ok:
        raise HTTPException(status_code=400, detail="the recipe does not validate: "
                            + "; ".join(p.message for p in checked.problems[:5]))
    if not body.confirm:
        raise HTTPException(status_code=428, detail=f"confirm first: {jobs.summary_text(summary)}")
    state = await asyncio.to_thread(jobs.create_run, services, access.user_id, checked)
    jobs.ensure_worker(services)
    return state


@router.get("/runs", **typed(DataBuilderRuns))
async def list_runs(services: ToolTurn = Depends(get_services)):
    listed = await asyncio.to_thread(jobs.runs, services.settings)
    return {"runs": listed, "active": jobs.active(services.settings), "queue_running": jobs.ensure_worker(services)}


@router.get("/runs/{run_id}", **typed(DataBuilderRun))
async def run_status(run_id: str, services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(_lookup, jobs.status, services.settings, run_id, True)


@router.post("/runs/{run_id}/stop", **typed(DataBuilderRun))
async def stop_run(run_id: str, services: SettingsView = Depends(get_services)):
    _lookup(jobs.stop, services.settings, run_id)
    return await asyncio.to_thread(_lookup, jobs.status, services.settings, run_id)


@router.post("/runs/{run_id}/resume", **typed(DataBuilderRun))
async def resume_run(run_id: str, body: BuilderConfirmBody, access: Access = Depends(require_owner),
                     services: ToolTurn = Depends(get_services)):
    if not body.confirm:
        raise HTTPException(status_code=428, detail=f"confirm first: {run_id} continues from its last row")
    return _lookup(jobs.resume, services, run_id, access.user_id)
