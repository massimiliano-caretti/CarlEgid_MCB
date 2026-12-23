"""
What each feature contributes to the HTTP API (I217 M2): one ordered table of the routers keeps the registration
order of before, so the profile `full` builds exactly the same application (docs/openapi.json). Which features run
is decided in engine/core/features.py (re-exported here); their tools are in engine/tools/framework/catalogue.py.

  ROUTERS                     (feature, "module:attribute") in registration order
  include_routers(app, s)     includes the routers of the active features, in order
  describe(settings)          the read-out of GET /api/features (each feature on / off, available here, the
                              packages it lacks: engine/core/feature_packages.py)
"""

from __future__ import annotations

import importlib
from typing import Any

from engine.core.features import FEATURES, PROFILES, Feature, active, problems, profile  # noqa: F401  (one place)

# The HTTP routers in registration order (the order of before: a full profile builds the same OpenAPI document)
ROUTERS: tuple[tuple[str, str], ...] = (
    ("core", "engine.api.routes.system.system:router"), ("core", "engine.api.routes.system.auth:router"),
    ("core", "engine.api.routes.system.network_activity:router"),
    ("core", "engine.api.routes.system.network_block:router"),
    ("core", "engine.api.routes.system.models:router"), ("core", "engine.api.routes.chat.conversations:router"),
    ("core", "engine.api.routes.chat.mentions:router"),
    ("core", "engine.api.routes.chat.chat:router"), ("core", "engine.api.routes.files.files:router"),
    ("voice", "engine.api.routes.devices.speech:router"), ("core", "engine.api.routes.knowledge.memory:router"),
    ("core", "engine.api.routes.knowledge.memory_history:router"),
    ("core", "engine.api.routes.knowledge.memory_map:router"),
    ("core", "engine.api.routes.chat.tasks:router"), ("knowledge", "engine.api.routes.knowledge.knowledge:router"),
    ("knowledge", "engine.api.routes.knowledge.collection_groups:router"),     # groups sharing a collection (PC-4.3)
    ("core", "engine.api.routes.knowledge.projects:router"),
    ("automations", "engine.api.routes.integrations.calendar:router"), ("api", "engine.api.compat.openai:router"),
    ("coding", "engine.api.routes.files.editor:router"),
    ("channels", "engine.api.routes.devices.push:router"), ("channels", "engine.api.routes.integrations.shared:router"),
    ("media", "engine.api.routes.files.images:router"), ("media", "engine.api.routes.files.videos:router"),
    ("core", "engine.api.routes.chat.links:router"), ("core", "engine.api.routes.files.diagrams:router"),
    ("media", "engine.api.routes.files.medical_imaging:router"),
    ("cameras", "engine.api.routes.devices.camera_mode:router"),
    ("cameras", "engine.api.routes.devices.security_cameras:router"),
    ("core", "engine.api.routes.system.permissions:router"),
    ("core", "engine.api.routes.system.permission_modes:router"),
    ("coding", "engine.api.routes.system.sandbox_network:router"), ("core", "engine.api.routes.system.trash:router"),
    ("coding", "engine.api.routes.system.project_trust:router"),
    ("core", "engine.api.routes.chat.plans:router"), ("browser", "engine.api.routes.integrations.browser:router"),
    ("voice", "engine.api.routes.integrations.personas:router"),
    ("voice", "engine.api.routes.integrations.avatar_photo:router"),
    ("core", "engine.api.routes.integrations.output_styles:router"),
    ("automations", "engine.api.routes.integrations.automations:router"),
    ("coding", "engine.api.routes.chat.arena:router"), ("memory", "engine.api.routes.knowledge.proposals:router"),
    ("memory", "engine.api.routes.knowledge.rule_hooks:router"),
    ("core", "engine.api.routes.chat.resume:router"), ("core", "engine.api.routes.chat.traces:router"),
    ("core", "engine.api.routes.chat.away:router"),                  # away mode and its return card (SG-9)
    ("core", "engine.api.routes.chat.runs:router"), ("backends", "engine.api.routes.system.llamacpp:router"),
    ("backends", "engine.api.routes.system.model_folders:router"),     # Hugging Face / MLX folders (UNS-27)
    ("core", "engine.api.routes.system.model_providers:router"),       # Anthropic / OpenRouter (UNS-27)
    ("core", "engine.api.routes.system.engines:router"),               # the engine selector (engines.selector)
    ("core", "engine.api.routes.system.idle_restart:router"),         # the guarded restart (UNS-17)
    ("core", "engine.api.routes.system.updates:router"),              # Settings > Updates from GitHub
    ("core", "engine.api.routes.system.models_engines:router"),       # Settings > Models and engines (E3a)
    ("backends", "engine.api.routes.integrations.steering:router"),
    ("backends", "engine.api.routes.integrations.steering:live_router"),
    ("api", "engine.api.compat.anthropic:router"), ("api", "engine.api.compat.responses:router"),
    ("api", "engine.api.compat.responses_ws:router"),                  # WS /v1/responses, opt-in (A63-05)
    ("memory", "engine.api.routes.knowledge.project_memory:router"),
    ("channels", "engine.api.routes.integrations.telegram:router"),
    ("channels", "engine.api.routes.integrations.channels:router"),
    ("channels", "engine.api.routes.integrations.remote:router"),
    ("automations", "engine.api.routes.chat.batch:router"), ("coding", "engine.api.routes.integrations.git:router"),
    ("core", "engine.api.routes.chat.workspace:router"), ("core", "engine.api.routes.knowledge.user_actions:router"),
    ("coding", "engine.api.routes.chat.remote_workspace:router"),
    ("coding", "engine.api.routes.chat.coding_batches:router"),             # `carlegid batch` (PC-3.2)
    ("media", "engine.api.routes.files.media:router"), ("core", "engine.api.routes.system.health:router"), ("core", "engine.api.routes.system.tls_authority:router"), ("core", "engine.api.routes.system.version:router"),
    ("coding", "engine.api.routes.system.packages:router"), ("api", "engine.api.routes.system.api_keys:router"),
    ("automations", "engine.api.routes.integrations.webhooks:router"),
    ("api", "engine.api.routes.integrations.triggers:router"),
    ("channels", "engine.api.routes.integrations.shared:links_router"),
    ("agents", "engine.api.routes.integrations.agents:router"),
    ("mcp", "engine.api.routes.integrations.mcp_web:router"),
    ("mcp", "engine.api.routes.integrations.mcp_serve:router"), ("core", "engine.api.routes.chat.loops:router"),
    ("coding", "engine.api.routes.system.package_catalog:router"),
    ("coding", "engine.api.routes.integrations.plugins:router"),
    ("coding", "engine.api.routes.integrations.vscode:router"),
    ("voice", "engine.api.routes.devices.record:router"),
    ("automations", "engine.api.routes.integrations.briefing:router"),
    ("coding", "engine.api.routes.integrations.forge_watch:router"),
    ("home", "engine.api.routes.devices.homeassistant:router"),
    ("core", "engine.api.routes.system.ollama_power:router"),
    ("core", "engine.api.routes.system.earth:router"),
    ("core", "engine.api.routes.system.quiet_bench:router"),
    ("agents", "engine.api.routes.integrations.society:router"),
    ("media", "engine.api.routes.integrations.music_model:router"),
    ("core", "engine.api.routes.integrations.media_mark:router"),     # the AI-generated mark's switch (LC-1)
    ("core", "engine.api.routes.integrations.connectors:router"),
    ("core", "engine.api.routes.integrations.mail_oauth:router"),
    ("core", "engine.api.routes.chat.background:router"),
    ("coding", "engine.api.routes.chat.environments:router"),
    ("coding", "engine.api.routes.chat.environment_records:router"),  # PC-8.11: re-run a green check
    ("core", "engine.api.routes.integrations.external_import:router"),
    ("mcp", "engine.api.routes.integrations.project_mcp:router"),
    ("coding", "engine.api.routes.chat.terminal:router"),
    ("core", "engine.api.routes.chat.workflows:router"),
    ("core", "engine.api.routes.integrations.inbox:router"),
    ("coding", "engine.api.routes.integrations.forge_bot:router"),
    ("memory", "engine.api.routes.knowledge.workflow_recording:router"),
    ("core", "engine.api.routes.system.status_line:router"),
    ("core", "engine.api.routes.files.artifact_collab:router"),       # before artifacts: /api/artifacts/folders
    ("core", "engine.api.routes.files.artifacts:router"),
    ("core", "engine.api.routes.files.artifact_live:router"),          # new versions pushed, a page, the visual diff
    ("core", "engine.api.routes.files.artifact_runtime:router"),
    ("core", "engine.api.routes.files.artifact_responses:router"),     # a form's responses (AP-2)
    ("core", "engine.api.routes.files.artifact_speech:router"),
    ("core", "engine.api.routes.files.artifact_kernel:router"),        # a CodiCEBook's cells run on this machine
    ("core", "engine.api.routes.files.artifact_policy:router"),
    ("core", "engine.api.routes.files.artifact_policy:grants_router"),
    ("core", "engine.api.routes.files.artifact_chat:router"),
    ("core", "engine.api.routes.files.artifact_offer:router"),         # "Open as artifact" under a long answer
    ("core", "engine.api.routes.files.artifact_todo:router"),          # the owner's "What is left" page
    ("voice", "engine.api.routes.devices.companion_feed:router"),      # CarlEgid's companion window for VS Code
    ("finetuning", "engine.api.routes.system.training:router"),        # the Training page (UNS-1)
    ("finetuning", "engine.api.routes.system.training_gate:router"),   # its evaluation gate (PC-5.3)
    ("finetuning", "engine.api.routes.system.training_guided:router"),  # its guided path's data step (PC-5.4)
    ("core", "engine.api.routes.system.model_arena:router"),           # the Model Arena page (UNS-6)
    ("core", "engine.api.routes.knowledge.skill_editor:router"),       # the skills editor (UNS-15)
    ("core", "engine.api.routes.knowledge.skill_creator:router"),      # the Skill Creator, import, export (SKC-1)
    ("core", "engine.api.routes.integrations.skill_catalog:router"),   # the official skill catalogs (SKC-1)
    ("api", "engine.api.compat.completions:router"),                   # /v1 beyond chat (UNS-21)
    ("api", "engine.api.compat.images:router"), ("api", "engine.api.compat.audio:router"),
    ("api", "engine.api.compat.image_edits:router"),                   # /v1/images/edits (colibri C3)
    ("finetuning", "engine.api.compat.fine_tuning_files:router"),   # /v1/files for fine-tuning (proposal 07)
    ("finetuning", "engine.api.compat.fine_tuning:router"),         # /v1/fine_tuning/jobs (proposal 07)
    ("api", "engine.api.compat.vector_stores:router"),                 # /v1/vector_stores, opt-in (FEAT-22b)
    ("api", "engine.api.compat.python_sessions:router"),               # /v1/python_sessions, opt-in (A63-10)
    ("api", "engine.api.compat.videos:router"),                        # the Videos API (proposal item 08)
    ("api", "engine.api.routes.system.api_monitor:router"),            # the API monitor page (UNS-21)
    ("finetuning", "engine.api.routes.system.data_builder:router"),    # the Synthetic data page (UNS-5)
    ("voice", "engine.api.routes.devices.pronunciation:router"),       # the voice's pronunciation dictionary (UNS-24)
    ("core", "engine.api.routes.chat.plans:research_router"),          # the deep research's sites (UNS-14)
    ("core", "engine.api.routes.files.gallery:router"),                # the Gallery page (UNS-12)
    ("core", "engine.api.routes.knowledge.skill_evals:router"),       # the Skill Creator's test runs (SKC-2)
    ("media", "engine.api.routes.files.media_studio:router"),          # the Media studio page (UNS-11)
    ("core", "engine.api.routes.system.invites:router"),               # invite codes and the phone QR (UNS-22)
    ("core", "engine.api.routes.system.user_groups:router"),           # groups of accounts and their limits (FEAT-19)
    ("core", "engine.api.routes.system.oidc_auth:router"),             # sign-in with the identity provider (FEAT-20)
    ("core", "engine.api.routes.system.local_owner:router"),           # the local owner proof (SEC-16b)
    ("core", "engine.api.routes.chat.team_channels:router"),           # the shared team channels (FEAT-18)
    ("core", "engine.api.routes.system.scim:router"),                  # SCIM provisioning by the provider (FEAT-20)
    ("core", "engine.api.routes.system.scim:owner_router"),            # its token, made by the owner
    ("core", "engine.api.routes.system.sso_settings:router"),          # the company sign-in settings (PC-4.2)
    ("core", "engine.api.routes.system.admin:router"),                 # the admin panel (PC-4.4)
    ("core", "engine.api.routes.system.quotas:router"),                # an account's own quota today (PC-4.4)
    ("core", "engine.api.routes.system.model_hub:router"),             # the Model Hub page (UNS-9, UNS-23)
    ("core", "engine.api.routes.system.appearance:router"),            # each user's look of the interface (UNS-20)
    ("core", "engine.api.routes.system.interface_mods:router"),        # the owner's interface mods (RG-9, off)
    ("core", "engine.api.routes.system.cache_cleanup:router"),         # the Cache cleanup page (UNS-25)
    ("core", "engine.api.routes.system.live_checks:router"),           # the Live checks page (#/live-checks)
    ("browser", "engine.api.routes.integrations.browser_pane:router"),  # the browser pane beside the chat (UNS-26)
    ("core", "engine.api.routes.chat.agent_map:router"),              # the chat's agents map (AGM-1)
    ("core", "engine.api.routes.chat.agent_sessions:router"),         # the agents board (PC-3.5)
    ("coding", "engine.api.routes.chat.agent_projects:router"),       # projects run by several agents (PC-7.1)
    ("core", "engine.api.routes.system.metrics:router"),               # GET /metrics for Prometheus (off: 404)
    ("coding", "engine.api.routes.system.cloud_step:router"),          # the cloud step's spend and budget (PC-2.1)
    ("coding", "engine.api.routes.system.session_container:router"),   # the session container's state (PC-3.1)
    ("core", "engine.api.routes.system.desktop_capture:router"),       # the desktop app capture here (A63-17)
    ("core", "engine.api.routes.system.desktop_capture:client_router"),  # external desktop clients (DESK-14, off: 404)
    ("core", "engine.api.routes.system.desktop_overlay:router"),      # the desktop agent's overlay (DESK-05, off: 404)
    ("api", "engine.api.compat.batches:router"),                       # /v1/batches, opt-in (A63-07)
    ("core", "engine.api.routes.chat.replay:router"),                  # redo a request and compare (SG-4)
    ("core", "engine.api.routes.system.eval_lab:router"),              # the evaluation lab (LAB-1), owner only
    ("core", "engine.api.routes.integrations.container_ext:router"),   # the container connector (off: 404)
)


def include_routers(app: Any, settings: Any) -> None:
    """Includes the routers of the active features in the registration order of ROUTERS."""
    running = active(settings)
    for feature, spec in ROUTERS:
        if feature in running:
            module, attribute = spec.split(":")
            app.include_router(getattr(importlib.import_module(module), attribute))


def describe(settings: Any) -> dict:
    """GET /api/features: the profile and every feature with whether it runs."""
    from engine.core.feature_packages import missing, unavailable

    running, lacking = active(settings), unavailable(set(FEATURES))
    return {"profile": profile(settings), "problems": problems(settings),
            "features": [{"name": f.name, "label": f.label, "summary": f.summary, "active": f.name in running,
                          "available": f.name not in lacking, "missing": missing(f.name)}
                         for f in FEATURES.values()]}
