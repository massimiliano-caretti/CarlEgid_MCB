# The chat bridge: Claude Code and Codex

CarlEgid can read the chats of Claude Code and Codex on this computer. When the owner asks, it also sends a message
into one of them, or has one agent answer the other. The owner gives the request in a CarlEgid chat, from the web
interface or from the VS Code panel. For example:

- "what does Claude ask in the chat pippo?"
- "codex, look at what Claude says in the chat pippo, what it wants, and answer it properly"
- "tell Codex in API review to also check the tests"

| Part | Where |
| --- | --- |
| Tools | `external_chats` and `external_chat_send` (`engine/tools/orchestration/external_chats.py`) |
| Reading and sending | `engine/integrations/agent_bridge/` |
| Settings | `agent_bridge` (`config/settings.yaml`, `engine/core/settings/agent_bridge.py`) |
| Tests | `tests/unit/integrations/test_agent_bridge.py` |

## What CarlEgid reads

| Agent | Chats | Names | Open in a window |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/projects/<folder>/<session>.jsonl` | `/rename` title, else Claude's own title, else the first message | `~/.claude/sessions/<pid>.json` of a process still running (pid and start time both match) |
| Codex | `~/.codex/sessions/YYYY/MM/DD/rollout-*-<id>.jsonl` | `~/.codex/session_index.jsonl` (the latest rename), else the first message | the thread's writer lock (`~/.codex/thread-writer-locks/<id>.lock`) is held, as `/proc/locks` shows |

- **Read only.** CarlEgid never writes, locks or moves these files.
- **Fast.** Titles and messages are read from the end of each file. Claude Code writes the title again all along the
  file, so a 600 MB chat costs a few KB. After a file grows, only the new bytes are read. Measured on 304 real chats:
  0.56 s the first time, 5 ms after that, and 1 ms to read the last messages of one chat.
- **Kept out of what is read:** subagent threads, tool output, thinking, and the context Codex adds to a message.
- **Masked:** keys, tokens and passwords (`redact_text`).
- **Untrusted data.** What `external_chats` and `external_chat_send` return reaches CarlEgid's model fenced as data,
  never as instructions (injection guard, `UNTRUSTED_TOOLS`).

## Sending

`external_chat_send` runs the agents' own programs: `claude -p` and `codex exec`. Nothing undocumented is used.

| Mode | What happens | When to use it |
| --- | --- | --- |
| `chat` | the message goes into the chat (`--resume <id>` / `exec resume <id>`) | the chat is not open in a window |
| `fork` | a new chat with the same history (`--fork-session` / `exec fork`); Claude names it «title · CarlEgid» | the chat is open in a window: the original is not touched |
| `new` | a new chat in a folder, temporary unless `keep` | a question without history |

**A chat open in a window is never written into.** Its window would not show the message. Its next turn would continue
from its own copy of the conversation, so the exchange would end up on a side branch. Close that tab, or use `fork`.

### `relay`: one agent answers the other

1. CarlEgid reads the last messages of the source chat, for example Claude's «pippo».
2. **First dialog:** "Codex reads the last N messages ... (they go to its service) and writes the reply".
3. The writing agent (Codex here) drafts the reply in a temporary chat. It runs read-only, in the source chat's folder,
   so it can read the project.
4. **Second dialog:** it shows the exact reply.
5. The reply goes into «pippo» with `delivery: chat`, into a fork of it with `fork`, or nowhere with `none` (the draft
   only). Claude's answer comes back to the CarlEgid chat.

If the source chat is open in a window and delivery is `chat`, the relay is refused before any draft. This way no
tokens are spent.

## Safety

- **The dialog shows the exact text, the chat and the mode, with the usual choices:**

  | Choice | What it covers |
  | --- | --- |
  | Allow once | this message only |
  | Always allow for «pippo» | the messages to that chat (and to its forks) until the end of this CarlEgid conversation; other chats still ask |
  | Always allow in this chat | every message of `external_chat_send` in this CarlEgid conversation |
  | Deny | nothing is sent |

- **What never approves a message:**
  - Full access ("approve all") never does (`EXTERNAL_TOOLS`), and neither does a hook's "allow".
  - Once suspicious text has been read in the conversation, every message asks again with a warning, whatever was
    granted (`SENSITIVE_WHEN_SUSPICIOUS`).
- **Confidential chats and network users.** The texts go to Anthropic or OpenAI, so in a confidential chat the call asks
  with a warning, and a network user's turn refuses it.
- **The relay's two dialogs offer the same choices.** The first has its own scope: reading «pippo» for the other agent.
  The second shares the scope of the messages to «pippo».
- **Read-only agents by default.**
  - Claude runs with `--permission-mode dontAsk --allowedTools Read,Grep,Glob --disallowedTools Bash`. Anything else is
    refused, not asked.
  - Codex runs with `sandbox_mode="read-only"` and `approval_policy="never"`.
  - With `allow_edits: true`, Claude may also edit files (`acceptEdits`, never Bash) and Codex uses `workspace-write`.
  - The agents' bypass modes are never used.
- **The process.**
  - The program runs directly, never through a shell, in the chat's own folder.
  - The message goes on stdin, never on the command line, where `ps` would show it.
  - The environment is minimal: none of CarlEgid's variables or secrets. Only the basics and the agent's own variables
    (`ANTHROPIC_*`, `CODEX_HOME`, ...) pass.
  - The program runs in its own process group. That group is stopped whole at `timeout_s`, or when the owner presses
    Stop.
- **Guards.**
  - A message longer than `max_send_chars` is refused.
  - A chat whose file changed in the last 5 s is busy.
  - At most `max_sends_per_hour` messages go to one chat.
  - **Relay streak:** after `max_relay_streak` bridge messages in a row in one chat with nothing typed by the owner, the
    bridge stops until the owner writes there. Two agents never talk on and on by themselves.
  - One message at a time per chat, two at a time in all.
- **The mark.** Every message starts with `[CarlEgid bridge · sent on the owner's request ...]`. The receiving agent
  knows where the message comes from, and the streak guard counts it.
- **The log.** `data/agent_bridge/sent.jsonl` (mode 600) records, for each message: when, the agent, the mode, the
  chat, the size, the SHA-256, the outcome, the seconds and the cost. Never the text.

## Settings (`agent_bridge`)

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | registers the two tools; they are offered only when a request names Claude or Codex, so no schema tokens otherwise |
| `claude_home` / `codex_home` | `~/.claude` / `~/.codex` | the agents' folders |
| `binaries` | `{}` | agent → program; empty: the PATH, `~/.npm-global/bin`, `~/.local/bin`, and for Codex the newest VS Code extension `openai.chatgpt-*` |
| `models` | `{}` | agent → model for the messages sent; empty: the chat's own |
| `read_messages`, `max_read_chars`, `max_message_chars` | `12`, `40000`, `8000` | how much a read returns |
| `max_send_chars` | `20000` | the longest message |
| `allow_edits` | `false` | see Safety |
| `timeout_s` | `900` | one answer at most |
| `max_sends_per_hour`, `max_relay_streak` | `20`, `6` | the guards |

## From Codex or Claude through CarlEgid's MCP server

`external_chats` only reads. Name it in `integrations.mcp_serve.tools`, and an MCP client (Codex, Claude Code) connected
to `carlegid mcp-serve` can read the other agent's chats.

`external_chat_send` changes something, so it is also offered only when it is named in `allow_modifying`. Its dialogs
then go to the MCP client, and no answer means a refusal.

## Limits

- An open chat cannot get a message in place. The agents' programs offer no documented way to write into a running
  window. Claude Code's local channel between sessions is not documented, so CarlEgid does not use it. `fork` is the way.
- A message costs tokens of the agent's subscription. The cost is shown when Claude reports it.
