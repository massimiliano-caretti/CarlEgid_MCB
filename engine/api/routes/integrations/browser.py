"""
Routes of the browser extension "Explain with CarlEgid" (integrations/browser-carlegid).

  /api/browser/...                       used by the extension; authenticated by the pairing token
                                         ("Authorization: Bearer gbx_..."), CORS allowed for the
                                         extension origins only (see BrowserExtensionCorsMiddleware)
  /api/integrations/browser-extension    used by the CarlEgid interface (Settings > Integrations):
                                         generate, revoke the token, sync the answer language

The network gate still applies: nothing from the Internet; from the local network the token
must belong to a signed-in account (the guest token works only on this computer), and network
users keep their restrictions (no computer access).
The content sent by the extension is external, untrusted content: it goes through the
injection guard exactly like a web page, so the sensitive actions of the chat ask for confirmation.
The text of the page in the tab (page_text, read by the extension on the user's click only) is
fenced the same way; a page too long to go inline is saved as a file of the chat for the
long-document reader. When the owner offers it and the user turned it on, a page sent with its
text is also kept in the user's "Browsing" document collection (engine/integrations/browsing_memory.py).

The user's own browser (the browser tool, target user_browser; engine/integrations/browser/user_channel.py): while the
user switched "Let CarlEgid use this browser" on in the extension, it long-polls /api/browser/agent/poll for commands
and posts their results to /api/browser/agent/result. Only the owner's pairing; nothing is sent to a browser that did
not ask, and the engine never connects to it.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from engine.agents.chat.runner import ChatAccessError, ChatRunner, ChatTurnRequest
from engine.agents.prompts.prompts import FRAMEWORK_NAME
from engine.api.dependencies import get_access, get_chat_runner, get_services, owned_conversation
from engine.security.auth.access_policy import Access, is_local_request, peer_on_this_computer
from engine.core.i18n import msg
from engine.integrations.browser_extension import (
    TOKEN_PREFIX, BrowserRequest, build_browser_message, decode_image, normalize_language, page_file_content,
)
from engine.integrations.browsing_memory import BrowsingMemory, offered
from engine.security.permissions.permission_manager import ALLOW_ONCE, DENY
from engine.api.contracts.system import BrowserAgentPoll, BrowserPing
from engine.api.contracts.chat import Ok, Stopped
from engine.api.contracts import typed
from engine.api.contracts.integrations import BrowserPairing
from engine.core.service_views import BrowserAccess, BrowserChats, ChatAgenda, ChatMemory, ChatWorkspace, \
    ConversationStorage, SettingsView, UnattendedRun

router = APIRouter(tags=["browser extension"])
logger = logging.getLogger(__name__)

EXTENSION_DECISIONS = {ALLOW_ONCE, DENY}


def extension_settings(services: SettingsView) -> dict:
    return services.settings.integrations.get("browser_extension", {}) or {}


@dataclass(frozen=True)
class ExtensionAccess:
    """Who the paired extension acts for."""
    user: dict | None
    local: bool
    language: str | None

    @property
    def access(self) -> Access:
        return Access(user=self.user, local=self.local)


def extension_access(request: Request, services: BrowserChats = Depends(get_services)) -> ExtensionAccess:
    """Checks the pairing token of the extension (never a session token, never in the address)."""
    if not extension_settings(services).get("enabled", True):
        raise HTTPException(status_code=403, detail=msg("The browser extension is turned off in the CarlEgid settings"))
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    pairing = services.browser_tokens.lookup(token) if token.startswith(TOKEN_PREFIX) else None
    if pairing is None:
        raise HTTPException(status_code=401, detail=msg("Invalid extension token: generate one in CarlEgid Settings > Integrations"))
    # SEC-16b: a pairing made with nobody signed in is a secret only the owner's browser holds, so it is this computer's
    # proof too (the extension cannot read the local owner key); the address must still be this computer's
    local = is_local_request(request) or (not pairing["user_id"] and peer_on_this_computer(request))
    user = services.users.get(pairing["user_id"]) if pairing["user_id"] else None
    if pairing["user_id"] and user is None:
        raise HTTPException(status_code=401, detail=msg("Invalid extension token: generate one in CarlEgid Settings > Integrations"))
    if user is None and not local:
        # Like the rest of CarlEgid: nobody uses it from the network as a guest
        raise HTTPException(status_code=401, detail=msg("To use the extension from another device, pair it from a signed-in account"))
    return ExtensionAccess(user=user, local=local, language=pairing.get("language"))


# ---------------------------------------------------------------------------
# Routes used by the extension
# ---------------------------------------------------------------------------

class AskBody(BaseModel):
    action: str
    text: str = ""
    question: str = ""
    page_title: str = ""
    page_url: str = ""
    link_url: str = ""
    image_url: str = ""
    image_data: str | None = None          # base64 or data: URL of the image (when the extension could read it)
    language: str | None = None            # answer language (empty = the CarlEgid interface language)
    fallback_language: str | None = None   # browser language: used when CarlEgid does not know the interface language
    conversation_id: str | None = None     # follow-up question in the same chat
    page_text: str = ""                    # readable text (or selection) of the page in the tab, read on the user's click
    page_text_kind: str = "page"           # "page" or "selection"
    page_image_data: str | None = None     # capture of the visible part of the tab (with page_text only)
    element: dict | None = None            # "annotate": the element the user picked (annotate_page.js), bounded here


@router.get("/api/browser/ping", **typed(BrowserPing))
async def ping(paired: ExtensionAccess = Depends(extension_access), services: SettingsView = Depends(get_services)):
    """Connection test of the options page; also tells where the interface is (for "Continue in CarlEgid")."""
    server = services.settings.server
    return {
        "ok": True, "name": FRAMEWORK_NAME, "language": paired.language,
        "user": paired.user["display_name"] if paired.user else None,
        "interface_port": server.interface_port, "interface_https": server.tls_enabled,
        "computer_access": bool(extension_settings(services).get("computer_access", False)) and paired.access.owner,
    }


@router.post("/api/browser/ask")
async def ask(body: AskBody, paired: ExtensionAccess = Depends(extension_access),
              services: UnattendedRun = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    """Runs a CarlEgid turn on what the user chose in the browser; the answer is streamed (SSE, as /api/chat)."""
    access = paired.access
    language = normalize_language(body.language) or paired.language or normalize_language(body.fallback_language)
    request = BrowserRequest(action=body.action, text=body.text, question=body.question, page_title=body.page_title,
                             page_url=body.page_url, link_url=body.link_url, image_url=body.image_url, language=language,
                             page_text=body.page_text, page_text_kind=body.page_text_kind, element=body.element)
    if request.action == "annotate" and not extension_settings(services).get("annotations", False):
        raise HTTPException(status_code=403, detail=msg("Element annotations are turned off in CarlEgid"))
    problem = request.problem()
    if problem:
        raise HTTPException(status_code=400, detail=msg(problem))
    image = decode_image(body.image_data) if request.action == "describe_image" else None
    if request.page_text and body.page_image_data:
        image = decode_image(body.page_image_data)     # the capture of the tab goes with the page text only
    if request.action == "describe_image" and not image and not request.image_url:
        raise HTTPException(status_code=400, detail=msg("No image received"))

    settings = extension_settings(services)
    model = settings.get("model") or "auto"
    turn = ChatTurnRequest(
        conversation_id=None, model=model, effort=settings.get("effort") or "normal", language=language,
        computer_access=bool(settings.get("computer_access", False)) and access.owner, full_access=False,
        user_id=access.user_id, user_display_name=access.user["display_name"] if access.user else None,
        restricted=access.restricted, remote=not access.local,
    )
    if request.action == "followup":
        if not body.conversation_id:
            raise HTTPException(status_code=400, detail=msg("Conversation not found"))
        conversation = owned_conversation(services, body.conversation_id, access.user_id)
    else:
        try:
            runner.validate(turn)                     # limits of the network users, before creating the chat
        except ChatAccessError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc
        conversation = services.conversations.create_conversation(model=model, user_id=access.user_id)
    turn.conversation_id = conversation["id"]

    attachment_ids = []
    if image:
        data, extension = image
        name = "browser-screenshot" if request.page_text else "browser-image"
        attachment_ids.append(services.files.save_bytes(conversation["id"], f"{name}.{extension}", data)["id"])
    has_image = bool(attachment_ids)
    page_file = None
    if request.page_text_is_long:
        # The whole page for the long-document reader; only its beginning goes inline
        saved = services.files.save_bytes(conversation["id"], "browser-page.md", page_file_content(request).encode("utf-8"))
        attachment_ids.append(saved["id"])
        page_file = saved["path"]
    guard = services.guard.for_conversation(conversation["id"])
    turn.message = build_browser_message(request, guard, has_image=has_image, page_file=page_file)
    turn.attachment_ids = attachment_ids
    try:
        runner.validate(turn)
    except ChatAccessError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message, headers=exc.headers) from exc
    if request.page_text:
        remember_page(services, access.user_id, request)
    return StreamingResponse(runner.stream_turn(turn), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def browsing_memory(services: ChatMemory) -> BrowsingMemory | None:
    if services.knowledge is None:
        return None
    return BrowsingMemory(services.database, services.knowledge, services.settings.paths.data_dir / "knowledge_browsing")


def _index_browsing(services: ChatAgenda, source: dict, user_id: str | None) -> None:
    """Embeds the new or removed pages (incremental: only the changed file is processed)."""
    services.scheduler.start_background_job(
        "Indexing the Browsing pages", "documents", user_id,
        lambda progress: services.knowledge.index_source(source["id"], progress),
    )


def remember_page(services: ChatAgenda, user_id: str | None, request: BrowserRequest) -> None:
    """Keeps the page in the user's Browsing collection when the owner offers it and the user turned it on."""
    memory = browsing_memory(services) if offered(services.settings) else None
    if memory is None:
        return
    try:
        source = memory.remember(user_id, request.page_title, request.page_url, request.page_text)
    except OSError as exc:                            # the answer goes on: the page is only not kept
        logger.warning("Browsing page not kept: %s", exc)
        return
    if source:
        _index_browsing(services, source, user_id)


