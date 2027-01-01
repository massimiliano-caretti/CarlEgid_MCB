"""
Calendar and contacts routes (for the interface panel).
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends

from engine.api.contracts import typed
from engine.api.contracts.integrations import CalendarEvent, Contact
from engine.api.contracts.records import Deleted
from engine.api.dependencies import current_user_id, get_access, get_services
from engine.security.auth.access_policy import Access
from engine.core.service_views import Scheduling

router = APIRouter(prefix="/api", tags=["calendar"])


@router.get("/calendar/events", **typed(list[CalendarEvent]))
async def upcoming_events(days: int = 30, user_id: str | None = Depends(current_user_id),
                          access: Access = Depends(get_access), services: Scheduling = Depends(get_services)):
    start = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    # The CalDAV calendar is the owner's: network users only see their own local events
    events = await services.calendar.list_events_async(user_id, start, start + timedelta(days=max(1, min(days, 365))),
                                                       include_remote=access.owner)
    return sorted(events, key=lambda e: e["start_at"])


@router.delete("/calendar/events/{event_id}", **typed(Deleted))
async def delete_event(event_id: str, user_id: str | None = Depends(current_user_id), services: Scheduling = Depends(get_services)):
    return {"deleted": services.calendar.delete_event(event_id, user_id)}


@router.get("/contacts", **typed(list[Contact]))
async def contacts(q: str = "", user_id: str | None = Depends(current_user_id), services: Scheduling = Depends(get_services)):
    return services.calendar.find_contacts(user_id, q)


@router.delete("/contacts/{contact_id}", **typed(Deleted))
async def delete_contact(contact_id: str, user_id: str | None = Depends(current_user_id), services: Scheduling = Depends(get_services)):
    return {"deleted": services.calendar.delete_contact(contact_id, user_id)}
