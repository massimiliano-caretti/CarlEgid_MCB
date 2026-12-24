# CarlEgid for VS Code

Connects VS Code to the local assistant CarlEgid. Plain JavaScript, no build step, no dependencies; it talks only
to the engine's address (`carlegid.engineUrl`, default `auto`: `https://127.0.0.1:8780`, then `http://`).

## Connection and sign-in (0.17.0)

- **HTTPS.** CarlEgid serves HTTPS with a certificate signed by its own local authority
  (`docs/LOCAL_CERTIFICATE.md`). The extension pins that authority the first time it connects from this computer
  (its public certificate, read from `/api/tls/authority.crt` over 127.0.0.1 only) and from then on verifies every
  connection with it; a remote address is always verified (system authorities plus the pinned one), never trusted
  blindly. `carlegid.caFile` gives a PEM file to trust instead (no pinning).
- **Sign in.** Every chat belongs to its account: run **CarlEgid: Sign in** (asked by itself when you have no
  session, or when the engine answers 401). Username, password and, for two-step accounts, the authenticator code.
  The session token stays in VS Code's secret storage only (never in settings or logs); **CarlEgid: Sign out**
  closes it. The status bar shows who is signed in.
- **Version.** The status bar and the chat panel's header show CarlEgid's version as the engine says it
  (`GET /api/version`, e.g. `G:001.0001`). The extension knows the version it was built against
  (`lib/carlegid_version.js`, written from `config/VERSION` by `scripts/dev/bump_version.py`); when the engine is
  newer it warns once: run `scripts/install/install_vscode_extension.sh` again. An engine
  without `/api/version` shows nothing.

## Install / update

```bash
scripts/install/install_vscode_extension.sh          # copies the extension into ~/.vscode/extensions
scripts/install/install_vscode_extension.sh --remove # removes it
```

Then in VS Code: `Ctrl+Shift+P` → **Developer: Reload Window**. Run the script again after updating CarlEgid
(then reload the window again).

## What it does

