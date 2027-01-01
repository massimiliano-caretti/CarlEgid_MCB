"""The BlinkLoginTool tool."""

from __future__ import annotations


from engine.domains.everyday.cameras import tool_schemas as s
from engine.domains.everyday.cameras.blink import BlinkError
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.everyday.cameras.tool_helpers import (
    GROUP, _mask_args,
)

from engine.domains.everyday.cameras.tools.common import _blink_ready, _session
from engine.core.service_views import SettingsView


class BlinkLoginTool(DomainTool):
    name = "blink_login"
    group = GROUP
    description = ("Logs in to the Blink cloud (Amazon) through blinkpy: action login uses the account e-mail and "
                   "the password the user saved as secrets (a password in the chat is refused), then action verify "
                   "sends the 2FA code Blink mailed / texted; the login tokens are kept in CarlEgid's secret store. "
                   "Action logout forgets them on this computer. Needs blinkpy (availability: see doctor / capability "
                   "discovery) and the user's OK to go online; the user confirms every call, even with full access. "
                   "Blink's API is unofficial and may break.")
    input_schema = s.BLINK_LOGIN_SCHEMA
    operations = s.BLINK_LOGIN_OPERATIONS
    operation_key = "action"
    annotations = s.BLINK_LOGIN_ANNOTATIONS

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                     # gives CarlEgid access to a security system: always asks (D64)

    def redact_arguments(self, arguments: dict, context: ToolContext) -> dict | None:
        return _mask_args(arguments, ("password", "code"))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.cameras.blink import account_secrets, credentials_help

        session = _session(context)
        action = arguments.get("action")
        services: SettingsView = context.services
        data_dir = services.settings.paths.data_dir
        if arguments.get("password"):
            # a password written by the model comes from the chat: refused, nothing is sent
            return ToolResult.failure("Refused: the Blink password is never taken from the chat. "
                                      + credentials_help(data_dir) + " Tell the user to change the password if "
                                      "they typed it in the chat.")
        if action == "logout":
            session.logout()
            return ToolResult("Blink login forgotten on this computer.")
        email_store, password_store = account_secrets(data_dir)
        email = str(arguments.get("email") or "").strip() or email_store.token().strip()
        password = password_store.token().strip()
        if action != "verify" and not (email and password):
            return ToolResult.failure("Blink credentials not set. " + credentials_help(data_dir))
        refusal = await _blink_ready(context, "log in to the Blink account")
        if refusal:
            return ToolResult.failure(refusal)
        try:
            if action == "verify":
                await session.verify(str(arguments.get("code") or "").strip())
                return ToolResult("Blink is set up.")
            state = await session.login(email, password)
        except BlinkError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult("Blink sent a code by e-mail / SMS: ask the user for it, then call action verify."
                          if state == "2fa" else "Blink is set up.")
