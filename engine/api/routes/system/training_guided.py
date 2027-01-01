"""
PC-5.4, the Data step of the Training page's guided path ("from my data to a model",
interface/js/components/training_guided*.js), owner only. The other four steps (plan, run, gate, export) call the
Training page's own routes (training.py, training_gate.py) unchanged: only the data needed what they do not give.
Nothing here trains or touches the GPU; the module (training/guided_data.py) loads at the first call.

  GET  /api/training/guided/dataset?path=           ready (train.jsonl), rows, manifest, the sample and its reading
  POST /api/training/guided/dataset/check {path, tokenizer}
                                                    the dataset importer's dry run: nothing written; the problems in
                                                    codes with their numbers (the page words them, with the fix)
  POST /api/training/guided/dataset/prepare {source, name, tokenizer}
                                                    the importer into a NEW folder of <training_root>/datasets
                                                    (never into an existing one; an identical earlier import is
                                                    returned as it is, "cached")
  POST /api/training/guided/dataset/upload  multipart file + name
                                                    a dropped file, imported the same way (at most MAX_UPLOAD_MB; its
                                                    staging copy is removed after the import)
  POST /api/training/guided/dataset/sample-read {path}
                                                    "I read these examples": sample_read.json (train_lora.py
                                                    --sample-read), which a run needs before it trains
"""

from __future__ import annotations

import asyncio
import importlib

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.training import (TrainingGuidedCheck, TrainingGuidedDataset, TrainingGuidedPrepared,
                                           TrainingGuidedSampleRead)
from engine.api.dependencies import get_services, read_upload, require_owner
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/training/guided", tags=["training"], dependencies=[Depends(require_owner)])
MAX_UPLOAD_MB = 256


class GuidedPathBody(BaseModel):
    path: str
    tokenizer: str = ""                          # a local base model folder: tokens measured with its tokenizer


class GuidedPrepareBody(BaseModel):
    source: str
    name: str = ""
    tokenizer: str = ""


def _data():
    return importlib.import_module("engine.domains.science.mlresearch.training.guided_data")


async def _checked(function, *args):
    """A guided_data call in a thread; a refusal (ValueError, the importer's errors are ValueErrors) is a 400."""
    try:
        return await asyncio.to_thread(function, *args)
    except FileExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@router.get("/dataset", **typed(TrainingGuidedDataset))
async def dataset(path: str = ""):
    return await _checked(_data().facts, path)


@router.post("/dataset/check", **typed(TrainingGuidedCheck))
async def check_dataset(body: GuidedPathBody):
    return await _checked(_data().check, body.path, body.tokenizer)


@router.post("/dataset/prepare", **typed(TrainingGuidedPrepared))
async def prepare_dataset(body: GuidedPrepareBody, services: SettingsView = Depends(get_services)):
    return await _checked(_data().prepare, services.settings, body.source, body.name, body.tokenizer)


@router.post("/dataset/upload", **typed(TrainingGuidedPrepared))
async def upload_dataset(file: UploadFile = File(...), name: str = Form(""),
                         services: SettingsView = Depends(get_services)):
    data = await read_upload(file, MAX_UPLOAD_MB * 1024 * 1024)
    return await _checked(_data().prepare_upload, services.settings, file.filename or "", data, name)


@router.post("/dataset/sample-read", **typed(TrainingGuidedSampleRead))
async def sample_read(body: GuidedPathBody):
    return await _checked(_data().confirm_sample, body.path)
