"""
Microsoft Teams adapter of the remote channels (opt-in): CarlEgid reads ONE Teams channel or chat the owner chose.

Setup
  The owner's own app registration (Microsoft Entra admin center > App registrations): its tenant id, client id
  and a client secret; Graph application permissions to read that conversation (ChannelMessage.Read.All for a
  channel, Chat.Read.All for a chat), granted by an admin. The options name the conversation: team id + channel id,
  or a chat id. Answers are posted by Graph (replies to the thread) or, when the tenant does not allow an app to
  post, through an outgoing connector the owner configures (a Teams Workflows "post to a channel when a webhook
  request is received" URL, options.post_url): CarlEgid calls it, nothing calls CarlEgid.
  Pairing: the owner writes the one-time code in that conversation.

Network (nothing listens)
  Polling of the Graph API (integrations.teams.poll_interval_s) with an app-only token from msal (the OPTIONAL
  Microsoft Authentication Library: without it the channel is unavailable and the doctor says how to install it).

Every message of that conversation is from the owner's tenant; only allow-listed senders (the paired owner,
tasks.allowed_senders: Entra user ids) start agent tasks ("@CarlEgid <task>", or any message when tasks.dedicated
holds "*"); everybody else gets no answer.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import httpx

from engine.core.i18n import msg
from engine.integrations.channels.base import ChannelAdapter, ChannelApiError, Inbound, PeerState, SecretStore
from engine.integrations.channels.web_api import ServiceApi
from engine.core.service_views import Channels

if TYPE_CHECKING:
    from engine.agents.chat.runner import ChatRunner

logger = logging.getLogger(__name__)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
GRAPH_SCOPE = "https://graph.microsoft.com/.default"
SECRET_FILE_NAME = "teams_client_secret"
GUID = re.compile(r"^[0-9a-fA-F-]{36}$")
MESSAGE_LIMIT = 4000
PAGE_SIZE = 20
TOP_LEVEL = "post"                                 # the address of a new top-level post of the channel
SEEN_KEPT = 200

# A token provider: () -> an access token for Graph (msal by default; a test gives its own)
TokenProvider = Callable[[], Awaitable[str]]


def msal_installed() -> bool:
    try:
        import msal  # noqa: F401
    except ImportError:
        return False
    return True


def msal_token_provider(tenant: str, client_id: str, secret: str) -> TokenProvider:
    """The app-only (client credentials) token of the owner's app registration, cached by msal."""
    import msal

    app = msal.ConfidentialClientApplication(client_id, authority=f"https://login.microsoftonline.com/{tenant}",
                                             client_credential=secret)

    async def token() -> str:
        result = await asyncio.to_thread(app.acquire_token_for_client, scopes=[GRAPH_SCOPE])
        if "access_token" not in result:
            raise ChannelApiError(str(result.get("error_description") or result.get("error") or "token refused")[:300],
                                  401, fatal=True)
        return str(result["access_token"])

    return token


def plain_text(body: dict) -> str:
    """A Teams message body as text: a mention <at>NAME</at> becomes @NAME, the other tags go."""
    content = str((body or {}).get("content") or "")
    if (body or {}).get("contentType") == "html":
        content = re.sub(r"<at[^>]*>(.*?)</at>", lambda m: "@" + re.sub(r"\s+", "", m.group(1)), content, flags=re.S)
        content = re.sub(r"<br\s*/?>|</p>", "\n", content)
        content = html.unescape(re.sub(r"<[^>]+>", "", content))
    return content.strip()


