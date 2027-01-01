"""
CarlEgid's VS Code extension from the web interface (Settings > Integrations > "CarlEgid in VS Code"), owner only:

  GET  /api/integrations/vscode     VS Code found or not, the extension installed or not and its versions
  POST /api/integrations/vscode     {enabled}: true installs (or updates) it with this engine's ports, false removes it;
                                    409 while VS Code is not installed (the interface proposes installing it)

engine/integrations/vscode_extension.py does the work (VS Code's own `code` command, in a worker thread).
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from engine.api.contracts import typed
from engine.api.contracts.integrations import VsCodeExtension
from engine.api.dependencies import get_services, require_owner
from engine.core.service_views import SettingsView
from engine.integrations import vscode_extension

router = APIRouter(prefix="/api/integrations/vscode", tags=["vscode"], dependencies=[Depends(require_owner)])
_busy = asyncio.Lock()                                   # one install / removal at a time


class VsCodeSwitch(BaseModel):
    enabled: bool


@router.get("", **typed(VsCodeExtension))
async def extension_status(services: SettingsView = Depends(get_services)):
    return await asyncio.to_thread(vscode_extension.status, services.settings)


@router.post("", **typed(VsCodeExtension))
async def switch_extension(body: VsCodeSwitch, services: SettingsView = Depends(get_services)):
    async with _busy:
        if body.enabled and not vscode_extension.find_cli():
            raise HTTPException(409, "VS Code is not installed on this computer")
        action = vscode_extension.install if body.enabled else vscode_extension.uninstall
        try:
            return await asyncio.to_thread(action, services.settings)
        except vscode_extension.InstallError as error:
            raise HTTPException(502, f"VS Code refused: {error}") from error