class DecisionBody(BaseModel):
    decision: str


@router.post("/api/browser/permissions/{request_id}", **typed(Ok))
async def decide_permission(request_id: str, body: DecisionBody, paired: ExtensionAccess = Depends(extension_access),
                            services: ChatWorkspace = Depends(get_services)):
    """Allow once / deny from the extension panel (the permanent choices stay in the CarlEgid interface)."""
    if body.decision not in EXTENSION_DECISIONS:
        raise HTTPException(status_code=400, detail=msg("Invalid decision: {decision}", decision=body.decision))
    conversation_id = services.permissions.conversation_of(request_id)
    if conversation_id is None:
        raise HTTPException(status_code=404, detail=msg("Permission request not found or already decided"))
    owned_conversation(services, conversation_id, paired.access.user_id)
    if not services.permissions.resolve(request_id, body.decision):
        raise HTTPException(status_code=404, detail=msg("Permission request not found or already decided"))
    return {"ok": True}


@router.post("/api/browser/stop/{conversation_id}", **typed(Stopped))
async def stop(conversation_id: str, paired: ExtensionAccess = Depends(extension_access),
               services: ConversationStorage = Depends(get_services), runner: ChatRunner = Depends(get_chat_runner)):
    owned_conversation(services, conversation_id, paired.access.user_id)
    return {"stopped": runner.stop(conversation_id)}


