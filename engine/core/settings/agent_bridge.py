"""Settings of the chat bridge (engine/integrations/agent_bridge): CarlEgid reads and answers the chats of Claude
Code and Codex on this computer, on the owner's request."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AgentBridgeSettings:
    """
    external_chats (read) and external_chat_send (ask / relay). On: the two tools are registered, offered only when a
    request names Claude or Codex (keyword-only: no schema tokens otherwise). Every message sent shows its dialog,
    with the exact text, every time.
    """
    enabled: bool = True
    claude_home: str = "~/.claude"             # Claude Code's folder: projects/<folder>/<session>.jsonl, sessions/<pid>.json
    codex_home: str = "~/.codex"               # Codex's folder: sessions/YYYY/MM/DD/rollout-*.jsonl, session_index.jsonl
    # agent -> program path ("" / missing = found on the PATH, ~/.npm-global/bin, ~/.local/bin; Codex also inside the
    # newest VS Code extension openai.chatgpt-*)
    binaries: dict[str, str] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)   # agent -> model of a message sent ("" = the chat's own)
    read_messages: int = 12                    # messages a read returns when the call gives no number
    max_read_chars: int = 40000                # a read is cut here (the newest messages are kept)
    max_message_chars: int = 8000              # one message read is cut here
    max_send_chars: int = 20000                # a message longer than this is refused
    allow_edits: bool = False                  # False: the agent answers read-only (Claude: Read/Grep/Glob only;
    #                                            Codex: read-only sandbox). True: it may also edit files of the chat's
    #                                            folder (never run commands with Claude; Codex's workspace-write sandbox)
    timeout_s: int = 900                       # one answer is stopped after this many seconds
    max_sends_per_hour: int = 20               # messages sent to one chat in any hour, at most
    max_relay_streak: int = 6                  # bridge messages in a row in one chat, without the owner typing there