class GraphApi(ServiceApi):
    def __init__(self, token: str, api_base: str = GRAPH_BASE, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(token, api_base, {"Authorization": f"Bearer {token}"}, transport)


# --------------------------------------------------------------------------- #
# The adapter
# --------------------------------------------------------------------------- #

class TeamsChannel(ChannelAdapter):
    name = "teams"
    label = "Microsoft Teams"
    message_limit = MESSAGE_LIMIT

    def __init__(self, services: Channels, runner: "ChatRunner | None" = None,
                 token_provider: TokenProvider | None = None,
                 transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        super().__init__(services, runner, clock)
        self._token_provider = token_provider
        self._transport = transport
        self._sleep = sleep
        self.secrets = SecretStore(services.settings.paths.data_dir / "secrets", SECRET_FILE_NAME,
                                   self.config.get("secret_env_var") or "CARLEGID_TEAMS_CLIENT_SECRET")
        self._api: GraphApi | None = None
        self._token = ""
        self._hook: ServiceApi | None = None
        self._seen: list[str] = []

    def availability(self) -> tuple[bool, str]:
        if self._token_provider is None and not msal_installed():
            return False, "msal_missing"
        return True, ""

    def options(self, state: PeerState | None = None) -> dict:
        return dict((state or self.load_state()).options or {})

    def configured(self) -> bool:
        options = self.options()
        return bool(self.secrets.token() and options.get("tenant_id") and options.get("client_id")
                    and (options.get("chat_id") or (options.get("team_id") and options.get("channel_id"))))

    def setup_info(self, state: PeerState) -> dict[str, Any]:
        options = self.options(state)
        return {"secret_source": self.secrets.source(), "secret_env_var": self.secrets.env_var,
                "account_name": state.account_name, "install_url": "https://pypi.org/project/msal/",
                "options": {key: options.get(key, "") for key in
                            ("tenant_id", "client_id", "team_id", "channel_id", "chat_id", "post_url")}}

    def _provider(self, state: PeerState) -> TokenProvider:
        if self._token_provider is not None:
            return self._token_provider
        options = self.options(state)
        return msal_token_provider(str(options["tenant_id"]), str(options["client_id"]), self.secrets.token())

    def _messages_path(self, options: dict) -> str:
        if options.get("chat_id"):
            return f"/chats/{options['chat_id']}/messages"
        return f"/teams/{options['team_id']}/channels/{options['channel_id']}/messages"

    async def configure(self, secret: str | None, options: dict[str, Any]) -> dict:
        state = self.load_state()
        given = {key: str(options.get(key) or "").strip() for key in
                 ("tenant_id", "client_id", "team_id", "channel_id", "chat_id", "post_url")}
        if not (GUID.match(given["tenant_id"]) and GUID.match(given["client_id"])):
            raise ValueError(msg("Write the tenant id and the client id of your app registration"))
        if not (given["chat_id"] or (given["team_id"] and given["channel_id"])):
            raise ValueError(msg("Write the team id and channel id, or the chat id, of the conversation CarlEgid reads"))
        if given["post_url"] and not given["post_url"].startswith("https://"):
            raise ValueError(msg("The post address must start with https://"))
        if secret:
            self.secrets.save(secret)
        state.options = {**(state.options or {}), **given}
        state.account_name, state.last_error = given["chat_id"] or given["channel_id"], ""
        self.save_state(state)
        return self.status()

    async def forget(self) -> None:
        await self.unpair()
        self.secrets.delete()

    # ------------------------------------------------------------------ #
    # Life cycle and receiving
    # ------------------------------------------------------------------ #

    async def _graph(self) -> GraphApi:
        """The Graph client with a valid token (msal caches it and renews it before it expires)."""
        token = await self._provider(self.load_state())()
        if self._api is None or token != self._token:
            if self._api is not None:
                await self._api.aclose()
            self._api, self._token = GraphApi(token, transport=self._transport), token
        return self._api

    async def open(self) -> None:
        state = self.load_state()
        post_url = str(self.options(state).get("post_url") or "")
        self._hook = ServiceApi("", post_url, {}, self._transport) if post_url else None
        if not state.cursor:                          # the first poll starts from now: no backlog
            state.cursor = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(self._clock()))
            self.save_state(state)

    async def close(self) -> None:
        for client in (self._api, self._hook):
            if client is not None:
                await client.aclose()
        self._api = self._hook = None

    async def fetch(self, state: PeerState) -> list:
        await self._sleep(float(self.config.get("poll_interval_s") or 15))
        options = self.options(state)
        api = await self._graph()
        body = await api.json("GET", self._messages_path(options), params={"$top": PAGE_SIZE})
        messages = [m for m in (body or {}).get("value") or [] if isinstance(m, dict)
                    and str(m.get("createdDateTime") or "") > state.cursor and m.get("messageType", "message") == "message"]
        messages.sort(key=lambda m: str(m.get("createdDateTime") or ""))
        if messages:
            state = self.load_state()
            state.cursor = str(messages[-1]["createdDateTime"])
            self.save_state(state)
        return messages

    async def process_update(self, message: dict) -> None:
        identifier = str(message.get("id") or "")
        if identifier in self._seen:
            return
        self._seen = (self._seen + [identifier])[-SEEN_KEPT:]
        sender = (message.get("from") or {}).get("user") or {}
        application = (message.get("from") or {}).get("application")
        chat = bool(self.options().get("chat_id"))
        thread = str(message.get("replyToId") or identifier)
        await self.accept(Inbound(sender_id=str(sender.get("id") or ""), address=TOP_LEVEL if chat else f"reply:{thread}",
                                  text=plain_text(message.get("body") or {}),
                                  sender_name=str(sender.get("displayName") or ""),
                                  direct=True,              # the one conversation the owner chose
                                  from_bot=application is not None, raw=message))

    # The owner: the account only (the conversation is fixed); answers to it go to a new post or the chat
    def bind_peer(self, state: PeerState, inbound: Inbound) -> None:
        state.peer_id, state.address, state.peer_name = inbound.sender_id, TOP_LEVEL, inbound.sender_name

    def is_owner(self, inbound: Inbound, state: PeerState) -> bool:
        return state.peer_id is not None and inbound.sender_id == state.peer_id

    # ------------------------------------------------------------------ #
    # Sending
    # ------------------------------------------------------------------ #

    async def send_text(self, address: Any, text: str) -> None:
        if self._hook is not None:                    # the owner's outgoing connector (Workflows webhook)
            await self._hook.request("POST", "", json={"text": text}, attempts=1)
            return
        options = self.options()
        path = self._messages_path(options)
        if str(address).startswith("reply:") and not options.get("chat_id"):
            path = f"{path}/{str(address)[len('reply:'):]}/replies"
        content = html.escape(text).replace("\n", "<br>")
        await (await self._graph()).json("POST", path, content=json.dumps({"body": {"contentType": "html", "content": content}}),
                             headers={"Content-Type": "application/json"}, attempts=1)
