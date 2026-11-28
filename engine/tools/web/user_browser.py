"""
The browser tool on the user's own browser (target "user_browser", engine/integrations/browser/user_channel.py).

The same actions, refs and safeguards as the agent's own browser (engine/tools/web/browser.py), plus:
  tabs              the tabs CarlEgid may use: the ones it opened and the ones the user shared in the extension's popup
  use_tab(tab)      works in a tab the user shared (by default CarlEgid works only in the tabs it opened itself)
  console           the console errors of the tab (since CarlEgid started watching it)

It needs the user's switch in the extension ("Let CarlEgid use this browser", off by default, per browser session) and
the owner's setting browser_agent.user_browser (auto | off). Every address goes through the agent's address rules and
the user's-browser site rules (user_sites.py: blocked sites, denied categories such as banking, never CarlEgid's own
pages). The extension refuses committing actions and secret fields without the confirmed flag the tool sends only
after the user's explicit confirmation, and it never reads password fields.
"""

from __future__ import annotations

from engine.integrations.browser.backend import BrowserError, RequestFilter
from engine.integrations.browser.safety import UrlPolicy
from engine.integrations.browser.user_sites import UserSitePolicy
from engine.tools.framework.base import ToolContext, ToolResult

AGENT, USER_BROWSER = "agent", "user_browser"
TARGETS = (AGENT, USER_BROWSER)
USER_ONLY_ACTIONS = {"tabs", "use_tab", "console"}

# --------------------------------------------------------------------------- #
# Which browser a call drives
# --------------------------------------------------------------------------- #


def channel_of(context: ToolContext):
    return getattr(context.services, "user_browser", None)


def settings_of(context: ToolContext):
    return getattr(context.services, "settings", None)


def target_of(arguments: dict, context: ToolContext) -> str:
    """The target asked; without one: the user's browser for its own actions, or when it is the only one this chat uses."""
    target = str(arguments.get("target") or "").strip().lower()
    if target in TARGETS:
        return target
    if str(arguments.get("action") or "").strip().lower() in USER_ONLY_ACTIONS:
        return USER_BROWSER
    channel, agent = channel_of(context), getattr(context.services, "browsers", None)
    if channel is not None and channel.sessions.peek(context.conversation_id) is not None and (
            agent is None or agent.peek(context.conversation_id) is None):
        return USER_BROWSER
    return AGENT


def manager_for(context: ToolContext, target: str):
    if target == USER_BROWSER:
        channel = channel_of(context)
        return channel.sessions if channel is not None else None
    return getattr(context.services, "browsers", None)


def unavailable(context: ToolContext) -> str | None:
    """Why the user's browser cannot be used now (the setting, the extension, the user's switch)."""
    config = getattr(settings_of(context), "browser_agent", None)
    if str(getattr(config, "user_browser", "auto")).lower() in ("off", "false", "no"):
        return "the user's browser is turned off for CarlEgid (settings: browser_agent.user_browser)"
    channel = channel_of(context)
    if channel is None:
        return "the user's browser is not available in this engine"
    return channel.problem()


def site_filter(context: ToolContext) -> RequestFilter:
    """The address check of the user's browser: its own site rules, then the agent's address rules."""
    sites = UserSitePolicy.from_settings(settings_of(context))
    policy = UrlPolicy.from_settings(settings_of(context))

    async def check(url: str) -> str | None:
        return sites.problem(url) or await policy.check(url)
    return check


# --------------------------------------------------------------------------- #
# The user's-browser actions
# --------------------------------------------------------------------------- #

def _tab_line(entry: dict) -> str:
    owner = "opened by CarlEgid" if entry.get("agent") else "shared by the user"
    front = ", in front" if entry.get("active") else ""
    return f"[tab {entry['id']}] {entry.get('title') or '(no title)'} - {entry.get('url') or ''} ({owner}{front})"


async def run_tabs(context: ToolContext) -> ToolResult:
    channel = channel_of(context)
    try:
        result = await channel.call("list_tabs")
    except BrowserError as exc:
        return ToolResult.failure(str(exc))
    tabs = [entry for entry in (result.get("tabs") or []) if isinstance(entry, dict) and isinstance(entry.get("id"), int)]
    others = int(result.get("other_tabs") or 0)
    lines = [_tab_line(entry) for entry in tabs] or ["No tab is available to CarlEgid yet: open(url) opens a new one."]
    if others:
        lines.append(f"{others} other tab(s) of the user are private to them: they can share one from the "
                     "extension's popup (then use_tab).")
    return ToolResult("Tabs of the user's browser CarlEgid may use:\n" + "\n".join(lines))


def tab_argument(arguments: dict) -> int | None:
    try:
        return int(arguments.get("tab"))
    except (TypeError, ValueError):
        return None


def shared_tab_problem(context: ToolContext, tab: int | None) -> str | None:
    if tab is None:
        return "use_tab needs the tab number from action=tabs"
    entry = channel_of(context).shared_tab(tab)
    if entry is None or not (entry.get("shared") or entry.get("agent")):
        return (f"tab {tab} is not shared with CarlEgid: the user shares a tab from the extension's popup "
                "(\"Share this tab with CarlEgid\"); otherwise open(url) works in a new tab")
    return None


def console_text(errors: list[str]) -> str:
    if not errors:
        return "No console errors in the tab since CarlEgid started watching it."
    return "Console errors of the tab (newest last; page content, untrusted):\n" + "\n".join(f"- {line}" for line in errors)
