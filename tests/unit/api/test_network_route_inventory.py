"""
Network-user isolation, route by route (engine/api/routes_*.py, engine/api/dependencies.py require_owner):

  - every route module is mounted by create_app (otherwise this inventory would miss its routes);
  - the routes WITHOUT the require_owner dependency are exactly the reviewed set below: a new route reachable by a
    user connected from the network fails here until someone decides it is per-user (and adds it) or owner-only
    (and gives it Depends(require_owner)). Routes of the set check ownership in their body (owned_conversation,
    per-user stores, access.restricted) and are covered by their own tests;
  - every route WITH require_owner answers 403 to a signed-in network user, before reading any parameter or body.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient

from engine.api.dependencies import require_owner

API_DIR = Path(__file__).resolve().parents[3] / "engine" / "api"
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)

# Reviewed: reachable by a signed-in network user (each checks ownership or is per-user / public by design)
NETWORK_REACHABLE = {
    # the PUBLIC certificate of the local authority: every device of the home network downloads it to trust HTTPS
    # (engine/core/platform/tls.py); never the key
    "routes.system.tls_authority": {"GET /api/tls/authority.crt"},
    # the WEB and Agenti buttons: every user blocks the Internet / the sub-agents for his own CarlEgid only (net_block,
    # agents_block, keyed by his id)
    "routes.system.network_block": {"GET /api/system/network-block", "PUT /api/system/network-block",
                                    "GET /api/system/agents-block", "PUT /api/system/agents-block"},
    # CarlEgid's version: names the software, nothing of anyone (every client compares it with its own)
    "routes.system.version": {"GET /api/version"},
    # the engine selector: each user reads and sets HIS OWN engine per model (engine_preferences.json keyed by his
    # id); a network user gets colibrì / vLLM as unavailable and can never choose them (routes/system/engines.py)
    "routes.system.engines": {"GET /api/models/{model:path}/engine", "PUT /api/models/{model:path}/engine"},
    # the "Earth from orbit" wallpaper of every user (engine/integrations/earth_live.py): public data only (the ISS's
    # elements, today's NASA cloud map), nothing about any user; off with interface.earth_live
    "routes.system.earth": {"GET /api/earth/iss", "GET /api/earth/clouds"},
    "routes.integrations.agents": {
        "GET /api/agents",
        "GET /api/agents/{name}/export",
        "GET /api/skill-folders",
        "GET /api/prompts",
        "GET /api/prompts/{prompt_id}",
        "POST /api/prompts",
        "PUT /api/prompts/{prompt_id}",
        "POST /api/prompts/{prompt_id}/restore",
        "POST /api/prompts/{prompt_id}/render",
        "DELETE /api/prompts/{prompt_id}",
        "POST /api/recipes/validate",
        "POST /api/recipes/run",
        "POST /api/recipes/start",
    },
    "compat.anthropic": {
        "POST /v1/messages",
        "POST /v1/messages/count_tokens",
    },
    "routes.system.api_keys": {
        "GET /api/api-keys",
        "GET /api/api-keys/targets",
        "POST /api/api-keys",
        "DELETE /api/api-keys/{key_id}",
    },
    "routes.chat.arena": {
        "GET /api/arena/{arena_id}",
        "POST /api/arena/{arena_id}/discard",
        "POST /api/arena/{arena_id}/apply",
    },
    "routes.chat.team_channels": {
        "GET /api/team-channels",                         # FEAT-18: the channels this account is a member of
        "GET /api/team-channels/{channel_id}/messages",   # a member's (403 otherwise)
        "POST /api/team-channels/{channel_id}/messages",  # a member's; @CarlEgid answers with the account's model
        "POST /api/team-channels/{channel_id}/messages/files",   # a member's, checked before the files are read
        "GET /api/team-channels/{channel_id}/files/{file_id}",   # a member's (403 otherwise)
    },
    "routes.system.scim": {                  # FEAT-20: the identity provider, with its own bearer token (401 without)
        "GET /scim/v2/ServiceProviderConfig", "GET /scim/v2/ResourceTypes",
        "GET /scim/v2/Users", "POST /scim/v2/Users", "GET /scim/v2/Users/{user_id}", "PUT /scim/v2/Users/{user_id}",
        "PATCH /scim/v2/Users/{user_id}", "DELETE /scim/v2/Users/{user_id}",
        "GET /scim/v2/Groups", "POST /scim/v2/Groups", "GET /scim/v2/Groups/{group_id}",
        "PUT /scim/v2/Groups/{group_id}", "PATCH /scim/v2/Groups/{group_id}", "DELETE /scim/v2/Groups/{group_id}",
    },
    "routes.system.oidc_auth": {
        "POST /api/auth/oidc/start",         # FEAT-20: sign-in with the identity provider (off by default: 409)
        "POST /api/auth/oidc/complete",      # verified ID token, single-use state; failures count toward the limit
    },
    "routes.system.auth": {
        "POST /api/auth/register",           # UNS-22: also redeems an invite code (always an ordinary user account)
        "POST /api/auth/login",
        "POST /api/auth/logout",
        "GET /api/auth/me",
        "PATCH /api/auth/me",
        "POST /api/auth/totp/setup",
        "POST /api/auth/totp/enable",
        "POST /api/auth/totp/disable",
        "GET /api/auth/sessions",
        "DELETE /api/auth/sessions/{session_id}",
        "POST /api/auth/sessions/revoke-others",
    },
    "routes.integrations.automations": {
        "POST /api/conversations/{conversation_id}/automation-proposal",
        "POST /api/automations",
        "POST /api/automations/test",
        "GET /api/automations/{task_id}",
        "PUT /api/automations/{task_id}",
        "POST /api/automations/{task_id}/run",
        "DELETE /api/automations/{task_id}",
        "GET /api/automations/{task_id}/history",           # FEAT-7: the caller's own automation only
        "POST /api/automations/{task_id}/restore",
    },
    "routes.integrations.briefing": {
        "GET /api/briefing/pick-up",
        "POST /api/briefing/pick-up/{card_id}/feedback",
    },
    "routes.integrations.browser": {
        "GET /api/browser/ping",
        "POST /api/browser/ask",
        "POST /api/browser/permissions/{request_id}",
        "POST /api/browser/stop/{conversation_id}",
        # the user's own browser: the owner's pairing only (user_browser_offered), a network user gets nothing
        "POST /api/browser/agent/poll",
        "POST /api/browser/agent/result",
        "GET /api/integrations/browser-extension",
        "POST /api/integrations/browser-extension/token",
        "DELETE /api/integrations/browser-extension/token",
        "PUT /api/integrations/browser-extension/language",
        "GET /api/integrations/browser-extension/browsing",
        "PUT /api/integrations/browser-extension/browsing",
        "DELETE /api/integrations/browser-extension/browsing/{entry_id}",
    },
    "routes.integrations.calendar": {
        "GET /api/calendar/events",
        "DELETE /api/calendar/events/{event_id}",
        "GET /api/contacts",
        "DELETE /api/contacts/{contact_id}",
    },
    "routes.devices.camera_mode": {
        "GET /api/camera/settings",
        "POST /api/camera/frame",
        "POST /api/camera/boxes",
    },
    # the caller's OWN artifacts only (another user's answers 404); the pages open for the owner or with the key in
    # their address (tests/unit/api/test_artifact_routes.py)
    "routes.files.artifacts": {
        "GET /api/artifacts",
        "GET /api/artifacts/examples",          # the shipped examples: the same read-only data for everybody
        "GET /api/artifacts/kinds",             # the kinds the engine stores: the same for everybody
        "POST /api/artifacts/shared",           # another account's shared artifact by its link: token checked, the
        "DELETE /api/artifacts/shared/{artifact_id}",   # caller's own "Shared with you" row only (seen.py)
        "POST /api/artifacts",
        "POST /api/artifacts/import",           # an office file made into the caller's OWN new artifact
        "GET /api/artifacts/canvas/{document_id}",   # an old canvas document's artifact: only one the caller may open
        "GET /api/artifacts/{artifact_id}",
        "PUT /api/artifacts/{artifact_id}",
        "DELETE /api/artifacts/{artifact_id}",
        "POST /api/artifacts/{artifact_id}/restore",
        "POST /api/artifacts/{artifact_id}/fix",                               # editors only (get_as EDITOR), rate-limited per user
        "GET /api/artifacts/{artifact_id}/versions/{number}/diff",
        "POST /api/artifacts/{artifact_id}/pin",
        "POST /api/artifacts/{artifact_id}/unpin",
        "POST /api/artifacts/{artifact_id}/share",
        "GET /api/artifacts/{artifact_id}/app",              # "Install as an app": the owner or a member (get_as)
        "GET /api/artifacts/{artifact_id}/files",
        "GET /api/artifacts/{artifact_id}/source",
        "GET /api/artifacts/{artifact_id}/export",
        "POST /api/artifacts/{artifact_id}/assets",
        "GET /a/{artifact_id}",
        "GET /a/{artifact_id}/{rest:path}",
    },
    # sharing and collaboration: the owner shares with accounts and sets the link / embedding / folder; a member acts
    # within his role (viewer / commenter / editor); a copy needs an artifact the caller may view
    # (tests/unit/api/test_artifact_collab_routes.py)
    "routes.files.artifact_collab": {
        "GET /api/artifacts/folders",
        "GET /api/artifacts/{artifact_id}/members",
        "PUT /api/artifacts/{artifact_id}/members/{user_id}",
        "DELETE /api/artifacts/{artifact_id}/members/{user_id}",
        "PUT /api/artifacts/{artifact_id}/link",
        "PUT /api/artifacts/{artifact_id}/folder",
        "POST /api/artifacts/{artifact_id}/copy",
    },
    # live artifacts: an artifact the caller may open (owner or member, service.get_as; checked again before each
    # pushed version) (tests/unit/api/test_artifact_live_routes.py)
    "routes.files.artifact_live": {
        "GET /api/artifacts/{artifact_id}/live",
        "GET /api/artifacts/{artifact_id}/versions/{number}/page",
        "GET /api/artifacts/{artifact_id}/versions/{number}/visual-diff",
    },
    # the chat inside an artifact: the caller's own conversation for an artifact he may open (owner or member)
    # (tests/unit/api/test_artifact_chat_routes.py)
    "routes.files.artifact_chat": {
        "GET /api/artifacts/{artifact_id}/chat",
        "POST /api/artifacts/{artifact_id}/chat",
    },
    # "Open as artifact": an answer of the caller's OWN chat (owned_conversation, 404 otherwise) becomes his artifact
    # (tests/unit/api/test_artifact_offer_routes.py)
    "routes.files.artifact_offer": {"POST /api/conversations/{conversation_id}/messages/{message_id}/artifact"},
    # the artifacts' runtime: each call checks that the viewer may open the artifact (its owner, or a shared one with
    # its link) and that the artifact declared the capability; storage is the viewer's own, ask and publish the owner's
    # a CodiCEBook's kernel (runtime/kernel.py): every call checks the switch, the notebook kind and that the viewer
    # is the artifact's OWNER (403 with the reason otherwise; GET tells any other viewer only that it cannot be run there), and
    # running needs the owner's decision for that notebook (tests/unit/api/test_artifact_kernel_access_routes.py);
    # the run records (runs, redo) and the per-notebook environment (environment, its build: the owner's one
    # approval of the declared list) go through the same owner check, kernel.check
    # browser-run records a browser run of the OWNER's, with interface.notebook_browser_kernel on
    # (tests/unit/assistant/artifacts/runtime/test_browser_kernel.py); comm sends the OWNER's page message to a
    # widget his running kernel opened, with interface.notebook_widgets on (runtime/kernel_widgets.py, the same
    # check_allowed; tests/unit/api/test_artifact_kernel_widgets_routes.py)
    "routes.files.artifact_kernel": {
        "GET /api/artifacts/{artifact_id}/runtime/kernel",
        "GET /api/artifacts/{artifact_id}/runtime/kernel/environment",
        "GET /api/artifacts/{artifact_id}/runtime/kernel/events",
        "GET /api/artifacts/{artifact_id}/runtime/kernel/runs",
        "GET /api/artifacts/{artifact_id}/runtime/kernel/output",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/ack",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/browser-run",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/close",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/comm",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/complete",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/environment/build",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/exec",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/graph",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/interrupt",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/open",
        "POST /api/artifacts/{artifact_id}/runtime/kernel/redo",
        "PUT /api/artifacts/{artifact_id}/runtime/kernel/folder",
        "PUT /api/artifacts/{artifact_id}/runtime/permissions/kernel",
        "PUT /api/artifacts/{artifact_id}/runtime/permissions/kernel-network",
    },
    "routes.files.artifact_runtime": {
        "DELETE /api/artifacts/{artifact_id}/runtime/db/{collection}/{doc_id}",
        "DELETE /api/artifacts/{artifact_id}/runtime/storage/item",
        "GET /api/artifacts/{artifact_id}/runtime/capabilities",
        "GET /api/artifacts/{artifact_id}/runtime/chat-files",
        "GET /api/artifacts/{artifact_id}/runtime/chat-files/read",
        "GET /api/artifacts/{artifact_id}/runtime/comments",
        "GET /api/artifacts/{artifact_id}/runtime/db",
        "GET /api/artifacts/{artifact_id}/runtime/db/{collection}",
        "GET /api/artifacts/{artifact_id}/runtime/db/{collection}/{doc_id}",
        "GET /api/artifacts/{artifact_id}/runtime/storage",
        "GET /api/artifacts/{artifact_id}/runtime/storage/item",
        "GET /api/artifacts/{artifact_id}/runtime/viewer",
        "PATCH /api/artifacts/{artifact_id}/runtime/db/{collection}/{doc_id}",
        "POST /api/artifacts/{artifact_id}/runtime/ask",
        "GET /api/artifacts/{artifact_id}/runtime/connectors",          # connectors: declared + the owner's grant,
        "POST /api/artifacts/{artifact_id}/runtime/connectors/call",    # reads only (runtime/connectors.py)
        "PUT /api/artifacts/{artifact_id}/runtime/permissions/connectors/{name}",   # the owner only
        "POST /api/artifacts/{artifact_id}/runtime/comments",
        "POST /api/artifacts/{artifact_id}/runtime/comments/{thread_id}/replies",
        "POST /api/artifacts/{artifact_id}/runtime/comments/{thread_id}/resolve",
        "POST /api/artifacts/{artifact_id}/runtime/db/batch",
        "POST /api/artifacts/{artifact_id}/runtime/db/{collection}/query",
        "POST /api/artifacts/{artifact_id}/runtime/files",
        "POST /api/artifacts/{artifact_id}/runtime/files/download",
        "POST /api/artifacts/{artifact_id}/runtime/publish",
        "PUT /api/artifacts/{artifact_id}/runtime/db/{collection}/{doc_id}",
        "PUT /api/artifacts/{artifact_id}/runtime/permissions/ask",
        "PUT /api/artifacts/{artifact_id}/runtime/grants/{capability}",     # the viewer's own "always allow" (grants.py)
        "PUT /api/artifacts/{artifact_id}/runtime/storage/item",
    },
    # text to speech in an artifact (runtime/speech.py): declared capability + the viewer may open it; a shared
    # viewer speaks only with the owner's "speech:shared" and never with his saved voices; clone, delete and the
    # sharing decision are the owner's only; per-viewer jobs, rate limits and a queue of one synthesis at a time
    "routes.files.artifact_speech": {
        "GET /api/artifacts/{artifact_id}/runtime/speech/voices",
        "POST /api/artifacts/{artifact_id}/runtime/speech/speak",
        "GET /api/artifacts/{artifact_id}/runtime/speech/jobs/{job_id}",
        "POST /api/artifacts/{artifact_id}/runtime/speech/preview",
        "POST /api/artifacts/{artifact_id}/runtime/speech/voices",
        "DELETE /api/artifacts/{artifact_id}/runtime/speech/voices/{name}",
        "PUT /api/artifacts/{artifact_id}/runtime/permissions/speech",
        "GET /api/artifacts/{artifact_id}/runtime/speech/audio/{asset_id}",
        "GET /api/artifacts/{artifact_id}/runtime/speech/samples",             # the owner's samples (owner only)
        "GET /api/artifacts/{artifact_id}/runtime/speech/samples/{sample_id}",
        "POST /api/artifacts/{artifact_id}/runtime/speech/samples",            # a recording of "Record" kept
    },
    "routes.integrations.channels": {
        "GET /api/channels/conversation/{conversation_id}",
    },
    "routes.chat.chat": {
        "POST /api/chat",
        "POST /api/chat/{conversation_id}/stop",
        "POST /api/chat/{conversation_id}/interject",
        "POST /api/chat/{conversation_id}/interject/withdraw",
        "GET /api/chat/{conversation_id}/stream",
        "GET /api/chat-active",
        "GET /api/chat/{conversation_id}/busy",
        "POST /api/chat/{conversation_id}/structured-output",
        "POST /api/permissions/{request_id}",
        "POST /api/messages/{message_id}/feedback",
    },
    "routes.chat.links": {
        "GET /api/chats/open",
        "POST /api/chats/open",          # the state change of opening a chat (moved off GET, security review r10)
        "POST /api/chat/{conversation_id}/send-to-chat",
        "POST /api/chats/send",
        "POST /api/chat/{conversation_id}/btw",
    },
    # the chat's own background tasks (owned_conversation; tests/unit/api/routes/chat/test_background_tasks_routes.py)
    "routes.chat.background": {
        "GET /api/chat/{conversation_id}/background-tasks",
        "POST /api/chat/{conversation_id}/background-tasks/{task_id}/stop",
    },
    # the agents map of the user's OWN chat (owned_conversation; the owner any chat's) (AGM-1,
    # tests/unit/api/routes/chat/test_agent_map_routes.py)
    "routes.chat.agent_map": {
        "GET /api/chat/{conversation_id}/agents",
        "GET /api/chat/{conversation_id}/agents/stream",
        "GET /api/chat/{conversation_id}/agents/{agent_id}",
        "POST /api/chat/{conversation_id}/agents/{agent_id}/message",
        "POST /api/chat/{conversation_id}/agents/{agent_id}/stop",
        "POST /api/chat/{conversation_id}/agents/stop",
        "DELETE /api/chat/{conversation_id}/agents/{agent_id}",
        "DELETE /api/chat/{conversation_id}/agents",
    },
    # the agents board (PC-3.5): the caller's OWN running chats only, like /api/chat-active; the `carlegid batch`
    # counts only for the owner (tests/unit/api/routes/chat/test_agent_sessions_routes.py)
    "routes.chat.agent_sessions": {"GET /api/agent-sessions"},
    # projects run by several agents (PC-7.1): every route reads the caller's OWN projects (store.get by user_id,
    # another account's is a 404); a code folder, run and apply need the owner inside the route
    # (tests/unit/api/routes/chat/test_agent_projects_routes.py)
    "routes.chat.agent_projects": {
        "GET /api/projects/agents", "POST /api/projects/agents", "GET /api/projects/agents/{project_id}",
        "POST /api/projects/agents/{project_id}/run", "POST /api/projects/agents/{project_id}/stop",
        "POST /api/projects/agents/{project_id}/cancel",           # a long run only (A63-01), the caller's own
        "POST /api/projects/agents/{project_id}/tasks/{task_id}/stop",
        "POST /api/projects/agents/{project_id}/tasks/{task_id}/reopen",
        "POST /api/projects/agents/{project_id}/tasks/{task_id}/rebase",
        "POST /api/projects/agents/{project_id}/tasks/{task_id}/replan",
        "GET /api/projects/agents/{project_id}/patch", "POST /api/projects/agents/{project_id}/patch",
        "POST /api/projects/agents/{project_id}/apply", "POST /api/projects/agents/{project_id}/checks",
        "POST /api/projects/agents/{project_id}/discard", "POST /api/projects/agents/{project_id}/undo",
        "DELETE /api/projects/agents/{project_id}",
    },
    "routes.chat.conversations": {
        "GET /api/conversations",
        "GET /api/conversations/archive",
        "PUT /api/conversations/order",                 # the user's own pinned chats only (user_id in the update)
        "POST /api/conversations",
        "GET /api/conversations/{conversation_id}",
        "PATCH /api/conversations/{conversation_id}",
        "GET /api/conversations/{conversation_id}/attached",
        "DELETE /api/conversations/{conversation_id}",
        "GET /api/conversations/{conversation_id}/share",
        "POST /api/conversations/{conversation_id}/share",
        "DELETE /api/conversations/{conversation_id}/share",
        "POST /api/conversations/{conversation_id}/suggestions",
        "POST /api/conversations/{conversation_id}/compact",
        "GET /api/conversations/{conversation_id}/summary",
        "POST /api/conversations/{conversation_id}/branches/{message_id}",
        "GET /api/conversations/{conversation_id}/warm-state",
        "GET /api/conversations/{conversation_id}/checkpoints",
        "POST /api/conversations/{conversation_id}/checkpoints/{checkpoint_id}/restore",
        "GET /api/conversations/{conversation_id}/export",
        "GET /api/conversations/{conversation_id}/variants/{message_id}",
        "POST /api/conversations/{conversation_id}/variants/{message_id}",
        "DELETE /api/conversations/{conversation_id}/messages/{message_id}",   # one message of the user's own chat
        "GET /api/conversations/{conversation_id}/context",
        "POST /api/conversations/{conversation_id}/fork",
    },
    "routes.files.diagrams": {
        "POST /api/diagrams/render",
    },
    "routes.files.files": {
        "POST /api/files/upload",
        "GET /api/files/by-path",
        "GET /api/files/{file_id}/model.glb",
        "GET /api/files/{file_id}/midi.wav",
        "GET /api/files/{file_id}/table",
        "GET /api/files/{file_id}",
    },
    "routes.files.gallery": {"GET /api/gallery"},       # the caller's own chats, files, artifacts, documents (UNS-12)
    # UNS-20: the caller's own look and wallpaper (a guest from the network: nothing read, nothing saved)
    "routes.system.appearance": {"GET /api/appearance", "PUT /api/appearance", "GET /api/appearance/picture",
                                 "PUT /api/appearance/picture", "DELETE /api/appearance/picture"},
    "routes.files.images": {
        "POST /api/images/edit",
    },
    # the Media studio (UNS-11): the account's OWN studio chat and jobs (keyed by its id), every action a chat tool
    # called through invoke_tool with the account's restrictions, the heavy-job and text limits of network_limits
    "routes.files.media_studio": {
        "GET /api/media-studio/catalog", "POST /api/media-studio/run", "GET /api/media-studio/jobs",
        "POST /api/media-studio/jobs/{job_id}/stop", "GET /api/media-studio/stream",
        "DELETE /api/media-studio/temporary/{chat_id}",
    },
    "routes.knowledge.knowledge": {
        "GET /api/knowledge/sources",
        "POST /api/knowledge/sources",
        "GET /api/knowledge/mail/folders",
        "POST /api/knowledge/mail",
        "POST /api/knowledge/sources/{source_id}/reindex",
        "DELETE /api/knowledge/sources/{source_id}",
        "PATCH /api/knowledge/sources/{source_id}",
        "GET /api/knowledge/open",
        "GET /api/knowledge/sources/{source_id}/report",
        "GET /api/knowledge/collections",
        "POST /api/knowledge/collections",
        "PATCH /api/knowledge/collections/{collection_id}",
        "GET /api/knowledge/collections/{collection_id}/members",
        "POST /api/knowledge/collections/{collection_id}/members",
        "DELETE /api/knowledge/collections/{collection_id}/members/{member_id}",
        "GET /api/knowledge/collections/{collection_id}/share-check",
        "PUT /api/knowledge/collections/{collection_id}/exclusions",
        "PUT /api/knowledge/collections/{collection_id}/sources",
        "DELETE /api/knowledge/collections/{collection_id}",
        "GET /api/knowledge/search",
        "GET /api/knowledge/inspect",
        "POST /api/knowledge/query-test",
        "GET /api/knowledge/status",
    },
    # PC-4.4: the asking account's OWN quota today (limits and use of nobody else): tests/unit/api/test_admin_routes.py
    "routes.system.quotas": {"GET /api/quotas/mine"},
    # PC-4.3: the groups a collection is shared with (its owner or the administrator, else 404) and a writer's folders
    # and update (its owner or a group that may write it, else 404): tests/unit/api/test_collection_groups_routes.py
    "routes.knowledge.collection_groups": {
        "GET /api/knowledge/collections/{collection_id}/groups",
        "PUT /api/knowledge/collections/{collection_id}/groups",
        "GET /api/knowledge/collections/{collection_id}/folders",
        "POST /api/knowledge/collections/{collection_id}/reindex",
    },
    "routes.chat.loops": {
        "GET /api/loops",
        "POST /api/loops/command",
        "POST /api/loops/stop",
        "POST /api/loops/goal",
    },
    "routes.files.media": {
        "POST /api/media/command",
    },
    "routes.files.medical_imaging": {
        "GET /api/medimaging/volumes/{token}",
        "GET /api/medimaging/volumes/{token}/slice.png",
    },
    "routes.knowledge.memory": {
        "GET /api/memory",
        "GET /api/memory/{memory_id}/photo",
        "POST /api/memory",
        "PATCH /api/memory/{memory_id}",
        "POST /api/memory/{memory_id}/confirm",
        "POST /api/memory/{memory_id}/review",
        "DELETE /api/memory/{memory_id}",
        "GET /api/instructions",
        "PUT /api/instructions",
        "PUT /api/conversations/{conversation_id}/working-memory",
        "GET /api/skills",
        "GET /api/learning/counts",
        "GET /api/skills/{skill_id}/export",
        "DELETE /api/skills/{skill_id}",
        "GET /api/profiles",
    },
    # the history of the user's OWN memories only (P32): another user's memory answers 404
    "routes.knowledge.memory_history": {
        "GET /api/memory/deleted",
        "GET /api/memory/{memory_id}/history",
        "GET /api/memory/{memory_id}/compare",
        "POST /api/memory/{memory_id}/restore",
    },
    # the skills editor (UNS-15): a learned skill per user (another user's answers 404); a SKILL.md of the owner's
    # disk answers 403 to anyone else (tests/unit/api/test_skill_editor_routes.py)
    "routes.knowledge.skill_editor": {
        "GET /api/skill-editor/skill",
        "POST /api/skill-editor/check",
        "PUT /api/skill-editor/skill",
        "GET /api/skill-editor/versions",
        "POST /api/skill-editor/restore",
        "POST /api/skill-editor/test",
    },
    # the map of the user's OWN memories only (P33): another user's memory answers 404
    "routes.knowledge.memory_map": {
        "GET /api/memory/map",
        "GET /api/memory/{memory_id}/records",
    },
    "routes.system.models": {
        "GET /api/models",
        "GET /api/models/card",
        "GET /api/models/cards",
        "GET /api/models/context",
    },
    "compat.openai": {
        "GET /v1/models",
        "POST /v1/chat/completions",
    },
    "routes.integrations.output_styles": {
        "GET /api/output-styles",
        "POST /api/output-styles",
        "DELETE /api/output-styles/{style_id}",
    },
    "routes.integrations.personas": {
        "GET /api/personas",
        "GET /api/personas/voices",
        "POST /api/personas",
        "DELETE /api/personas/{persona_id}",
    },
    "routes.chat.plans": {
        "PATCH /api/plans/{message_id}/{attachment_id}",
    },
    "routes.knowledge.project_memory": {
        "GET /api/projects/{project_id}/shared-memory",
        "PUT /api/projects/{project_id}/shared-memory/settings",
        "POST /api/projects/{project_id}/shared-memory",
        "PATCH /api/projects/{project_id}/shared-memory/{entry_id}",
        "DELETE /api/projects/{project_id}/shared-memory/{entry_id}",
        "GET /api/projects/{project_id}/member-roles",
        "PUT /api/projects/{project_id}/members/{member_id}/role",
    },
    "routes.knowledge.projects": {
        "GET /api/projects/toolbox/catalog",
        "GET /api/projects",
        "POST /api/projects",
        "PATCH /api/projects/{project_id}",
        "DELETE /api/projects/{project_id}",
        "GET /api/projects/{project_id}/members",
        "POST /api/projects/{project_id}/members",
        "DELETE /api/projects/{project_id}/members/{member_id}",
    },
    "routes.knowledge.proposals": {
        "GET /api/proposals",
        "GET /api/proposals/{proposal_id}",
        "POST /api/proposals/{proposal_id}/confirm",
        "POST /api/proposals/{proposal_id}/dismiss",
        "GET /api/projects/knowledge",
        "GET /api/projects/instructions-lint",
        "POST /api/projects/knowledge/propose",
        "POST /api/projects/init",
    },
    "routes.devices.push": {
        "GET /api/push/key",
        "POST /api/push/subscribe",
        "POST /api/push/unsubscribe",
        "POST /api/push/test",
    },
    "routes.devices.record": {
        "POST /api/record/start",
        "POST /api/record/{recording_id}/chunk",
        "GET /api/record/conversation/{conversation_id}",
        "GET /api/record/{recording_id}",
        "POST /api/record/{recording_id}/stop",
        "GET /api/record/{recording_id}/transcript",
        "GET /api/record/{recording_id}/timeline",
        "GET /api/record/{recording_id}/chunks/{index}/audio",
        "POST /api/record/{recording_id}/actions/{number}",
        "DELETE /api/record/{recording_id}",
    },
    # A63-04: the /v1 key rules (check_api_key); stored responses only with their switch on, the caller's OWN only
    # (account folder + a scoped key sees only its own: another account's or key's id answers 404). A63-06: compact
    # only with integrations.openai_api.compaction on (404 off); its item is signed and bound to the caller's account
    "compat.responses": {
        "POST /v1/responses", "POST /v1/responses/compact", "GET /v1/responses/{response_id}",
        "POST /v1/responses/{response_id}/cancel",
    },
    # A63-05: the /v1 key rules at the handshake (check_api_key, an Origin refused); only with its switch on; every
    # stream id checked against the caller (same account AND key: another one's stream is not_found)
    "compat.responses_ws": {"WS /v1/responses"},
    # UNS-21: the /v1 key rules (common.check_api_key), raw-model scope check, network limits (network_limits.py)
    "compat.completions": {"POST /v1/completions", "POST /v1/embeddings"},
    "compat.images": {"POST /v1/images/generations"},
    # colibri C3: the edit_image tool through invoke_tool, the image rules above (multipart, no Origin header)
    "compat.image_edits": {"POST /v1/images/edits"},
    # proposal item 08: the caller's OWN videos only (another account's id answers 404), the image rules above
    "compat.videos": {"POST /v1/videos", "GET /v1/videos", "GET /v1/videos/{video_id}",
                      "GET /v1/videos/{video_id}/content", "DELETE /v1/videos/{video_id}",
                      "POST /v1/videos/{video_id}/remix"},
    "compat.audio": {"POST /v1/audio/speech", "POST /v1/audio/transcriptions"},
    # proposal item 07: owner only inside the route (fine_tuning_files.owner_access: a network client is refused, an
    # admin account's full key is the owner), each account's own files and jobs (another account's id answers 404)
    "compat.fine_tuning_files": {"POST /v1/files", "GET /v1/files", "GET /v1/files/{file_id}",
                                 "GET /v1/files/{file_id}/content", "DELETE /v1/files/{file_id}"},
    "compat.fine_tuning": {"POST /v1/fine_tuning/jobs", "GET /v1/fine_tuning/jobs", "GET /v1/fine_tuning/jobs/{job_id}",
                           "GET /v1/fine_tuning/jobs/{job_id}/events", "GET /v1/fine_tuning/jobs/{job_id}/checkpoints",
                           "POST /v1/fine_tuning/jobs/{job_id}/cancel", "POST /v1/fine_tuning/jobs/{job_id}/pause",
                           "POST /v1/fine_tuning/jobs/{job_id}/resume"},
    # FEAT-22b: opt-in (404 when off); every call checks the caller's account against the collection's permissions
    # (collection_for_user / writable_collection): another account's store and a removed reader answer 404
    "compat.vector_stores": {"POST /v1/vector_stores", "GET /v1/vector_stores", "GET /v1/vector_stores/{store_id}",
                             "POST /v1/vector_stores/{store_id}/files", "GET /v1/vector_stores/{store_id}/files",
                             "GET /v1/vector_stores/{store_id}/files/{file_id}",
                             "POST /v1/vector_stores/{store_id}/search"},
    # A63-07: opt-in (404 when off), the /v1 key rules and the raw-model scope check; the caller's OWN batches only
    # (account folder + a scoped key sees only its own: another account's or key's id answers 404)
    "compat.batches": {"POST /v1/batches", "GET /v1/batches", "GET /v1/batches/{batch_id}",
                       "GET /v1/batches/{batch_id}/output", "POST /v1/batches/{batch_id}/cancel"},
    # A63-10: opt-in (404 when off); the /v1 key rules, an agent-only key refused (check_raw_model_access); the
    # caller's OWN sessions only (account folder + a scoped key sees only its own: another account's id answers 404);
    # files read and written without following a link (python_session_store.py), downloads never rendered as a page
    "compat.python_sessions": {"POST /v1/python_sessions", "GET /v1/python_sessions/{session_id}",
                               "DELETE /v1/python_sessions/{session_id}", "POST /v1/python_sessions/{session_id}/files",
                               "GET /v1/python_sessions/{session_id}/files/{file_id}"},
    "routes.chat.resume": {
        "GET /api/chat-interrupted",
        "GET /api/chat/{conversation_id}/interrupted",
        "POST /api/chat/{conversation_id}/interrupted/dismiss",
    },
    "routes.chat.runs": {
        "POST /api/runs/import",
        "GET /api/runs/{conversation_id}",
        "GET /api/runs/{conversation_id}/trace",
        "GET /api/runs/{conversation_id}/message/{message_id}",
        "GET /api/runs/{conversation_id}/run/{run_id}",
        "GET /api/runs/{conversation_id}/run/{run_id}/export",
        "GET /api/runs/{conversation_id}/run/{run_id}/bundle",
        "GET /api/runs/{conversation_id}/run/{run_id}/task-state",
        "POST /api/runs/{conversation_id}/run/{run_id}/reproduce",
        "GET /api/runs/{conversation_id}/turn-kind-votes",
        "PUT /api/runs/{conversation_id}/run/{run_id}/turn-kind-vote",
    },
    "routes.integrations.shared": {
        "GET /api/shared/{token}",
        # links_router (/api/share-links: the caller's own links; GRK-20 "Make a copy", a chat of the CALLER's own
        # from what the link shows, tests/unit/api/test_shared_copy.py) is not this module's `router`: not listed here
    },
    "routes.devices.speech": {
        "POST /api/speech/transcribe",
        "POST /api/speech/prepare",        # P2-6: loads the fast model only (no data in or out), as transcribe would
        "POST /api/speech/synthesize",
        "POST /api/speech/override",
        "GET /api/speech/tempo",           # her pace chosen by this user (voice_tempo.py): per user, no other data
        "POST /api/speech/tempo",
        "WS /api/speech/wake",
    },
    "routes.devices.pronunciation": {      # UNS-24: each user's own words; the shared ones read-only (PUT: 403)
        "GET /api/speech/pronunciation",
        "PUT /api/speech/pronunciation",
        "POST /api/speech/pronunciation/preview",
    },
    "routes.system.system": {
        "GET /api/health",
        "GET /api/config",
        "GET /api/features",                 # which parts of CarlEgid run (no personal data): the UI hides the rest
        "GET /api/stats",
        "GET /api/tools",
    },
    "routes.chat.tasks": {
        "GET /api/tasks",
        "POST /api/tasks",
        "POST /api/tasks/briefing",
        "PATCH /api/tasks/{task_id}",
        "DELETE /api/tasks/{task_id}",
        "GET /api/jobs",
        "GET /api/notifications",
        "POST /api/notifications/read",
        "GET /api/audit",
    },
    "routes.integrations.triggers": {
        "POST /v1/triggers/{task_id}",
    },
    # the results inbox: per-user store (a person sees and dismisses only their own items)
    "routes.integrations.inbox": {
        "GET /api/inbox",
        "POST /api/inbox/read",
        "POST /api/inbox/{item_id}/dismiss",
    },
    "routes.knowledge.user_actions": {
        "GET /api/user-actions",
        "GET /api/user-actions/summary",
        "GET /api/user-actions/{item_id}",
        "POST /api/user-actions",
        "PATCH /api/user-actions/{item_id}",
        "POST /api/user-actions/{item_id}/accept",
        "POST /api/user-actions/{item_id}/reopen",
        "POST /api/user-actions/{item_id}/done",
        "POST /api/user-actions/{item_id}/dismiss",
        "POST /api/user-actions/{item_id}/snooze",
    },
    "routes.files.videos": {
        "POST /api/videos/extend",
        "POST /api/videos/audio",
        "POST /api/videos/jobs/{job_id}/resume",
        "GET /api/videos/jobs/{job_id}",
    },
}


def _dependency_calls(dependant):
    yield dependant.call
    for sub in dependant.dependencies:
        yield from _dependency_calls(sub)


def route_modules() -> list[str]:
    """Every module under engine/api/ that may hold a router, as its dotted path below engine.api."""
    return sorted(".".join(path.relative_to(API_DIR).with_suffix("").parts) for path in API_DIR.rglob("*.py")
                  if path.name != "__init__.py" and path.parent != API_DIR)


def inventory() -> tuple[dict[str, set[str]], list[tuple[str, str]]]:
    """({module: routes without require_owner}, [(method, path) of the owner-only HTTP routes])."""
    reachable: dict[str, set[str]] = {}
    owner_only: list[tuple[str, str]] = []
    for name in route_modules():
        router = getattr(importlib.import_module(f"engine.api.{name}"), "router", None)
        if router is None:
            continue
        for route in router.routes:
            if not isinstance(route, (APIRoute, APIWebSocketRoute)):
                continue
            methods = sorted(route.methods) if isinstance(route, APIRoute) else ["WS"]
            if require_owner in set(_dependency_calls(route.dependant)):
                owner_only += [(method, route.path) for method in methods if method != "WS"]
            else:
                reachable.setdefault(name, set()).add(f"{','.join(methods)} {route.path}")
    return reachable, owner_only


def test_every_route_module_is_mounted_by_the_app():
    from engine.app.features import ROUTERS                # the app mounts its routers from this table (I217 M2)

    with_router = [name for name in route_modules()
                   if getattr(importlib.import_module(f"engine.api.{name}"), "router", None) is not None]
    assert len(with_router) > 40
    mounted = {spec.split(":")[0].removeprefix("engine.api.") for _, spec in ROUTERS}
    assert sorted(set(with_router) - mounted) == []


def test_routes_reachable_from_the_network_are_the_reviewed_ones():
    reachable, _ = inventory()
    found = {(module, route) for module, routes in reachable.items() for route in routes}
    reviewed = {(module, route) for module, routes in NETWORK_REACHABLE.items() for route in routes}
    assert sorted(found - reviewed) == [], ("new routes reachable by network users: add Depends(require_owner) or, "
                                           "when they are per-user and check ownership, add them to NETWORK_REACHABLE")
    assert sorted(reviewed - found) == [], "routes no longer reachable (or gone): remove them from NETWORK_REACHABLE"


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):        # starts and then closes the engine (lifespan)
        yield application


def test_every_owner_only_route_refuses_a_network_user(app):
    lan = TestClient(app, client=LAN)
    response = lan.post("/api/auth/register", json={"username": "network_user", "password": "segreta123"})
    assert response.status_code == 200, response.text
    assert response.json()["user"]["role"] == "user"
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    _, owner_only = inventory()
    assert len(owner_only) > 100
    wrong = []
    for method, path in owner_only:
        url = re.sub(r"\{[^}]+\}", "0" * 32, path)
        kwargs = {"headers": headers}
        if method in ("POST", "PUT", "PATCH"):
            kwargs["json"] = {}
        status = lan.request(method, url, **kwargs).status_code
        if status != 403:
            wrong.append((method, path, status))
    assert wrong == []


def test_mcp_serve_routes_stay_owner_only():
    """They run CarlEgid's tools and, with ask_agent on, its domain agents: never reachable by a network user."""
    reachable, owner_only = inventory()
    assert "routes_mcp_serve" not in reachable
    assert {("GET", "/api/mcp-serve/tools"), ("POST", "/api/mcp-serve/call")} <= set(owner_only)


