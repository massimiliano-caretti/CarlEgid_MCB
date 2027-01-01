"""
Narrow views of the engine services (AR-11).

EngineServices (engine/app/container.py) is the composition root: one object with every component, handed to the
tools (ToolContext.services), the agents and the routes. A function that needs two of its seventy fields should not
depend on all of them, so each group below is a typing.Protocol that EngineServices satisfies STRUCTURALLY: nothing
is wrapped, nothing changes at run time, no dependency-injection framework, no cost (the container is passed as it
is; only the annotation of the parameter is narrower). New and touched code declares the narrowest view it uses;
the code moves over one area per round (tools/framework first).

Each member is declared with EXACTLY the container's annotation (tests/unit/core/test_service_views.py checks it and
that a built container is an instance of every view). The types are imported for the type checker only, so this
package imports nothing of the engine at run time (engine.core stays at the bottom, .importlinter): groups.py holds
the groups of components, unions.py the unions of groups, turns.py the views of the turn, the chat runner, the
scheduler and the start-up, and every view is imported from here.
"""

from __future__ import annotations

from engine.core.service_views.groups import (SettingsView, ModelAccess, ConversationStorage, MemoryKnowledge,  # noqa: F401
    PermissionsSandbox, MediaBackends, ToolCatalogue, Scheduling, McpAccess, AgentCatalogue, Presence, BrowserAccess,
    EditorAccess, BackupAccess, ChatActivity, MessagingChannels, ForgeAccess)
from engine.core.service_views.unions import (ModelTools, ChatMemory, ChatModels, ChatContext, ChatAgenda,  # noqa: F401
    ToolTurn, CompatApi, CompatMedia, CompatStored, EngineReadiness, GateTurn, TurnReview, ChatWorkspace, McpTools, Channels,
    UserExtensions, PresenceMemory, ChannelChats, ChannelBridges, ModelMemory, EditorWork, BrowserChats, ChatTools,
    ChatMedia, ChatAgents, SpokenAnswer, ModelMedia, SandboxJobs, ChatProcesses, ChatRemoval, SandboxMedia,
    ChatPresence, FeedbackTurn, UnattendedRun, ProjectSetup, AccountData, AgentTools, PresenceMedia, BackgroundWork,
    AgentJobs, ChatWake, MemoryTools, BatchWork, Recordings, SideQuestion, EngineHealth, IdleComponents, IdlePresence,
    ForgeWork, ChatSettings, ModelJobs, ToolJobs, McpCall, ChatDeletion, MediaToolTurn, MediaJobs, ForgeReviews,
    TaskEngines, CommentAnswers, ChatApprovals)
from engine.core.service_views.turns import (TurnServices, ChatTurns, ScheduledWork, EngineStartup,  # noqa: F401
    ResidencyWiring, EngineShutdown)

VIEWS = (SettingsView, ModelAccess, ConversationStorage, MemoryKnowledge, PermissionsSandbox, MediaBackends,
         ToolCatalogue, Scheduling, McpAccess, AgentCatalogue, Presence, ChatMemory, ChatModels, ChatContext,
         ChatAgenda, ToolTurn, ChatWorkspace, McpTools, Channels, UserExtensions, PresenceMemory, ModelTools,
         TurnReview, GateTurn, CompatApi, EngineReadiness, BrowserAccess, EditorAccess, BackupAccess,
         ChatActivity, MessagingChannels, ChannelChats, ChannelBridges, EditorWork, BrowserChats, ChatTools, SpokenAnswer,
         ChatPresence, FeedbackTurn, UnattendedRun, AccountData, ModelMemory, ChatMedia, ChatAgents, ModelMedia,
         SandboxJobs, ChatProcesses, SandboxMedia, ProjectSetup, ForgeAccess, BackgroundWork, ChatWake, MemoryTools,
         BatchWork, Recordings, SideQuestion, EngineHealth, IdleComponents, IdlePresence, ForgeWork,
         ChatSettings, ModelJobs, CompatMedia, CompatStored, AgentTools, PresenceMedia,
         ToolJobs, McpCall, ChatDeletion, MediaToolTurn, MediaJobs, ForgeReviews, TaskEngines, CommentAnswers,
         ChatApprovals, TurnServices, ChatTurns, ScheduledWork, EngineStartup, ResidencyWiring, EngineShutdown)