# ---------------------------------------------------------------------------
# The user's own browser: commands for the extension (opt-in, owner only)
# ---------------------------------------------------------------------------

class AgentPollBody(BaseModel):
    enabled: bool = False                  # the user's switch "Let CarlEgid use this browser"
    tabs: list[dict] = []                  # the tabs CarlEgid may use: the ones it opened and the ones the user shared
    wait: bool = True                      # false = answer at once (the extension reports a change, e.g. switched off)


class AgentResultBody(BaseModel):
    id: str
    result: dict = {}


def user_browser_offered(paired: ExtensionAccess, services: SettingsView) -> bool:
    """The owner's pairing only, and not turned off in the settings (browser_agent.user_browser)."""
    setting = str(getattr(services.settings.browser_agent, "user_browser", "auto")).lower()
    return paired.access.owner and setting not in ("off", "false", "no")


@router.post("/api/browser/agent/poll", **typed(BrowserAgentPoll))
async def agent_poll(body: AgentPollBody, paired: ExtensionAccess = Depends(extension_access),
                     services: BrowserAccess = Depends(get_services)):
    """The extension asks for work (long poll); it reports its switch and the tabs CarlEgid may use."""
    if not user_browser_offered(paired, services):
        return {"commands": [], "available": False}
    commands = await services.user_browser.poll(body.enabled, body.tabs, wait_s=None if body.wait else 0)
    return {"commands": commands, "available": True}


