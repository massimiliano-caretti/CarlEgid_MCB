"""
The chat bridge: CarlEgid reads the chats of Claude Code and Codex on this computer and, on the owner's request,
sends a message into one of them (or relays what one agent says to the other) through their official command-line
programs. Tools: engine/tools/orchestration/external_chats.py. Settings: `agent_bridge`
(engine/core/settings/agent_bridge.py). Guide: docs/AGENT_BRIDGE.md.

  transcripts.py   reading JSONL files from their end (a chat of 600 MB costs the few KB read), secret masking
  claude_chats.py  Claude Code: ~/.claude/projects/<folder>/<session>.jsonl, the open sessions of ~/.claude/sessions
  codex_chats.py   Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*-<id>.jsonl, names of ~/.codex/session_index.jsonl,
                   the open threads (their writer lock held, read from /proc/locks: nothing is locked by CarlEgid)
  chats.py         one listing of both, a chat found by name or id, the last messages as text
  send.py          one message through `claude -p --resume` / `codex exec resume` (or fork / new), read-only unless
                   agent_bridge.allow_edits, a minimal environment, a timeout, live progress, the guards and the log

Never: a chat open in a window is written into (its window would not see the message and the conversation would
split: fork it instead), a message goes without its dialog, a transcript file is changed by CarlEgid.
"""
