"""
Routes of the artifacts' `kernel` capability (engine/assistant/artifacts/runtime/kernel.py): a CodiCEBook runs its
Python cells on this machine. Called by the interface's bridge for a page's `carlegid.kernel`
(interface/js/components/artifact_kernel_bridge.js). Every route starts from the runtime's check (the viewer may open
the artifact, else 404); then the capability must be declared, the switch on, the artifact a notebook and the viewer
its owner (403, with the reason); running needs the owner's decision for this notebook too.

  GET    .../runtime/kernel                      may this viewer run it, why not, the kernel (state)
  PUT    .../runtime/permissions/kernel          the owner's decision for this notebook (allowed: true / false)
  POST   .../runtime/kernel/open                 the kernel, started now if none runs {code?, language}
  POST   .../runtime/kernel/exec                 one cell queued {cell_id, code, confirmed}: or the guard's question
  POST   .../runtime/kernel/interrupt            Stop: the running cell interrupted, the variables kept
  POST   .../runtime/kernel/close                Shut down (or Restart's first half) {holder?: the notebook holding
                                                 the budget, the owner's own}
  GET    .../runtime/kernel/events?after=&wait=  the events after `after`, waiting up to `wait` s (a long poll)
  POST   .../runtime/kernel/ack                  {runs}: the runs the page wrote into the notebook
  POST   .../runtime/kernel/graph                {cells: [{id, code}]}: the names each cell binds and reads
  GET    .../runtime/kernel/output?file=         the whole text of a cut output, to save
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.artifact_kernel import (KernelAcknowledged, KernelClosed, KernelEvents, KernelGraph,
                                                  KernelInfo, KernelOutputText, KernelRun, KernelState)
from engine.api.contracts.artifact_runtime import PermissionState
from engine.api.dependencies import get_services
from engine.api.routes.files.artifact_runtime import answering, runtime_artifact
from engine.assistant.artifacts.runtime import KERNEL
from engine.assistant.artifacts.runtime import kernel as kernels
from engine.assistant.artifacts.runtime.access import Opened
from engine.core.service_views import ConversationStorage

router = APIRouter(prefix="/api/artifacts/{artifact_id}/runtime", tags=["artifacts"])


class KernelPermissionBody(BaseModel):
    allowed: bool


class KernelOpenBody(BaseModel):
    code: str = ""
    language: str = "python"


class KernelExecBody(BaseModel):
    cell_id: str
    code: str
    confirmed: bool = False               # the owner confirmed the guard's question (the interface's dialog)


class KernelCloseBody(BaseModel):
    holder: str = ""


class KernelAckBody(BaseModel):
    runs: list[str]


class KernelGraphBody(BaseModel):
    cells: list[dict[str, Any]]


@router.get("/kernel", **typed(KernelState))
async def kernel_state(opened: Opened = Depends(runtime_artifact), services: ConversationStorage = Depends(get_services)):
    return kernels.state(services, opened)


@router.put("/permissions/kernel", **typed(PermissionState))
async def decide_kernel(body: KernelPermissionBody, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    with answering():
        return {"capability": KERNEL, "state": kernels.decide(services, opened, body.allowed)}


@router.post("/kernel/open", **typed(KernelInfo))
async def kernel_open(body: KernelOpenBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.open_kernel(services, opened, body.code, body.language)


@router.post("/kernel/exec", **typed(KernelRun))
async def kernel_exec(body: KernelExecBody, opened: Opened = Depends(runtime_artifact),
                      services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.execute(services, opened, body.cell_id, body.code, body.confirmed)


@router.post("/kernel/interrupt", **typed(KernelInfo))
async def kernel_interrupt(opened: Opened = Depends(runtime_artifact), services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.interrupt(services, opened)


@router.post("/kernel/close", **typed(KernelClosed))
async def kernel_close(body: KernelCloseBody, opened: Opened = Depends(runtime_artifact),
                       services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.close(services, opened, body.holder)


@router.get("/kernel/events", **typed(KernelEvents))
async def kernel_events(after: int = 0, wait: float = 0.0, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    with answering():
        return await kernels.events(services, opened, after, wait)


@router.post("/kernel/ack", **typed(KernelAcknowledged))
async def kernel_ack(body: KernelAckBody, opened: Opened = Depends(runtime_artifact),
                     services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.acknowledge(services, opened, body.runs)


@router.post("/kernel/graph", **typed(KernelGraph))
async def kernel_graph(body: KernelGraphBody, opened: Opened = Depends(runtime_artifact),
                       services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.graph(services, opened, body.cells)


@router.get("/kernel/output", **typed(KernelOutputText))
async def kernel_output(file: str, opened: Opened = Depends(runtime_artifact),
                        services: ConversationStorage = Depends(get_services)):
    with answering():
        return kernels.output_text(services, opened, file)
