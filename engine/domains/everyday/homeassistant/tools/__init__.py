"""
Tools of the Home Assistant agent (engine/domains/everyday/homeassistant/agent.py). They exist only in the agent's runs,
except ha_state, which also stays in the main loop as a keyword-only tool ("is the front door locked?").

Every tool opens its own short session (access.open_session: configured, local model only, owner or allowed network
user, online declaration / consent). Results are what Home Assistant returns or what analysis.py computes.

Acting on the home (ha_control):
  - names are resolved to entities first (home.py); unknown or ambiguous names stop the call with the candidates;
  - a SECURITY- / SAFETY-relevant call (safety.py: locks, alarms, garage doors, gates, heaters, ovens, valves,
    system services) ALWAYS shows its own confirmation, which full access, "always allow" and an "auto" policy never
    answer; in a run nobody can confirm (automation, schedule, channel) it is refused unless the owner wrote that
    exact rule (homeassistant.unattended_rules);
  - a MASS change (more entities than homeassistant.mass_change_threshold) shows the full list first (preview) and
    asks the same way; in a run nobody can confirm it is refused at once, whatever the rules (owner, 2026-12-16);
  - any other call asks too, every time (D64: full access, "always allow" and an "auto" policy never approve it;
    in an unattended run the task's grants answer); the dialog lists the resolved entities;
  - every executed or refused action is recorded in the audit log ("homeassistant:<tool>") with the entities;
  - the states are read back after the call: the answer reports what HA says now, not what was asked.
Configuration (ha_config_write): the YAML is validated by Home Assistant, the diff is shown in a confirmation that
always appears, the previous version is backed up under data/homeassistant/backups, and HA's config check runs after
the write. Backups: create with the normal permission; restore only on the user's explicit request, always confirmed.
Network users (when the owner opened the agent to them) see and control only their areas / entities; configuration,
logs, templates, backups, Supervisor and files are owner-only.
"""

from __future__ import annotations

# Split by responsibility into: common, backup, config, config_write, control, dashboard, e_s_p_home_check, files,
# history, overview, system, template, troubleshoot, catalog, state. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "typing": ("Any",),
    "engine.domains.everyday.homeassistant": ("analysis", "files", "safety", "yaml_io"),
    "engine.domains.everyday.homeassistant.access": ("OWNER_ONLY", "load_home"),
    "engine.domains.everyday.homeassistant.client": ("HAError",),
    "engine.domains.everyday.homeassistant.config": ("options",),
    "engine.domains.everyday.homeassistant.home": ("Home",),
    "engine.security.privacy.sensitive": ("deferred_dialog_caution",),
    "engine.tools.framework.base": (
        "PATH_SCOPE_READ", "PermissionPlan", "Tool", "ToolContext", "ToolResult", "truncate",
    ),
    "engine.domains.everyday.homeassistant.tools.common": (
        "AGENT_NAME", "GROUP", "HATool", "KINDS", "MAX_OUTPUT", "STRING_LIST", "_config_id", "_items", "_new_id",
        "_parse_yaml", "audit", "confirm", "validate", "open_session",
    ),
    "engine.domains.everyday.homeassistant.tools.backup": ("HABackupTool",),
    "engine.domains.everyday.homeassistant.tools.config": ("HAConfigTool",),
    "engine.domains.everyday.homeassistant.tools.config_write": ("HAConfigWriteTool",),
    "engine.domains.everyday.homeassistant.tools.control": (
        "HAControlTool", "MAX_RELATED_LOOKUPS", "MESSAGE_DOMAINS", "MESSAGE_FIELDS", "related_entities",
    ),
    "engine.domains.everyday.homeassistant.tools.dashboard": ("HADashboardTool",),
    "engine.domains.everyday.homeassistant.tools.e_s_p_home_check": ("HAESPHomeCheckTool",),
    "engine.domains.everyday.homeassistant.tools.files": ("HAFilesTool",),
    "engine.domains.everyday.homeassistant.tools.history": ("HAHistoryTool", "_time_window"),
    "engine.domains.everyday.homeassistant.tools.overview": ("HAOverviewTool",),
    "engine.domains.everyday.homeassistant.tools.system": ("HASystemTool",),
    "engine.domains.everyday.homeassistant.tools.template": ("HATemplateTool",),
    "engine.domains.everyday.homeassistant.tools.troubleshoot": ("HATroubleshootTool",),
    "engine.domains.everyday.homeassistant.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.everyday.homeassistant.tools.state": ("HAStateTool",),
}, modules=("json", "re", "time"))
