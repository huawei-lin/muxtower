"""The security history: this daemon's incidents and the security slice of its audit log. A device's token only:
the muxtower command's (which agents can read) gets 409."""

import asyncio
from typing import Annotated

from fastapi import APIRouter, Query, Request

from muxtower.auth.deps import OwnerDevice
from muxtower.errors import NotFound
from muxtower.security.events import SecurityEventLog
from muxtower.security.models import SecurityEvents, SecurityIncident, SecurityIncidents
from muxtower.security.service import IncidentService

router = APIRouter(prefix="/v1/security", tags=["security"])


def _incidents(request: Request) -> IncidentService:
    service: IncidentService = request.app.state.incidents
    return service


@router.get("/incidents")
async def list_incidents(
    request: Request, _: OwnerDevice,
    before: Annotated[int | None, Query(ge=1, description="ids below this one (the `next_before` of a page)")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SecurityIncidents:  # fmt: skip
    """This daemon's incidents, newest first; the open one as counted now."""
    found, next_before = await asyncio.to_thread(_incidents(request).page, before, limit)
    return SecurityIncidents(incidents=found, next_before=next_before)


@router.get("/incidents/{incident_id}")
async def get_incident(incident_id: int, request: Request, _: OwnerDevice) -> SecurityIncident:
    found = await asyncio.to_thread(_incidents(request).get, incident_id)
    if found is None:
        raise NotFound(f"no security incident {incident_id}")
    return found


@router.get("/events")
async def list_events(
    request: Request, _: OwnerDevice,
    before: Annotated[int | None, Query(ge=1, description="audit ids below this one (a page's `next_before`)")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SecurityEvents:  # fmt: skip
    """Security events from this daemon's audit log (incidents, pairing, devices revoked, hub and nodes joined or
    left, the command's requests a device allowed or denied), newest first."""
    log: SecurityEventLog = request.app.state.security_events
    found, next_before = await asyncio.to_thread(log.page, before, limit)
    return SecurityEvents(events=found, next_before=next_before)