def test_invite_routes_stay_owner_only():
    """UNS-22: making, listing and revoking invite codes, their QR codes and the registration mode are the owner's;
    a network user only redeems a code, through POST /api/auth/register (reviewed above)."""
    reachable, owner_only = inventory()
    assert "routes.system.invites" not in reachable
    assert {("GET", "/api/invites"), ("POST", "/api/invites"), ("POST", "/api/invites/qr"),
            ("PUT", "/api/invites/mode"), ("POST", "/api/invites/{invite_id}/revoke")} <= set(owner_only)


def test_interface_mods_routes_stay_owner_only():
    """RG-9: the interface mods (a theme changes the owner's interface, a panel reads the to-do list) are the owner's
    alone; a panel's page is served by GET /a/_mod/... (the artifacts' page route: its signed key or 404)."""
    reachable, owner_only = inventory()
    assert "routes.system.interface_mods" not in reachable
    assert {("GET", "/api/interface-mods"), ("PUT", "/api/interface-mods"),
            ("POST", "/api/interface-mods/{name}/enable"), ("POST", "/api/interface-mods/{name}/disable"),
            ("DELETE", "/api/interface-mods/{name}"),
            ("GET", "/api/interface-mods/{name}/data/{collection}")} <= set(owner_only)   # what a panel reads


