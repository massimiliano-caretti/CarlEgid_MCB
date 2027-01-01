"""
Settings > Permissions: the "limited" network of the sandbox (engine/sandbox/network/settings.py, net_proxy.py). Owner only:
it decides what the code run by the agent on this computer may reach.

  GET /api/sandbox-network   mode, chosen presets, extra hosts, the presets offered, the effective allowlist and
                             whether this machine can enforce it (bubblewrap, HTTPS inspection)
  PUT /api/sandbox-network   {mode, presets, hosts}: validated (no LAN / localhost addresses, wildcards only as
                             *.domain), saved in <data_dir>/sandbox_network.json and applied at once
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from engine.api.contracts import typed
from engine.api.contracts.owner_tools import SandboxNetwork
from engine.api.dependencies import get_services, require_owner
from engine.sandbox.network import settings as net_settings
from engine.core.service_views import SettingsView

router = APIRouter(prefix="/api/sandbox-network", tags=["permissions"], dependencies=[Depends(require_owner)])


class NetworkBody(BaseModel):
    mode: str
    presets: list[str] = Field(default_factory=list)
    hosts: list[str] = Field(default_factory=list)


def _view(services: SettingsView) -> dict:
    from engine.sandbox.network.proxy import allowlist, tls_inspection_available
    from engine.sandbox.core import bwrap_works

    agent = services.settings.agent
    values = net_settings.current(agent)
    return {**values, "checked_presets": net_settings.expanded_presets(values["presets"]),
            "modes": list(net_settings.MODES), **net_settings.presets_view(),
            "allowlist": list(allowlist(values["presets"], values["hosts"])),
            "enforced": {"bubblewrap": bwrap_works(), "https": tls_inspection_available()},
            "max_hosts": net_settings.MAX_HOSTS}


@router.get("", **typed(SandboxNetwork))
async def get_network(services: SettingsView = Depends(get_services)):
    return _view(services)


@router.put("", **typed(SandboxNetwork))
async def set_network(body: NetworkBody, services: SettingsView = Depends(get_services)):
    try:
        values = net_settings.validate(body.mode, body.presets, body.hosts)
    except net_settings.NetworkSettingsError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    net_settings.save(services.settings.paths.data_dir, services.settings.agent, values)
    return _view(services)
