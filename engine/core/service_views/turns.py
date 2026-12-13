"""
The views of the engine's long-lived holders of the services (AR-11, engine/core/service_views): a chat turn (its
ToolContext, its agent loop and the proxies an attempt or a container task gives it), the chat runner, the scheduler,
the start-up and the shutdown. Each one names the groups (groups.py) its holder reads or hands on, so what a turn can
reach is written down; a member no group holds is declared here with the container's annotation, as unions.py does.

What a turn does NOT reach is what the composition root keeps for itself: the backups, the forges' watcher, bot and
watched repositories, /api/ready's readiness, the engine selector, the Hugging Face and MLX model folders and the
title generator (the chat runner's, after the turn). The composition root's job table (engine/app/main.py
register_system_jobs) still takes the whole container: it hands it to every job's owner (forges, batch jobs, presence,
feedback learning, backups, Garmin...), so its view would list every group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

from engine.core.service_views.groups import (ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox,
    MediaBackends, ToolCatalogue, McpAccess, AgentCatalogue, Presence, BrowserAccess, EditorAccess, ChatActivity,
    MessagingChannels)
from engine.core.service_views.unions import ChannelChats, ChatContext, ChatPresence, EngineReadiness, ModelTools, \
    ToolTurn

if TYPE_CHECKING:
    from engine.agents.chat.title_generator import TitleGenerator
    from engine.llm.engines.registry import EngineSelector


@runtime_checkable
class TurnServices(ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox, MediaBackends, ToolCatalogue,
                   Presence, McpAccess, AgentCatalogue, BrowserAccess, EditorAccess, ChatActivity, MessagingChannels,
                   Protocol):
    """What one turn reaches: ToolContext.services (every tool), the AgentLoop that runs it, a sub-agent's or a
    fork's own loop, the IsolatedServices of an Arena attempt and the EnvironmentServices of a container task (the
    same object to them). Its tools reach the chat, the models, the memories, the sandbox, the media backends, the
    toolbox, the user's day and the scheduler, MCP, the agents, the browsers, the editor, the other open chats and the
    messaging channels (a message sent from a tool)."""


@runtime_checkable
class ChatTurns(TurnServices, Protocol):
    """The ChatRunner: every turn's services, the title of a new chat written after its first answer, and the engine
    selector a turn's model is served by."""
    title_generator: TitleGenerator
    engines: EngineSelector | None


@runtime_checkable
class ScheduledWork(ChatPresence, ChannelChats, ToolTurn, ChatActivity, Protocol):
    """The SchedulerService: the user's tasks with their chats and the person's day (the briefing), the event
    triggers watched through the channels, a scheduled recipe's tool turns, a callback waking its chat."""


@runtime_checkable
class EngineStartup(EngineReadiness, ModelTools, PermissionsSandbox, Presence, ConversationStorage, Protocol):
    """The background start-up (engine/app/warm_up.background_startup): the readiness of its steps, the models and
    their warm-up, the toolbox, MCP connectors with their permissions, the sandbox probes, the location and the copy
    of the old canvas documents into artifacts."""


@runtime_checkable
class ResidencyWiring(ChatContext, Protocol):
    """The one residency policy wired into every component that runs an auxiliary model (container.py
    _attach_residency): the models, the memories and the knowledge index that use one (with the accounts its
    collection gate reads) and the title generator."""
    title_generator: TitleGenerator


@runtime_checkable
class EngineShutdown(Presence, MessagingChannels, PermissionsSandbox, BrowserAccess, McpAccess, MediaBackends,
                     ModelAccess, MemoryKnowledge, ConversationStorage, Protocol):
    """What the engine's shutdown stops, in its order (engine/app/main.shutdown_services): the scheduler and the
    channels, the live workout session, the code sessions and terminals, the browsers, MCP, ComfyUI and the speech
    helpers, the model servers (llama.cpp, steering, the engine selector's), the memory files and the database."""
    engines: EngineSelector | None
