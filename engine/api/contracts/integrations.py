"""
Response contracts of the integrations pages (engine/api/routes/integrations/): the morning briefing's cards, the
browser extension's pairing, calendar and contacts, pull request reviews, the chat's git state, MCP-W, the song
generator, the AI-generated mark, remote access, shared chats, news sources, steering and webhooks.
"""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract, Number
from engine.api.contracts.conversation_tools import ShareLink
from engine.api.contracts.conversations import Conversation
from engine.api.contracts.memory import UserAction


class PickUpCards(Contract):
    """GET /api/briefing/pick-up (engine/assistant/personal/pick_up.py): the user's cards and votes."""

    enabled: bool
    cards: list[dict[str, Any]]
    votes: dict[str, str]


class PickUpVote(Contract):
    card_id: str
    vote: str | None             # up | down | None (taken back)
    preferences: dict[str, int]  # topic -> -5..5


class BrowserPairing(Contract):
    """GET /api/integrations/browser-extension: the token's state (never the token) and the setting."""

    paired: bool
    enabled: bool


class VsCodeExtension(Contract):
    """GET / POST /api/integrations/vscode: VS Code found or not, CarlEgid's extension installed or not."""

    vscode: bool
    cli: str
    vscode_version: str
    installed: bool
    installed_version: str
    available_version: str
    extension_id: str
    install_hint: str
    download_url: str
    ports: dict[str, int]


class IssElements(Contract):
    """GET /api/earth/iss: the ISS's two-line elements for the Earth wallpaper (engine/integrations/earth_live.py)."""

    line1: str
    line2: str
    fetched_at: float
    stale: bool


class CalendarEvent(Contract):
    """A local event (calendar_events row) or, for the owner, a CalDAV one (source "caldav")."""

    id: str
    title: str
    start_at: str
    end_at: str


class Contact(Contract):
    """A contact (contacts row)."""

    id: str
    name: str


class ForgeWatch(Contract):
    """GET /api/forge-watch (engine/integrations/forge/watcher.py): the setting, repositories, queue and drafts."""

    enabled: bool
    interval_s: float
    min_severity: str
    repos: list[dict[str, Any]]
    queue: list[dict[str, Any]]
    drafts: list[dict[str, Any]]


class GitState(Contract):
    """GET /api/conversations/{id}/git: repo null when the chat's project is not a git repository."""

    repo: str | None
    settings_template: str       # the branch convention of the settings (branch, changes... only with a repo)


class McpWebSearch(Contract):
    servers: list[dict[str, Any]]   # the registry's servers, each with its install plan


class McpInstallPlan(Contract):
    """GET /api/mcp-web/plan (engine/integrations/mcp_install.py Plan): how one would be added; nothing changes."""

    server: str
    name: str
    how: str                     # remote | npm | pypi
    size_bytes: int | None       # None = unknown
    problem: str                 # why it cannot be added from here ("" = it can)
    notes: list[str]
    secrets: list[str]


class MusicModel(Contract):
    """GET / PUT /api/music-model (engine/integrations/comfyui/music_choice.py view)."""

    configured: bool
    current: str | None
    generators: list[dict[str, Any]]


class AiMark(Contract):
    """GET / PUT /api/media/ai-mark (engine/storage/ai_mark.py): media.ai_mark, the owner's own generations marked."""

    on: bool


class RemoteAccess(Contract):
    """GET /api/remote (engine/integrations/remote_access.py detect): VPN state, URLs for the phone, steps left."""

    tailscale: dict[str, Any]
    wireguard: dict[str, Any]
    lan_access: bool
    vpn_access: bool
    https: bool
    urls: list[str]
    ready: bool
    steps: list[dict[str, Any]]


class RemoteActions(Contract):
    items: list[UserAction]


class SharedConversation(Contract):
    """GET /api/shared/{token} (engine/storage/share_store.py public_view): what a visitor may see."""

    title: str
    shared_by: str
    updated_at: str
    messages: list[dict[str, Any]]


class ShareLinks(Contract):
    links: list[ShareLink]


class SharedCopy(Conversation):
    """POST /api/share-links/{token}/copy (GRK-20): the reader's own chat made from what the link shows."""

    copied: int                        # messages copied
    files_left: int                    # files of the shared chat not copied (they stay its owner's)


class NewsSource(Contract):
    """A news feed of the Society & Culture agent (engine/domains/humanities/society/sources.py Source)."""

    id: str
    name: str
    outlet: str
    url: str
    topics: list[str]
    local: bool
    enabled: bool
    note: str


class NewsSources(Contract):
    sources: list[NewsSource]


class SteeringStatus(Contract):
    """GET /api/steering (engine/llm/activation_steering/backend/): environment, models, directions, worker."""

    environment: dict[str, Any]
    models: list[dict[str, Any]]
    directions: list[dict[str, Any]]
    directions_dir: str
    worker: dict[str, Any]


class SteeredModelView(Contract):
    """PUT /api/steering/models: the saved model (engine/llm/activation_steering/backend/models.py SteeredModel), its
    live scales, its folder's facts and why it cannot load yet (error). FEAT-3: a run's adapter or model too."""

    name: str
    path: str
    direction: str
    quantization: str
    device: str
    scales: Any
    error: str | None
    folder: dict[str, Any] | None


class SteeringScale(Contract):
    """GET / POST /api/steering/scale: the live scale of a steered model and its defaults."""

    model: str
    ffn: Number
    attn: Number
    default_ffn: Number
    default_attn: Number
    steered: bool


class WebhookEndpoint(Contract):
    """A signed outbound webhook (engine/integrations/webhooks.py _record): never its secret."""

    id: str
    name: str
    url: str
    allow_lan: bool
    include_report: bool
    created_at: str


class Webhooks(Contract):
    enabled: bool
    endpoints: list[WebhookEndpoint]


class WebhookCreated(Contract):
    endpoint: WebhookEndpoint
    secret: str                  # shown only here (and after a rotation)
