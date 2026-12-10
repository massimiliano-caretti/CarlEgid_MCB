# The web interface (optional)

**The idea.** The interface is a separate application: a static web page (`interface/`) served by a small standard
library server (`interface/serve_interface.py`, port 8781) that imports no engine code. The page talks to the engine
only over HTTP and server-sent events, like any other client. You can run CarlEgid without it; it is the most
convenient way to see what the agent does, approve its actions and use the pages for training, models and media.

## Minimal example

```bash
scripts/launch/start_carlegid.sh       # engine + interface; the browser opens http://127.0.0.1:8781
carlegid open                          # the same, in an app window (Chrome / Chromium / Edge when present)
```

The interface can also be installed from the browser as an app (PWA), or added to the applications menu with
`scripts/install/install_desktop.sh`.

## What is where

| Place | What it does |
|---|---|
| Chat | the conversation; tool steps open to show their input and output; code blocks open in a canvas; permission requests appear as dialogs |
| "/" command menu | `/help` lists them: `/new`, `/plan`, `/model`, `/effort`, `/documents`, `/memory`, `/export`, `/rewind`, `/context`, `/review` (the owner's uncommitted changes reviewed), `/doctor`... |
| Projects | a code folder bound to a chat: paths, searches and tests run there; every turn is a restore point |
| Library (`/library`) | custom agents, saved prompts with `{{variables}}`, recipes |
| Agents-L (next to the model) | the agents CarlEgid runs: the count opens the chat's agents map (every sub-agent, its prompt, tool calls and transcript); the list ends with the agents board |
| Agents board (`/board`, `#/board`, Agents-L list) | every session running in your chats as a live card: state, current step, time, tokens, lines changed, sub-agents, batch item (and the owner's `carlegid batch` bars). Open goes to the chat, Stop is the chat's own Stop, Approve… opens the chat's own permission dialog with all its choices; it refreshes every few seconds only while open |
| More > Training and models | Training, Model Arena, Model Hub, Synthetic data (owner only) |
| More > Media | Media studio: speak, clone a voice with consent, music, transcribe, separate a song into vocals / parts (models' licence unclear: personal use), translate, video |
| More > System | Live metrics (speed, latency, requests, cache and drafting, GPU and engines, live), API monitor, Cache cleanup, Command palette (Ctrl+P / Cmd+P) |
| Settings | models, permissions, connectors, integrations and API keys, users and network, appearance, Health |

Languages of the interface: English, Italian, French, Spanish, German, Portuguese, Russian, Chinese, Japanese, Korean,
Dutch, Polish, Swedish, Greek, Romanian, Czech, Hungarian and Ukrainian (`interface/i18n/`), chosen in Settings.

## Several users on the local network

Off by default. With `server.lan_access: true` other devices of the local network open
`https://<computer-address>:8781`: an account is required, the agent has no access to the computer for them (only
the files of their chats and public websites), requests from the Internet are refused. Details: Settings > Users and
network, [docs/LOCAL_CERTIFICATE.md](../LOCAL_CERTIFICATE.md).

## Reference

- Shortcuts: Ctrl+Shift+O new chat, Esc stop, Ctrl+Shift+C copy the last answer, Ctrl+K / Cmd+K chat archive; every
  shortcut can be changed in Settings > Interface.
- Export of a chat: Markdown, JSON, self-contained HTML, JSONL, PDF (the chat's menu > Export..., or `/export`).
- Screenshots of the interface: [docs/assets/readme/screens/](../assets/readme/screens/).