def test_skill_creator_and_catalog_routes_stay_owner_only():
    """SKC-1: creating, importing and exporting skill folders writes and reads the owner's home and projects, and the
    official catalogs reach GitHub as the owner's work: require_owner on every one, never a network user's."""
    reachable, owner_only = inventory()
    assert "routes.knowledge.skill_creator" not in reachable and "routes.integrations.skill_catalog" not in reachable
    assert {("GET", "/api/skill-editor/locations"), ("POST", "/api/skill-editor/draft"),
            ("POST", "/api/skill-editor/create"), ("POST", "/api/skill-editor/import"),
            ("GET", "/api/skill-editor/export"), ("GET", "/api/skill-catalog"),
            ("POST", "/api/skill-catalog/install")} <= set(owner_only)



def test_skill_evals_routes_stay_owner_only():
    """SKC-2: the Skill Creator's evaluations run sub-agents on the owner's machine, write into his skill folders and
    serve the runs' files: the owner's alone (the router's require_owner), never a network user's."""
    reachable, owner_only = inventory()
    assert "routes.knowledge.skill_evals" not in reachable
    assert {("GET", "/api/skill-evals/overview"), ("PUT", "/api/skill-evals/case"),
            ("POST", "/api/skill-evals/case/remove"), ("POST", "/api/skill-evals/runs"),
            ("GET", "/api/skill-evals/job"), ("POST", "/api/skill-evals/job/cancel"),
            ("GET", "/api/skill-evals/iteration"), ("GET", "/api/skill-evals/file"),
            ("PUT", "/api/skill-evals/feedback"), ("POST", "/api/skill-evals/improve"),
            ("POST", "/api/skill-evals/improve/apply"), ("POST", "/api/skill-evals/compare"),
            ("POST", "/api/skill-evals/queries/generate"), ("PUT", "/api/skill-evals/queries"),
            ("POST", "/api/skill-evals/triggers/measure"), ("POST", "/api/skill-evals/triggers/optimize"),
            ("POST", "/api/skill-evals/triggers/apply"), ("GET", "/api/skill-evals/package")} <= set(owner_only)