@router.post("/api/browser/agent/result", **typed(Ok))
async def agent_result(body: AgentResultBody, paired: ExtensionAccess = Depends(extension_access),
                       services: BrowserAccess = Depends(get_services)):
    if not user_browser_offered(paired, services):
        raise HTTPException(status_code=403, detail=msg("CarlEgid may not use this browser"))
    if not services.user_browser.resolve(body.id, body.result):
        raise HTTPException(status_code=404, detail=msg("Browser command not found or already ended"))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Pairing, from the CarlEgid interface (Settings > Integrations)
# ---------------------------------------------------------------------------

class PairingBody(BaseModel):
    language: str | None = None            # current interface language (default answer language)


def pairing_owner(access: Access) -> str | None:
    if access.user is None and not access.local:
        raise HTTPException(status_code=401, detail=msg("Sign-in required"))
    return access.user_id


@router.get("/api/integrations/browser-extension", **typed(BrowserPairing))
async def pairing_status(access: Access = Depends(get_access), services: BrowserAccess = Depends(get_services)):
    status = services.browser_tokens.status(pairing_owner(access))
    return {"paired": status is not None, **(status or {}),
            "enabled": bool(extension_settings(services).get("enabled", True))}


@router.post("/api/integrations/browser-extension/token")
async def create_token(body: PairingBody, access: Access = Depends(get_access), services: BrowserAccess = Depends(get_services)):
    """New token (the previous one stops working). Shown once: the interface tells the user to paste it in the extension."""
    token = services.browser_tokens.create(pairing_owner(access), body.language)
    return {"token": token}


@router.delete("/api/integrations/browser-extension/token")
async def revoke_token(access: Access = Depends(get_access), services: BrowserAccess = Depends(get_services)):
    return {"revoked": services.browser_tokens.revoke(pairing_owner(access))}


@router.put("/api/integrations/browser-extension/language")
async def sync_language(body: PairingBody, access: Access = Depends(get_access), services: BrowserAccess = Depends(get_services)):
    """The interface reports its language: the extension answers in it unless its options choose another."""
    services.browser_tokens.set_language(pairing_owner(access), body.language)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Browsing memory (Settings > Integrations): per user, opt-in
# ---------------------------------------------------------------------------

class BrowsingSwitchBody(BaseModel):
    enabled: bool


@router.get("/api/integrations/browser-extension/browsing")
async def browsing_status(access: Access = Depends(get_access), services: ChatMemory = Depends(get_services)):
    """The user's switch and kept pages (listed even when the owner stopped offering it: they can still remove them)."""
    user_id = pairing_owner(access)
    memory = browsing_memory(services)
    available = offered(services.settings)
    return {"offered": available, "enabled": bool(memory and available and memory.enabled(user_id)),
            "entries": memory.entries(user_id) if memory else []}


@router.put("/api/integrations/browser-extension/browsing")
async def set_browsing(body: BrowsingSwitchBody, access: Access = Depends(get_access),
                       services: ChatMemory = Depends(get_services)):
    user_id = pairing_owner(access)
    memory = browsing_memory(services)
    if body.enabled and (memory is None or not offered(services.settings)):
        raise HTTPException(status_code=403, detail=msg("The Browsing memory is turned off in the CarlEgid settings"))
    if memory is not None:
        memory.set_enabled(user_id, body.enabled)
    return {"enabled": bool(body.enabled)}


@router.delete("/api/integrations/browser-extension/browsing/{entry_id}")
async def remove_browsing_entry(entry_id: str, access: Access = Depends(get_access),
                                services: ChatAgenda = Depends(get_services)):
    """Removes one kept page of the user, on their request (its chunks leave the document index at the re-index)."""
    user_id = pairing_owner(access)
    memory = browsing_memory(services)
    source = memory.remove(user_id, entry_id) if memory else None
    if source is None:
        raise HTTPException(status_code=404, detail=msg("Page not found"))
    _index_browsing(services, source, user_id)
    return {"removed": True}
