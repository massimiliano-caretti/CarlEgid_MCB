"""
Opening a session with Home Assistant for one tool call, with every check in front of it:

  1. configured: a URL and a token (else the owner is told where to set them);
  2. the model of the run works on this computer or the home network: home data never goes to a remote model
     (an Ollama cloud model or a model server elsewhere: engine/formats/medical_imaging/health.remote_chat_model);
  3. who asks: the owner, or a network user the owner opened the agent to (access = their areas / entities);
  4. the network use is declared (engine/domains/framework/online.py): a LOCAL server is the "homeassistant" service
     (declared, no consent: it stays on the home network); a REMOTE URL is "homeassistant_remote", used only after
     the user's OK (permanent / this chat / a time window, revocable in Settings).
The home model (areas, devices, entities, states) is read in one WebSocket session + one REST call and filtered to
what the user may reach.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from engine.domains.framework.spec import OnlineService
from engine.domains.everyday.homeassistant import config, last_read
from engine.domains.everyday.homeassistant.client import HAClient, HAError
from engine.domains.everyday.homeassistant.home import Home
from engine.core.service_views import SettingsView

LOCAL_SERVICE = OnlineService(
    "homeassistant", "Home Assistant (your server)", "states, control, history and configuration of your home",
    consent=False, note="on your home network: nothing leaves it")
REMOTE_SERVICE = OnlineService(
    "homeassistant_remote", "Home Assistant through a remote address",
    "your home's states and controls through an address outside your home network", consent=True,
    note="the address is outside your home network (e.g. Nabu Casa or a DuckDNS name): data travels over the Internet")

NOT_CONFIGURED = ("Home Assistant is not configured yet. Tell the user to open Settings > Integrations > Home "
                  "Assistant and set the server address (e.g. http://homeassistant.local:8123) and a long-lived "
                  "access token (Home Assistant > your profile > Security > Long-lived access tokens).")
OWNER_ONLY = "this Home Assistant function is reserved to the owner of this computer"


@dataclass
class Session:
    client: HAClient
    connection: config.Connection
    access: Any                  # config.UserAccess for a network user, None for the owner
    deferred: bool = False       # the call's normal permission dialog was left to the tool (PermissionPlan)


async def open_session(context: Any, purpose: str) -> tuple[Session | None, str]:
    """(session, "") or (None, the refusal text for the model). The client is not entered yet."""
    from engine.domains.framework.online import ensure_online
    from engine.formats.medical_imaging.health import remote_chat_model

    services: SettingsView = context.services
    settings = services.settings
    connection = config.load(settings)
    token = config.token_store(settings).token()
    if not connection.configured or not token:
        return None, NOT_CONFIGURED
    remote = remote_chat_model(settings, getattr(context, "model_name", ""))
    if remote:
        return None, (f"Home data stays on this computer: {remote}. Ask the user to use a local model for Home "
                      "Assistant requests.")
    access = None
    if getattr(context, "restricted", False):
        access = config.user_access(settings, getattr(context, "user_id", None))
        if access is None:
            return None, OWNER_ONLY
    refusal = await ensure_online(context, LOCAL_SERVICE if connection.local else REMOTE_SERVICE, purpose)
    if refusal:
        return None, refusal
    client = HAClient(connection.url, token, connection.verify_tls, connection.timeout_s, connection.local,
                      ca_bundle=connection.ca_bundle)
    return Session(client, connection, access), ""


async def load_home(client: HAClient, access: Any = None) -> Home:
    """The home model: registries over the WebSocket API (best effort) + the states over REST."""
    states = await client.states()
    areas = devices = registry = None
    try:
        async with client.ws() as ws:
            areas = await ws.call("config/area_registry/list")
            devices = await ws.call("config/device_registry/list")
            registry = await ws.call("config/entity_registry/list")
    except HAError:
        pass                                   # older server or no WebSocket: entities without areas still work
    home = Home.build(states, areas, devices, registry)
    if access is None:                         # the owner's read: kept in memory for the "here and now" note
        last_read.remember(home)
    return home.visible(access)
