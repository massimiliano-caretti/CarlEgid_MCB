"""
PC-4.4: an account's own daily quota (engine/security/auth/quotas.py), for every signed-in account: its limits, what
it used today and when the quota starts again. Nothing of another account is ever read here; the owner, and everyone
while integrations.quotas.enabled is off, has no limit. The administrator's side is engine/api/routes/system/admin.py.

    GET /api/quotas/mine
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.admin import QuotaStatus
from engine.api.dependencies import current_user_id, get_services
from engine.core.service_views import ConversationStorage
from engine.security.auth import quotas

router = APIRouter(prefix="/api/quotas", tags=["admin"])


@router.get("/mine", **typed(QuotaStatus))
async def my_quota(user_id: str | None = Depends(current_user_id),
                   services: ConversationStorage = Depends(get_services)):
    """The asking account's own limits and today's use (the owner, and everyone with the switch off: no limit)."""
    return await asyncio.to_thread(quotas.status, services, user_id)
