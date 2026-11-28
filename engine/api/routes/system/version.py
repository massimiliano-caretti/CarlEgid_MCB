"""
CarlEgid's version (engine/core/version.py; the owner, 2026-11-06): what the interfaces compare with the version they
were built with, and what a person reads when asked which version this is.

    GET /api/version     {"version": "G:001.0001"}

Public: it names the software, nothing of anyone.
"""

from __future__ import annotations

from fastapi import APIRouter

from engine.core import version as carlegid_version

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/version")
async def version() -> dict:
    return {"version": carlegid_version.current()}


__all__ = ["router"]
