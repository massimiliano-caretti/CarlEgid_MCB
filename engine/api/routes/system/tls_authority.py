"""
The PUBLIC certificate of CarlEgid's local certificate authority (engine/core/platform/tls.py), to install once on
each device of the home network so the browser trusts CarlEgid's HTTPS without a warning (docs/LOCAL_CERTIFICATE.md).

    GET /api/tls/authority.crt     the authority's certificate (PEM; never its key); 404 when there is none

Public: a certificate is meant to be handed out (it proves nothing by itself and opens nothing); the key stays in
data/tls/authority/.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response

from engine.api.dependencies import get_services
from engine.core.platform.tls import authority_certificate
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/tls", tags=["health"])
PATH = "/api/tls/authority.crt"


@router.get("/authority.crt", response_class=Response)
async def authority(services: SettingsView = Depends(get_services)) -> Response:
    found = authority_certificate(services.settings.paths.data_dir)
    if found is None:
        raise HTTPException(status_code=404, detail="no local certificate authority (server.tls_local_authority off)")
    return Response(found, media_type="application/x-x509-ca-cert",
                    headers={"Content-Disposition": 'attachment; filename="CarlEgid-authority.crt"',
                             "Cache-Control": "no-store"})


__all__ = ["PATH", "router"]
