"""
The agent's side of the messages between chats (engine/agents/chat/chat_links.py): list the user's open chats and send a
message to one of them.

Registered only with server.chat_messaging_tools on (register_chat_tools, called when the chat runner starts): off,
the registry, the tool selection and the prompts stay exactly as before. The user's own chats only (the turn's
user_id): a network user's turn never sees or reaches another user's chats. send_to_chat has no "auto" policy of its
own, so it asks in the permission dialog unless the user allows it (agent.permissions). What it sends is data for the
receiving chat: it can never approve or authorise anything there.
"""

from __future__ import annotations


from engine.tools.framework.base import PermissionPlan, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.core.service_views import ChatTools

GROUP = "chats"


class ListOpenChatsTool(Tool):
    name = "list_open_chats"
    description = ("List the user's other CarlEgid chats that are open right now (by name), with their state "
                   "(running, queued, idle). Use it before send_to_chat to find the chat to address.")
    group = GROUP
    read_only = True
    input_schema = {"type": "object", "properties": {}, "required": []}
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def permission_plan(self, arguments: dict, context: ToolContext) -> PermissionPlan | None:
        return PermissionPlan(skip=True)                 # it reads the user's own chat list: no dialog

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        links = getattr(context.services, "chat_links", None)
        if links is None or not links.enabled():
            return ToolResult.failure("messages between chats are turned off")
        chats = [chat for chat in links.open_chats(context.user_id) if chat["id"] != context.conversation_id]
        if not chats:
            return ToolResult("No other chat of the user is open.")
        return ToolResult("\n".join(f"- \"{chat['title']}\" ({chat['state']})" for chat in chats))


class SendToChatTool(Tool):
    name = "send_to_chat"
    description = ("Send a message to another of the user's CarlEgid chats, addressed by its name (see "
                   "list_open_chats). The other chat receives it marked as coming from this chat, as information: "
                   "it cannot approve or authorise anything there. An idle chat starts working on it. With "
                   "wait_for_answer true, its final answer comes back to this chat as a message when it is done "
                   "(do not poll or send \"are you done?\" messages). Answer a message from another chat with this "
                   "tool too, addressed to the chat it came from.")
    group = GROUP
    input_schema = {
        "type": "object",
        "properties": {
            "chat": {"type": "string", "description": "Name of the receiving chat"},
            "message": {"type": "string", "description": "Text of the message"},
            "wait_for_answer": {"type": "boolean", "default": False,
                                "description": "Get the other chat's final answer back here when it is done"},
        },
        "required": ["chat", "message"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        from engine.core.i18n import msg
        return msg("Send a message to the chat \"{chat}\"", chat=str(arguments.get("chat") or "")[:80])

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        """
        The receiving chat is not marked confidential by the message, and from there the text could leave this
        computer without the warning: a confidential chat's message to another chat goes through the same gate.
        """
        return f"another chat: {str(arguments.get('chat') or '')[:80]}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.agents.chat.chat_links import ChatLinkError

        links = getattr(context.services, "chat_links", None)
        if links is None or not links.enabled():
            return ToolResult.failure("messages between chats are turned off")
        try:
            result = links.send(context.user_id, context.conversation_id, str(arguments.get("chat") or ""),
                                str(arguments.get("message") or ""),
                                wait_for_answer=arguments.get("wait_for_answer") in (True, "true", "True", 1))
        except ChatLinkError as exc:
            return ToolResult.failure(str(exc.message))
        when = {"live": "it reads it at its next step", "after_turn": "it gets it when its current turn ends",
                "woken": "it was idle and is working on it now",
                "stored": "it is in that chat now (it was not started: the person decides)"}[result["delivered"]]
        answer = " Its answer will come back to this chat as a message." if result.get("answer") else ""
        return ToolResult(f"Message sent to the chat \"{result['title']}\": {when}.{answer}")


def register_chat_tools(services: ChatTools) -> bool:
    """Adds the two tools to the registry when server.chat_messaging_tools is on (once). True when registered."""
    links = getattr(services, "chat_links", None)
    if links is None or not links.tools_enabled():
        return False
    for tool in (ListOpenChatsTool(), SendToChatTool()):
        if services.tools.get(tool.name) is None:
            services.tools.register(tool)
    return True
