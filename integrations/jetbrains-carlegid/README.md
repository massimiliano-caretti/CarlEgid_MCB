# CarlEgid for JetBrains IDEs

Connects PyCharm, IntelliJ IDEA, WebStorm, GoLand, CLion, Rider... (any IDE of the IntelliJ Platform, 2024.2 or
newer) to the local assistant CarlEgid. It uses the **same engine API as the VS Code extension**
(`integrations/vscode-carlegid`) and talks only to the configured engine address (default `http://127.0.0.1:8770`).

Kotlin, IntelliJ Platform Gradle Plugin 2.x, no third-party libraries (the platform's Gson and `java.net.http`).

## Build

Requirements (not installed by CarlEgid: install them yourself):

- **JDK 21** (for example `sudo apt install openjdk-21-jdk`, or the JDK bundled in IntelliJ IDEA);
- **Gradle 8.10 or newer**, only once, to create the Gradle wrapper (`sdk install gradle`, `brew install gradle`,
  or https://gradle.org/install/). Opening the folder in IntelliJ IDEA also works: it imports the Gradle project with
  its own Gradle.

The first build downloads the IntelliJ Platform SDK (about 1 GB, into `~/.gradle`) and the Gradle plugins.

```bash
cd integrations/jetbrains-carlegid
gradle wrapper                 # once: creates ./gradlew (Gradle 8.10.2, see build.gradle.kts)
./gradlew buildPlugin          # -> build/distributions/jetbrains-carlegid-0.1.0.zip
./gradlew verifyPlugin         # optional: JetBrains Plugin Verifier against recent IDEs (downloads them)
./gradlew runIde               # optional: a sandbox IDE with the plugin loaded
```

The IDE used to compile is set in `gradle.properties` (`platformType = IC`, `platformVersion = 2024.2.4`); the
plugin declares `sinceBuild = 242` and no upper bound.

## Install

In the IDE: **Settings → Plugins → ⚙ (gear icon) → Install Plugin from Disk…** → choose
`build/distributions/jetbrains-carlegid-0.1.0.zip` → **Restart IDE**. To update, install the new zip the same way.

CarlEgid must be running (`scripts/launch/start_carlegid.sh`).

## What it does

| Feature | Where |
| --- | --- |
| **Chat**: CarlEgid's web interface in the embedded browser (JCEF) when the IDE supports it and the interface answers; otherwise a built-in chat on the streaming API (`POST /api/chat`): streaming answer, tool steps, live activity line, plan approval ("Plan first" → Approve and run / Discard), model / effort / verification for the next task, Send (Enter) / add to the running task, Stop. "Switch chat view" moves between the two | **CarlEgid** tool window (right) → Chat |
| **Permission requests** of the turns started from the IDE: one card per request with the decisions the engine accepts (destructive actions only "No" / "Yes, do it", asked once more in a dialog); a notification while the tool window is hidden. Nothing is approved automatically; `full_access` is always false | above the chat, notifications |
| **Ask CarlEgid about the selection**: Explain / Refactor / Write tests / Find bugs (selection, file, lines and its problems go with the request, the same prompts as VS Code) | editor context menu → CarlEgid |
| **Fix this problem**: the problems at the caret (inspections, compiler, linters) and the code around them | Alt+Enter → "Ask CarlEgid to fix this", editor context menu |
| **Review of the changes**: the files of the latest turn with their hunks; double click opens the IDE diff viewer (before ↔ now) at the hunk, with Accept file / Reject file in its toolbar; Accept / Reject per **hunk** or per file, Accept all, Reject all, **Undo the whole turn**; a banner above a changed file. Rejecting restores that part of the original from the turn's restore point and the engine tells CarlEgid at its next turn | tool window → Changes, Tools → CarlEgid |
| **Run page** of the latest turn: status, summary, timeline of model calls, tools, patches, tests | Tools → CarlEgid → Open the Run Page, tool window title |
| **Status bar**: phase, elapsed time, tokens, context gauge while CarlEgid works; changes waiting for review; "not reachable" | bottom right; click opens the tool window |
| **Editor context** (active file, selection, visible lines, open files, problems, IDE name) shared with the engine when it changes (debounced) and before every request | setting "Share the editor context" |
| Ask (`Ctrl+Alt+G`), Open CarlEgid (`Ctrl+Alt+Shift+G`), New chat, Verify project, Open the chat in the browser | Tools → CarlEgid |

Each project has its own CarlEgid chat (created by the first question, with the project folder as its code folder);
**New Chat** starts another one.

## Settings (Settings → Tools → CarlEgid)

- **Engine address**: empty = `CARLEGID_ENGINE_URL`, then `engine_url` of `~/.config/carlegid/cli.json` (the CarlEgid
  CLI), then this computer's engine found over `https://127.0.0.1:8770`, then `http://` (HTTPS is verified
  against CarlEgid's local certificate authority, pinned on first use in `~/.config/carlegid/authority.pem`,
  shared with the CLI; see docs/LOCAL_CERTIFICATE.md).
- **Account**: Tools > CarlEgid > Sign In (username, password, the authenticator code when asked): the session
  token is kept in the IDE password safe; every chat belongs to its account.
- **Web interface address**: default the engine's scheme and host on port 8771 (VS Code: `carlegid.interfaceUrl`).
- **Token**: none is needed on the owner's computer — exactly like the VS Code extension, which sends no token: the
  editor routes require the owner, and a request from this computer is the owner. For an engine on another computer
  of the LAN, an admin session token: the one typed here (kept in the IDE password safe, never in a file), else
  `CARLEGID_TOKEN`, else `token` of `~/.config/carlegid/cli.json` (the same places as the CLI). Sent as
  `Authorization: Bearer …`.
- Model (`auto` = CarlEgid chooses), effort, verification level of new tasks; share the editor context; use the web
  interface in the chat; language.
- **Test connection** asks `GET /api/editor/capabilities` with the saved settings.

## Languages

English source in `src/main/resources/messages/CarlEgidBundle.properties`, translations in
`CarlEgidBundle_<it|fr|es|de|pt|ru|zh|ja>.properties` (ASCII with `\uXXXX` escapes). The language is the one chosen
in the settings, or the IDE language pack, or the system language; CarlEgid answers in the same language (the
`language` field of `/api/chat`). Placeholders `{0}`, `{1}` are replaced literally.

## Engine endpoints

The same as the VS Code extension (feature detection with `GET /api/editor/capabilities`, fallback to the restore
points with older engines):

- `POST /api/chat` (SSE stream), `POST /api/chat/{chat}/stop`, `POST /api/chat/{chat}/interject`,
  `POST /api/permissions/{request}`
- `POST /api/conversations`, `GET|PATCH /api/conversations/{chat}`, `GET /api/conversations/{chat}/checkpoints`,
  `POST /api/conversations/{chat}/checkpoints/{id}/restore`, `GET /api/models`, `PATCH /api/plans/{message}/{attachment}`
- `POST /api/editor/context` (with the extra field `editor`: the IDE name), `GET /api/editor/capabilities`,
  `GET /api/editor/changes/{chat}`, `POST /api/editor/changes/{chat}/accept|reject|undo`
- `GET /api/runs/{chat}`, `GET /api/runs/{chat}/run/{id}`, `GET /api/health`

## Checks without building

`tests/test_jetbrains_plugin.py` validates the plugin statically: plugin.xml well-formed and every class it names
declared, every text key present in the 9 bundles with the same placeholders, every endpoint served by the engine,
the action prompts identical to the VS Code extension's, Kotlin brackets balanced and imports resolvable.

## Layout

```
build.gradle.kts, settings.gradle.kts, gradle.properties
src/main/resources/META-INF/plugin.xml           actions, tool window, settings, status bar, intention
src/main/resources/messages/                       texts (9 languages)
src/main/kotlin/dev/carlegid/jetbrains/
  CarlEgidBundle.kt, CarlEgidIcons.kt
  settings/   CarlEgidSettings (+ EngineConfig: address, token), CarlEgidConfigurable
  engine/     EngineClient (HTTP + SSE stream), SseParser, Prompts, Activity
  core/       CarlEgidProject (chat, turns, stop, permissions), CarlEgidListener, PermissionNotifier, CarlEgidStartup
  context/    EditorContextCollector, ContextWatcher, ActionContexts
  actions/    CarlEgidActions (all actions), CarlEgidFixIntention, RunPage
  review/     ReviewService (changes, diff viewer, accept / reject / undo), ReviewModel, ReviewEditorNotification
  toolwindow/ CarlEgidToolWindowFactory, ChatHost (web / Swing), SwingChatPanel, PermissionStrip, ChangesPanel
  status/     CarlEgidStatusWidgetFactory
```
