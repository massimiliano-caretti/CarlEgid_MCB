"""
The browser tool on the user's own browser (target user_browser) through a fake extension (tests/support/fakes/
user_browser_extension.py) that long-polls the real UserBrowserChannel: the user's switch, the tabs CarlEgid opened or
the user shared, the permission step of the agent loop with the real PermissionManager, the explicit confirmation
before submitting / sending / buying / logging in (the confirmed flag reaches the extension only after it), secrets,
the site rules (banking denied by default, never CarlEgid's own pages) and network users.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations.browser.safety import UrlPolicy
from engine.integrations.browser.user_channel import NOT_CONNECTED, UserBrowserChannel
from engine.integrations.browser.user_sites import UserSitePolicy
from engine.security.permissions.permission_manager import ALLOW_ONCE, ALLOW_SCOPE, CONFIRM_DESTRUCTIVE, DENY
from engine.tools.framework.base import ToolContext
from tests.support.fakes.user_browser_extension import FakeExtension

SHOP = "https://shop.example.com/"
USER = {"target": "user_browser"}


@pytest.fixture(autouse=True)
def offline_dns(monkeypatch):
    async def addresses(self, host, port):
        return ["93.184.216.34"]
    monkeypatch.setattr(UrlPolicy, "_addresses", addresses)


class Harness:
    """The real permission step of the agent loop (ToolExecutionMixin) around the browser tool, the fake extension."""

    def __init__(self, services, answer=lambda event: ALLOW_ONCE, user_text="", enabled=True, **context_options):
        from engine.agents.loop.tools import ToolExecutionMixin

        self.events: list = []
        self.answer = answer
        services.user_browser = UserBrowserChannel()
        self.extension = FakeExtension(services.user_browser, enabled=enabled)
        self.conversation_id = services.conversations.create_conversation()["id"]
        if user_text:
            services.conversations.add_message(self.conversation_id, "user", user_text)

        async def emit(event):
            self.events.append(event)
            if event.type == "permission_request":
                services.permissions.resolve(event.data["request_id"], self.answer(event))

        self.context = ToolContext(conversation_id=self.conversation_id, model_name="m", services=services, emit=emit,
                                   **context_options)

        class Loop(ToolExecutionMixin):
            pass

        loop = Loop()
        loop._services, loop._ctx = services, self.context
        loop._tools, loop._hidden_tools = {"browser": services.tools.get("browser")}, {}
        loop.completed_actions, loop.unknown_outcome_actions, loop.task_recorder = set(), set(), None
        self.loop, self.services = loop, services

    def call(self, **arguments):
        self.events.clear()

        async def run():
            async with self.extension.running():
                result, _ = await self.loop._run_tool_safely({"id": "c1", "name": "browser", "arguments": arguments})
                return result
        return asyncio.run(run())

    @property
    def requests(self):
        return [e for e in self.events if e.type == "permission_request"]

    def sent(self, name):
        return [c for c in self.extension.commands if c["command"] == name]


@pytest.fixture()
def harness(services):
    return lambda **options: Harness(services, **options)


# --------------------------------------------------------------------------- #
# The user's switch, the tabs
# --------------------------------------------------------------------------- #

def test_switched_off_or_not_connected_nothing_reaches_the_browser(harness):
    h = harness(enabled=False)
    result = h.call(action="open", url=SHOP, **USER)
    assert not result.ok and "switched on" in result.output and h.extension.commands == []
    assert not h.requests                                   # refused before any dialog is worth showing
    channel = UserBrowserChannel(clock=lambda: 1000.0)
    assert channel.problem() == NOT_CONNECTED
    channel.report(True, [])
    assert channel.problem() is None
    later = UserBrowserChannel(clock=iter([0.0, 100.0]).__next__)
    later.report(True, [])
    assert later.problem() == NOT_CONNECTED                 # no poll for too long: not connected any more


def test_switching_off_ends_a_pending_command_at_once(services):
    channel = UserBrowserChannel()

    async def scenario():
        channel.report(True, [])
        pending = asyncio.ensure_future(channel.call("list_tabs"))
        await asyncio.sleep(0)
        channel.report(False)                               # the user clicked Stop
        with pytest.raises(Exception, match="switched off"):
            await pending
        assert await channel.poll(False) == []
    asyncio.run(scenario())


def test_open_works_in_a_new_tab_of_its_own_and_reading_needs_no_dialog(harness):
    h = harness(answer=lambda e: ALLOW_SCOPE)
    result = h.call(action="open", url=SHOP, **USER)
    assert result.ok, result.output
    assert "[e5] button \"Continue\"" in result.output and "asks the user's confirmation" in result.output
    assert [r.data["scope"]["key"] for r in h.requests] == ["site:shop.example.com"]
    assert h.sent("open_tab")[0]["url"] == SHOP and 100 in h.extension.agent_tabs
    # without a target, the chat's only browser is the user's: snapshot, scroll, console ask nothing
    for action in ("snapshot", "scroll", "console"):
        assert h.call(action=action).ok and not h.requests
    assert "TypeError: x is undefined" in h.call(action="console").output
    assert h.sent("snapshot")[-1]["tab"] == 100


def test_tabs_lists_only_what_carlegid_may_use_and_use_tab_needs_the_users_share(harness):
    h = harness(answer=lambda e: ALLOW_ONCE)
    listed = h.call(action="tabs")
    assert listed.ok and "No tab is available" in listed.output and "1 other tab" in listed.output
    assert "mail.example.com" not in listed.output
    refused = h.call(action="use_tab", tab=7, **USER)
    assert not refused.ok and "not shared" in refused.output and not h.sent("attach")
    h.extension.shared.add(7)                               # the user clicked "Share this tab with CarlEgid"
    used = h.call(action="use_tab", tab=7, **USER)
    assert used.ok and "Private mail" in used.output
    assert len(h.requests) == 1 and "Inbox" in h.requests[0].data["summary"]
    assert "[tab 7] Inbox" in h.call(action="tabs").output


def test_user_only_actions_need_the_user_browser_target(harness):
    h = harness()
    result = h.call(action="console", target="agent")
    assert not result.ok and "target=user_browser" in result.output


# --------------------------------------------------------------------------- #
# Confirmations
# --------------------------------------------------------------------------- #

def test_submit_login_send_and_buy_ask_an_explicit_confirmation_first(harness, services):
    decisions = []

    def answer(event):
        decisions.append("confirm" if event.data.get("destructive") else "dialog")
        return DENY if event.data.get("destructive") else ALLOW_SCOPE
    h = harness(answer=answer)
    assert h.call(action="open", url=SHOP, **USER).ok
    services.permissions.set_full_access(h.conversation_id, True)
    for ref in ("e5", "e8", "e6"):                          # log in, post, buy now
        result = h.call(action="click", ref=ref, **USER)
        assert not result.ok and "did NOT confirm" in result.output
    assert not h.sent("click")                              # nothing reached the page
    assert decisions[1:] == ["confirm", "confirm", "confirm"]
    # Enter in a form field is a submit too
    assert not h.call(action="press", ref="e3", text="Enter", **USER).ok and not h.sent("press")
    services.permissions.set_full_access(h.conversation_id, False)


def test_a_confirmed_submit_reaches_the_extension_with_the_confirmed_flag_once(harness):
    h = harness(answer=lambda e: CONFIRM_DESTRUCTIVE if e.data.get("destructive") else ALLOW_SCOPE)
    h.call(action="open", url=SHOP, **USER)
    done = h.call(action="click", ref="e5", **USER)
    assert done.ok and "Your account" in done.output and "The user confirmed" in done.output
    assert h.sent("click")[-1]["confirmed"] is True
    h.call(action="open", url=SHOP, **USER)
    assert h.call(action="click", ref="e2", **USER).ok              # a neutral button: no confirmation
    assert h.sent("click")[-1]["confirmed"] is False


def test_the_extension_refuses_an_unconfirmed_commit_the_engine_did_not_see(harness, monkeypatch):
    from engine.tools.web import browser as browser_tool

    h = harness(answer=lambda e: ALLOW_SCOPE)
    h.call(action="open", url=SHOP, **USER)
    monkeypatch.setattr(browser_tool, "classify_action", lambda *args, **kwargs: None)   # the engine misses it
    result = h.call(action="click", ref="e5", **USER)
    assert not result.ok and "needs the user's confirmation" in result.output
    assert h.extension.tabs[100] == SHOP                    # the page did not move


def test_passwords_are_typed_only_when_given_and_after_their_own_dialog_even_with_full_access(harness, services):
    h = harness(answer=lambda e: ALLOW_SCOPE, user_text="sign me in with password Tr0ub4dor&3")
    h.call(action="open", url=SHOP, **USER)
    services.permissions.set_full_access(h.conversation_id, True)
    refused = h.call(action="type", ref="e4", text="other-secret", **USER)
    assert not refused.ok and "never types passwords" in refused.output and not h.sent("type")
    typed = h.call(action="type", ref="e4", text="Tr0ub4dor&3", **USER)
    assert typed.ok and len(h.requests) == 1 and "Tr0ub4dor&3" not in str(h.requests[0].data)
    assert "scope" not in h.requests[0].data
    assert h.sent("type")[-1]["confirmed"] is True
    snapshot = h.call(action="snapshot").output
    assert "Tr0ub4dor&3" not in snapshot and "Tr0ub4dor&3" not in "".join(h.services.user_browser.sessions.peek(
        h.conversation_id).log)
    services.permissions.set_full_access(h.conversation_id, False)


# --------------------------------------------------------------------------- #
# Sites and users
# --------------------------------------------------------------------------- #

def test_site_rules_banking_denied_by_default_own_pages_never(harness, services):
    h = harness(answer=lambda e: ALLOW_SCOPE)
    for url in ("https://www.mybank.example.com/", "https://www.paypal.com/", "https://127.0.0.1:8771/",
                "http://localhost:8770/api/permissions", "chrome://settings"):
        result = h.call(action="open", url=url, **USER)
        assert not result.ok and "refused" in result.output, url
    assert not h.sent("open_tab")
    config = services.settings.browser_agent
    config.user_browser_allowed_sites = ["mybank.example.com"]
    config.user_browser_blocked_sites = ["shop.example.com"]
    try:
        assert not h.call(action="open", url=SHOP, **USER).ok
        assert UserSitePolicy.from_settings(services.settings).problem("https://mybank.example.com/") is None
        assert UserSitePolicy(allowed=["127.0.0.1"]).problem("https://127.0.0.1/") is not None   # never, even allowed
    finally:
        config.user_browser_allowed_sites, config.user_browser_blocked_sites = [], []


def test_a_tab_that_moves_to_a_denied_site_is_not_read(harness):
    h = harness(answer=lambda e: CONFIRM_DESTRUCTIVE if e.data.get("destructive") else ALLOW_SCOPE)
    h.call(action="open", url=SHOP, **USER)
    moved = h.call(action="click", ref="e6", **USER)          # "Buy now" goes to the bank's payment page
    assert not moved.ok and "refused site" in moved.output and "12,000" not in moved.output
    again = h.call(action="snapshot")
    assert not again.ok and "12,000" not in again.output


def test_network_users_and_chats_without_computer_access_never_get_it(harness, services):
    h = harness(restricted=True)
    assert not h.call(action="open", url=SHOP, **USER).ok and not h.extension.commands
    h = harness(computer_access=False)
    assert not h.call(action="tabs").ok and not h.extension.commands
    services.settings.browser_agent.user_browser = "off"
    try:
        h = harness()
        result = h.call(action="open", url=SHOP, **USER)
        assert not result.ok and "browser_agent.user_browser" in result.output
    finally:
        services.settings.browser_agent.user_browser = "auto"