| Feature | Where |
| --- | --- |
| **Chat panel**, laid out like the chat of an agentic IDE: header with the chat's title on the left and bookmarks, past chats (clock), more actions and new chat on the right; input box row: `+` (attach), `/` (commands), the context ring, the model chip (model and effort; a click lists both), then CarlEgid's extras (`@`, checks, the file it sees) on the left, the mode (Ask / Plan) and the square send / stop button on the right; times on their own line above questions and answers; one continuous line on the left of a turn with the steps' dots; **/** in its square opens every command); the **model button** shows the model's name cut to 12 characters and opens the list of the installed models with their full names (also `/model`); a line with the model's name marks every change of model, yours or the router's, and the activity line names the model being loaded; every message and step shows its time on the right as it arrives (stored chats: the saved time); right click: Copy / Select all in the conversation, Cut / Copy / Paste / Select all in the box; a copy button on questions and answers; drag and drop on the box: files of the computer are attached, files of VS Code's explorer become `@file`, dragged text is inserted (VS Code may ask to hold Shift while dropping on a webview); a command opened shows bordered **IN** (near-black) / **OUT** (grey) boxes that scroll inside (click IN or OUT: the whole text in a tab); header with the chat title, **bookmarks** (a bookmarked chat is a pinned chat, as in the web interface), **past chats** (searchable) and **new chat**; the **reasoning streams live** and folds into "Thought for N s" when the answer starts; answers with tables, quotes, links, `file:line` paths that open the file, code blocks with **Copy** and **Open in editor** (the editor is VS Code's canvas); a small **microphone** at the top right of the box dictates (recorded with `arecord`, `ffmpeg` or `sox` already on the computer, transcribed by CarlEgid's speech-to-text; never installed by CarlEgid); the conversation and the box sit in one column at most 800 px wide, centred; the box starts at one line and grows with the text up to 200 px, then scrolls; a thin green border when it is selected; a line separates it from its controls, the square button sends (arrow) or stops (inner square); a small ring next to it closes in green as the context in use fills up (the numbers on hover); your messages in boxes, every step on a column of dots streaming in order (text, reasoning, tools: green done, red failed, blinking running); tool rows are clickable also while CarlEgid works and open a tab beside the chat, like an agentic IDE: **Read** opens the file at the line, **Update / Write** a diff tab of that call (now ↔ proposed while it runs, before ↔ after once applied, else the turn's review diff), **Bash / Test / Search** the full output (edits with their diff unfolded, output folded), the reasoning folded; every tool step is one row of a **work log**, as in the web chat: what it does (`● Run the tests in tests/test_calc.py`), a badge (**Tests failed**, **28 tests passed**, **Exit code 2**), the output's lines and its duration (ticking while it runs), the error line of a failed step; its IN / OUT detail is built only when it is opened; three or more reading or searching steps in a row fold into one row (`Read 4 files · 2 searches`); **Expand all / Collapse all** beside the copy button of an answer with two or more steps; at the bottom the permission prompt (keys 1-9, Allow first) and the input box with the mode chip (**Ask before edits** / **Plan mode**, Shift+Tab), `@` context, `/` commands (`/new`, `/history`, `/plan`, `/changes`, `/review`, `/run`, `/browser`, `/stop`), model, effort, checks, send / stop (Esc), ArrowUp recalls your last message, files dropped on the box become `@file` mentions, copy button on every answer; streaming answer, live activity line (`✻ Pondering… (34 s · ↓ 1.2k tokens · 900 thinking)`: the tokens spent thinking, one playful word per answer while it thinks), plan cards (Approve and run / Edit plan / Discard), verification and delivery cards, permission requests (every decision is your click; destructive actions only "Yes, do it" / "No"), model / effort / verification level / "Plan first" for the next task, Stop | the **CarlEgid shield button** at the top right of the editor (next to the other extensions' buttons; opens the chat as a tab beside the code), `Ctrl+Alt+Shift+E`, **CarlEgid: Open the chat panel**, the status bar item |
| **Review of the changes**: the files of the latest turn with their hunks; the diff editor (before ↔ now); Accept / Reject per hunk (view buttons or the CodeLens above each hunk in the editor), per file, all; **Undo the whole turn**. Rejecting a hunk restores that part of the original from the turn's restore point, and CarlEgid is told at its next turn | CarlEgid icon in the activity bar → **Changes** |
| **Code actions**: "Ask CarlEgid to fix this" on a problem; Explain / Refactor / Write tests / Find bugs on a selection (the selection, the file and its diagnostics go with the request) | lightbulb, editor context menu → CarlEgid |
| **Problems found by the verification** (static checks, security gate, reviewer findings, surviving mutants, uncovered changed lines) | Problems panel, source "CarlEgid" (replaced at the end of every turn; **CarlEgid: Clear problems**) |
| **Test evidence**: the tests CarlEgid ran in the latest turn with their last result and flags (regression, pre-existing failure, red/green proven, flaky); **Run with CarlEgid** asks CarlEgid to run them | Testing view |
| **Plan view**: current phase, the plan with its steps and status, the todo list and the requirements checklist | CarlEgid icon → **Plan** |
| **Status bar**: phase, elapsed time, tokens, context gauge (amber > 80 %, red > 95 %), changes waiting for review | right side; click opens the panel |
| **Commands**: Ask (`Ctrl+Alt+E`), New chat, Run verification on this workspace, Open the Run page, Open the chat in the browser | Command Palette, category CarlEgid |
| **CarlEgid's companion window** (owner only): his face (left of an answer, and the round button before Send) opens his animated photograph in ONE small window of its own. On Linux with an X server (XWayland included) it is a Chromium-family app window in a browser process of its own, drawn through X11 and kept over every other window (`lib/keep_on_top.py`, python3 standard library; clicked again, the same window comes forward); elsewhere an app window of a Chromium browser (`carlegid.companionBrowser` names one), whose float button keeps him on top. While it is open his answers here are read aloud with his voice, his lips and face following them; its speaker button turns the voice off (lips only); its microphone sends what you say as a message of this workspace's CarlEgid chat; closed, nothing is relayed | his face in the chat, **CarlEgid: Open CarlEgid's companion window** |
| **Editor context**: active file, selection, visible lines, errors, open files, shared with the engine when they change | setting `carlegid.shareContext` |
| **Inline tab completion** (ghost text, `Tab` accepts): fill-in-the-middle with the smallest installed model that supports it (Ollama capability `insert`, e.g. `qwen2.5-coder:1.5b`), debounced, cancelled at the next keystroke, last completions cached; paused when loading that model would evict the model CarlEgid is using (the loaded model completes itself when it supports FIM), while a turn runs on it, or while the GPU generates images. Owner's computer only | status bar item `Tab` (click = on / off), **CarlEgid: Toggle inline completion** |
| **Jump to the next edit** (off by default, `carlegid.completion.nextEdit`): after a function signature changes, the callers that no longer fit (found by the engine with the coding agent's signature watch, compared with the last commit; the open file read from its unsaved text, test files skipped) become the next places to update. A keystroke only restarts an idle timer: the engine is asked after a pause, the next keystroke aborts the request, a result is kept per document version and asked again when a caller's file changes or is saved; the inline completion never waits for it | status bar item `→ n` beside `Tab` (click = jump), **CarlEgid: Jump to the next place to update** (`Ctrl+Alt+J` while places are known) |
| **`@` mentions** in the chat input: `@file:path`, `@folder:path`, `@symbol:name`, `@problems`, `@terminal` (output of the latest command with shell integration, otherwise the terminal selection), `@git-diff`. Typing `@` opens a completion list (↑ ↓, Enter / Tab, Esc); the mentions are resolved when the message is sent and attached as context blocks (at most 8, 8 000 characters each, 24 000 in all) that CarlEgid sees with the message in every later turn | chat panel |
| **Live diffs while CarlEgid writes**: as soon as an edit is streamed (before it is applied, also while its permission is asked) the open editor shows the replaced lines struck through and the new lines as ghost text (whole change in the hover); **Open live diff** shows now ↔ being written, updated live. When the tool has written the file the review takes over: per-hunk Accept / Reject and a diff editor whose right side is the real file, editable before accepting | CodeLens in the editor, setting `carlegid.liveDiff` |
| **Plan → act**: "Plan first" follows the chat (also when changed in the web interface); in plan mode CarlEgid explores read-only and answers with a plan card (Approve and run / Edit plan / Discard, also in a notification when the panel is hidden); approving runs the plan as a normal turn | toolbar "Plan first", **CarlEgid: Toggle plan mode**, status bar `Plan` |

Each workspace has its own CarlEgid chat (the project folder is opened as its code folder); **New chat** starts
another one.

## Settings

`carlegid.engineUrl` and `carlegid.interfaceUrl` (`auto`, or an address), `carlegid.caFile`, `carlegid.companionBrowser` (empty = found automatically), `carlegid.model` (default `qwen3.5:9b`, sent with every turn; `auto` = CarlEgid chooses), `carlegid.effort`
(`auto`, `fast`, `normal`, `deep`, `heavy`), `carlegid.shareContext`, `carlegid.completion.enabled`,
`carlegid.completion.debounceMs` (150), `carlegid.completion.relatedChars` (characters of other visible files of the
same language sent with a completion request, 1200), `carlegid.completion.nextEdit` (off), `carlegid.liveDiff` (`inline`, `diffEditor`, `off`),
`carlegid.editorTitleButton` (the shield button in the editor title bar, on by default), `carlegid.playfulWords` (one
playful word per answer in the activity line while CarlEgid thinks, on by default).

The completion model and its limits are engine settings (`config/settings.yaml`, section `editor_completion`):
`model: auto` (or a model name), `use_resident`, `max_tokens`, `max_lines`, `prefix_chars`, `suffix_chars`,
`timeout_s`... With no FIM-capable model installed the status bar says so; install a small one, for example
`ollama pull qwen2.5-coder:1.5b` (CarlEgid never downloads models by itself).

## Compatibility

New features are detected with `GET /api/editor/capabilities`. With an older engine the chat panel works as before,
the Changes view offers only "Undo" of the restore points, and problems / test results are read from the
verification card of the chat.

## Engine endpoints (engine/api/routes/files/editor.py)

- `GET /api/editor/changes/{chat}[?checkpoint=n]` files of the turn with original, current text and hunks
- `POST /api/editor/changes/{chat}/accept` `{path?, hunk_ids?, checkpoint?}`
- `POST /api/editor/changes/{chat}/reject` `{path?, hunk_id? | hunk?, checkpoint?, reason?}` (no path: every file)
- `POST /api/editor/changes/{chat}/undo` `{checkpoint}`
- `GET /api/editor/notes/{chat}` notes waiting for the next turn of the agent
- `GET /api/editor/diagnostics/{chat}`, `GET /api/editor/evidence/{chat}[?run_id=]`
- `POST /api/editor/complete` `{prefix, suffix, language?, path?, related?: [{path, text}], multiline?}` →
  `{completion, model, reason, cached, elapsed_ms}` (owner only; a request whose client went away is cancelled)
- `GET /api/editor/complete/status` → `{available, model, reason, candidates}`
- `POST /api/editor/next-edit` `{root, path, text, before?, limit?}` → `{changes: [{symbol, line, description}],
  targets: [{path, rel, line, text, certain, symbol}], baseline, elapsed_ms}` (owner only; `baseline`: `editor`,
  `commit`, `disk` or `none`)
- `@` mentions travel with `POST /api/chat` as `cards: [{kind: "context", mention, label, text}]`

## Languages

English source. Texts of the manifest: `package.nls.<language>.json`; texts shown at run time: `l10n/<language>.json`
(it, de, es, fr, pt, ru, ja, zh), chosen from VS Code's display language.

## Development

```bash
node --test integrations/vscode-carlegid/test/*.test.js   # pure logic + the extension under a fake "vscode"
python -m pytest tests/unit/integrations/test_vscode_extension.py           # engine endpoints, multi-turn chat, node suite
```
