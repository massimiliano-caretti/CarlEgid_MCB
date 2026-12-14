# AppliCE and remote use through Telegram: what the leading assistants do, and what CarlEgid should add

Study of 2026-12-14, asked by the owner: which further AppliCE (Applicazione di CarlEgid, the same word in the
plural) are worth shipping as standard, and used by CarlEgid by itself as well as by the user; and how far the
remote interaction through Telegram can improve, from the technical, design, cognitive-ergonomics and feature
points of view. Study only: nothing here is built yet.

## 1. Method

- Sources: the vendors' pages and release notes where found, the official Telegram Bot API changelog and widgets
  page (read in full for 9.0 to 10.5), research papers (arXiv, CHI), and trade press. Many product facts of late 2026
  come from aggregators whose dates disagree; they are marked "secondary" and used only for direction, never as a
  number to beat.
- The baseline is CarlEgid as of G:001.0693: 15 AppliCE kinds plus the 8 approved on 2026-12-14; proactive AppliCE
  on since its trial (9 of 10 long requests made the right kind, 0 of 6 short questions made one); the Telegram
  adapter in engine/integrations/channels/telegram.py.
- Each proposal states the evidence, the expected gain, the cost, and a measurable acceptance rule in the style of
  the trials (pre-registered, a loss keeps it off).
- Fixed limits that shape every proposal: local models (qwen3.5:9b on an 8 GB card), no port opened and nothing
  listening for the Internet, no synthetic persons, strongest disclaimers and the AI mark on generated audio and
  video, the chat bar unchanged.

## 2. What the leading assistants ship (late 2026)

| Product | Interactive outputs | Proactive / remote | What it teaches CarlEgid |
|---|---|---|---|
| Claude | Artifacts in seven creation types: documents, slides, sheets (beta), dashboards renamed Claude Data (GA), Motion animations, whiteboards (beta); artifacts installable as desktop apps; interactive connectors open full third-party apps beside the chat (secondary) | Claude Code Remote Control: the phone drives a local session over an outgoing connection, approve / reject / stop from the phone; "Dispatch" to text Claude | Already matched on kinds; still missing: install a single AppliCE as an app, inspect the sources behind a number, host third-party app UIs (MCP Apps) |
| ChatGPT | Canvas gone; "Intelligent UI" widgets (calculators, forms) inside answers; apps renamed plugins in 2026 (secondary) | Pulse (daily cards) retired and folded into scheduled tasks with an explicit "Allow proactive activity" switch; a background assistant ("dots") reported (secondary) | Proactivity must be opt-in, steerable and action-oriented, otherwise it is withdrawn; small in-answer tools are the most used interactive form |
| Gemini + NotebookLM (Gemini Notebook) | Canvas (web page, infographic, quiz, audio overview, React/HTML); Dynamic View / Visual Layout: an interactive page designed per prompt (generative UI); NotebookLM: mind maps, data tables with CSV/Excel/PPT export, flashcards with progress, quizzes in three formats, audio and cinematic video overviews | Agent mode; scheduled actions | The study set (flashcards with progress, video overview) and the per-prompt interactive answer are the two things CarlEgid lacks |
| Grok | Imagine agent mode: an infinite canvas for images and short clips; Custom Skills for recurring tasks; Projects with automations (secondary) | Grok Build `/goal` autonomous mode, multi-agent workflows | Nothing new in AppliCE; recurring skills match CarlEgid's scheduled tasks. Companions (personas) are out of scope by rule |
| Microsoft Copilot | Pages becoming interactive reports and dashboards; Copilot edits the Page on the canvas, not only through chat; Notebooks becoming Workspaces (secondary) | Actions in Microsoft 365 | Editing the AppliCE in place (CarlEgid already does it through comments and versions) |
| Meta AI | Slides, plans; shopping results on a map (secondary) | Recurring tasks (weekly meal plan, daily briefing), live camera, natural voice with interruptions | Recurring briefings are a mainstream expectation |
| Amazon Alexa+ | Alexa.com web app with sidebar, documents, point-and-click control of reminders, calendar and home | Agentic booking through partners | Point-and-click over typed commands for routine actions |
| Manus, Genspark, Perplexity | Slides, sites, sheets, docs, video editing on a cloud computer; Perplexity strongest on cited research (secondary) | Event-triggered automations | Finished, exportable files matter more than the chat answer |
| OpenClaw (open source) | none of its own | Telegram, WhatsApp, Discord, Slack as remote channels with pairing; a heartbeat file checked on a schedule; native phone apps with "Talk mode" and remote approvals | The closest competitor for remote use: CarlEgid already has pairing and several channels, but no buttons, no streaming, no talk mode |

## 3. What the research says

- **Interactive answers are preferred, with limits.** Google's "Generative UI: LLMs are Effective UI Generators"
  (arXiv 2604.09577) found raters preferred generated interfaces to markdown in 82.8 % to 90.5 % of comparisons and
  to plain text in 95.5 % to 97.0 % (the figures differ between versions of the paper), close behind sites built by
  experts. The quality depends strongly on the model, and generation time was not evaluated. "Generative Interfaces
  for Language Models" (arXiv 2508.19227) found the strongest preference for interactive tasks (80 %), while linear
  text stays effective for math-heavy explanations.
  For CarlEgid: on a 9B model the gain holds only where the model writes data into a prebuilt AppliCE (the lenient
  text formats), and the wait must be designed for: up to 6 minutes per long request in the 2026-12-14 trial.
- **Waiting.** Response time limits of 0.1 s, 1 s and 10 s (Nielsen) and recent work on temporal feedback during
  system-imposed delays (arXiv 2602.04138) show that visible progress with time information improves both perceived
  wait and the downstream task. A phone that shows nothing for minutes is the worst case.
- **Interruptions.** Resumption lag grows with the length of the interruption, and cues about the suspended task
  shorten it. Iqbal and Horvitz (CHI 2007) studied alerts in real work and point to deferring notifications to
  breakpoints. For CarlEgid, notifications to the phone should be few, batched at the end of a task and silent at
  night, and each one should carry the cue needed to resume.
- **Recognition over recall.** This is Nielsen's heuristic: a button the user can see beats a code or command the
  user must remember, especially on a phone.
- **Automation bias on mobile approvals.** Users' own reports on phone approval of coding agents ("nobody reads
  diffs on mobile, you just tap yes") match the literature on rubber-stamping. So an approval's friction should
  follow the risk of the action, not be the same for every action.

## 4. AppliCE: what to add beyond the approved eight

The eight approved on 2026-12-14 (concept map, timeline, form/calculator, kanban board, notebook, project map, audio
summary, animated explanation) already cover most of the gap with Claude, Gemini and NotebookLM. The study adds four
kinds, three improvements to all AppliCE, and one capability.

### 4.1 New kinds

| Proposal | Evidence | When CarlEgid makes it by itself | Cost | Accept when |
|---|---|---|---|---|
| **Study cards** (flashcards with spaced repetition and progress) | NotebookLM and Gemini ship them with progress tracking; the quiz kind exists | Asked to study, memorise or prepare an exam | Low: reuses the quiz parser and storage | the 9B writes valid cards in at least 9 of 10 requests; no quiz request changes kind |
| **Comparison** (options × criteria, editable weights, live ranking) | Interactive tasks are where generative UI wins most (80 %); "which is better" is a frequent request | Asked to compare or choose between options | Low | at least 8 of 10 comparison requests give a correct matrix; none of the short questions makes one |
| **Video explanation** (slides + neutral narration → MP4 with the AI mark) | NotebookLM video overviews; it reuses the approved audio summary and animated explanation | Only when asked for a video | Medium: joins three existing parts | the MP4 carries the AI mark (audio and metadata) in 10 of 10 runs; length within ±20 % of the target |
| **Digest** (a page refreshed by a scheduled task: news, task results, calendar) | ChatGPT moved Pulse into scheduled tasks behind an explicit switch; Meta and Alexa ship recurring briefings | Never by itself: only when the user schedules it (opt-in) | Medium: a scheduled task writes the AppliCE's data | the user keeps it on after a week in the live check |

### 4.2 Improvements to every AppliCE

1. **Answer now, AppliCE later.** For a long request, send a short text answer at once, build the AppliCE in the
   background and announce it with a chip, or with a message on Telegram. This removes the minutes of silence on the
   9B, following the waiting research.
2. **Install as an app.** An AppliCE opens in its own window from the Showcase (a PWA with its own manifest), as
   Claude did in November 2026.
3. **Show the source of a number.** In dashboards and comparisons, clicking a value shows where it came from (file,
   page, query), as Claude Data does.

### 4.3 One capability: MCP Apps

CarlEgid is already an MCP host. Rendering the interactive UI resources that MCP servers can return, in the same
sandbox as the AppliCE (no network unless allowed), would give it the "interactive connectors" of Claude without
inventing new kinds. This is to be checked against the current MCP specification before planning.

### 4.4 Out of scope

- Companions and personas (Grok, Copilot's character): forbidden by the project rules.
- Shopping, booking and payments (ChatGPT, Alexa+, Meta): commercial services, outside the non-commercial stance.
- Maps with online tiles: they need network access from the AppliCE.
- The image and video infinite canvas: Media Studio already covers it.

## 5. Telegram: from a text bridge to a remote control

### 5.1 What CarlEgid does today

- **Connection and pairing:** long polling, so there is no port and no webhook. The owner pairs with a one-time
  code, and only that account in a private chat is ever answered.
- **What the owner can send:** voice notes (speech to text), photos (vision), documents and a location.
- **What CarlEgid sends back:**
  - answers in MarkdownV2, split under 4096 characters;
  - images as photos and other files as documents;
  - a status message edited in place.
- **Commands:** `/new`, `/chats`, `/continue N` and `/mirror`.
- **Agent tasks:** run with `@carlegid` and in plan mode by default. Approvals are typed as "approve / deny CODE".
- **Limits:**
  - 6 messages a minute;
  - a fixed and narrow tool list, with no computer access;
  - confidential chats never pass through the channel.

### 5.2 What Bot API 9.0 to 10.5 now allows

These are all in the official changelog. Each item gives what the API offers, then the proposal for CarlEgid.

1. **Streaming with a Stop button (9.3, 9.5, 10.3).**
   - API: `sendMessageDraft` streams the answer as it is written. `can_stop` and `keep_on_stop` show a Stop
     control, and `Update.stopped_message_generation` arrives when it is pressed.
   - Proposal: stream every answer, and connect Stop to the turn's stop. The phone then shows text within a second
     instead of waiting minutes.
2. **Buttons for approvals (9.4, 10.3, 10.4).**
   - API: inline keyboard buttons have a `style` (colour) and can be `disabled` once used. Ephemeral replies can
     answer a callback.
   - Proposal: "Approve / Deny / Open on the PC" buttons in place of typed codes. The callback data carries a
     one-time nonce, and only the paired user id is accepted.
   - Friction follows risk:
     - reading and safe edits: one tap;
     - commands, deletions or anything outside the project: the button shows the diff or command summary first,
       and the action needs a second confirmation;
     - the highest-risk actions stay on the PC.
3. **One topic per conversation (9.3, 9.4, 10.5).**
   - API: private chats with a bot can have topics; `message_thread_id` works in the send methods, and
     `has_topic_sidebar` shows them in a sidebar.
   - Proposal: each CarlEgid chat becomes a Telegram topic, replacing `/chats` and `/continue N`. Agent tasks get
     their own topic, so their progress never mixes with the conversation.
4. **Rich messages (10.1 to 10.4).**
   - API: tables, expandable quotations, buttons inside the message, voice and audio blocks, document blocks, and a
     streaming variant `sendRichMessageDraft`.
   - Proposal: send task reports and answers as rich messages, with a short summary first and an expandable detail
     (progressive disclosure). Tables then stop breaking in MarkdownV2.
5. **Small AppliCE inside the chat (widgets, 10.4).**
   - API: `sendWidget` carries a self-contained HTML document inline. There is no hosted URL and no network; inline
     CSS and JS are allowed, images are `data:` URLs or SVG.
   - Limits:
     - 32 768 bytes, and 4 096 after zlib;
     - state up to 1 024 bytes;
     - a bubble up to 600 × 600 px;
     - requests to the bot answered within 15 s, at most 5 per 5 s;
     - private chats with the bot only.
   - Proposal: a compiler that turns a small AppliCE into a widget: calculator / form, quiz and study cards,
     checklist / tracker, timeline, a kanban card summary. Bigger AppliCE travel as a PNG or PDF snapshot, with an
     "open on the PC" note.
   - This fits CarlEgid's security model exactly, because it needs nothing hosted and nothing listening. Telegram
     Mini Apps are not proposed: they need a public HTTPS page.
6. **Talk mode.**
   - Proposal: an answer can come back as a voice note (`sendVoice`), using CarlEgid's local speech, a neutral voice
     and the AI mark in the audio, when the owner speaks first or asks for it.
   - OpenClaw ships the same idea as "Talk mode".
7. **Command menu.**
   - API: `setMyCommands` is localised per language.
   - Proposal: the commands are listed in Telegram's menu, which is recognition rather than recall. The suggestion
     chips of the PC chat become quick buttons under an answer.
8. **Reactions as feedback.**
   - Proposal: 👍 / 👎 on an answer feeds the existing thumbs feedback (T52), with no extra message.
9. **Notifications that respect attention.**
   - One message when a task ends: result, time, a link to its topic, and the buttons for what to do next.
   - The end of a task is the natural breakpoint, so CarlEgid waits for it.
   - Quiet hours and a daily digest are both opt-in.
   - A notice in the middle of a task is sent only when it needs the owner, such as an approval.

### 5.3 Technical points

- **Drafts:** they are updated at most once a second, with a final normal message for the history. On an error,
  the bridge falls back to editing the message as today.
- **Widget compiler:**
  - one prebuilt minimal runtime per kind (a few hundred bytes), with only the data from the model added;
  - a size check before sending, and the snapshot instead when the widget is over the limit;
  - tests for the 32 KB and 4 KB limits.
- **Callback security:**
  - the nonce is stored with the pending approval and expires with it (`approval_timeout_s`);
  - a callback from any other user id is ignored silently, as messages are today.
- **API version:** 10.5 moves fields from `User` to `BotFullInfo` (`getMe`). The adapter's `get_me` must be checked
  before anything else.
- **Rate limit:** the limit of 6 messages a minute applies to the owner's messages; streaming and widgets need
  their own budget.

## 6. Priorities

| # | Item | Impact | Cost | Why first |
|---|---|---|---|---|
| 1 | Telegram streaming + Stop | high | low | removes the longest silence; one API method |
| 2 | Telegram approval buttons with risk-based friction | high | low-medium | the main remote-coding action, safer than typed codes |
| 3 | Answer now, AppliCE later | high | medium | the 9B's minutes of silence, on the PC and the phone |
| 4 | Telegram topics per chat | medium-high | medium | replaces three commands; clean task reports |
| 5 | Telegram rich messages for reports | medium | medium | readable reports and tables |
| 6 | AppliCE widgets on Telegram | high, unique | medium-high | no other assistant brings its interactive output into Telegram |
| 7 | Study cards, Comparison | medium | low | frequent requests, reuse existing parts |
| 8 | Talk mode, command menu, reactions | medium | low | ergonomics |
| 9 | Video explanation, Digest | medium | medium | after the approved eight |
| 10 | Install as app, source of a number, MCP Apps | medium | medium-high | after the above |

## 7. How to measure

Every item ships switched off. It is switched on after its trial, using the same rule as the other trials:
- no loss and a gain: the switch goes on;
- a loss: the switch stays off, with its measurement written.

Proposed rules:
- **Streaming:** the first visible text on the phone arrives in under 2 s in 10 of 10 turns. The final message
  matches the PC chat in 10 of 10.
- **Approval buttons:**
  - median time from request to decision is lower than with typed codes;
  - 0 approvals are accepted from a non-paired account in the attack test;
  - every high-risk action asks for its second step.
- **Answer now, AppliCE later:** the first text arrives in under 15 s, and the AppliCE has the right kind at least as
  often as today (9 of 10).
- **Widgets:**
  - every widget of the five kinds is within the limits;
  - the widget renders on Telegram Desktop and on one phone;
  - its state survives a reopening.
- **New kinds:** the rules in section 4.1.

## 8. Sources

Product facts marked "secondary" in the text come from the aggregators below. Check them against the vendor before
quoting a date.

- Telegram Bot API changelog: https://core.telegram.org/bots/api-changelog ; widgets: https://core.telegram.org/bots/widgets
- Generative UI: https://arxiv.org/abs/2604.09577 ; https://research.google/blog/generative-ui-a-rich-custom-visual-interactive-user-experience-for-any-prompt/
- Generative Interfaces for Language Models: https://arxiv.org/abs/2508.19227
- Temporal feedback during delays: https://arxiv.org/abs/2602.04138
- Iqbal and Horvitz, CHI 2007: https://www.erichorvitz.com/CHI_2007_Iqbal_Horvitz.pdf
- Interruption literature review (INTERACT 2023): https://cml.hci.uni-bamberg.de/~gross/publ/interact23_gross_von_kalben_interruption_lit_rev.pdf
- Claude artifacts as desktop apps: https://www.macrumors.com/2026/11/25/claude-install-artifacts-desktop-apps/ ;
  whiteboards, sheets, Claude Data: https://aicoder.com/news/news-20261110-claude-whiteboards-sheets-beta-claude-data-ga-interactive-connectors-full-apps-mcp-apps
- Claude Code Remote Control: https://www.datacamp.com/tutorial/claude-code-remote-control ; https://venturebeat.com/orchestration/anthropic-just-released-a-mobile-version-of-claude-code-called-remote
- ChatGPT release notes: https://help.openai.com/en/articles/6825453-chatgpt-release-notes ; Pulse: https://openai.com/index/introducing-chatgpt-pulse/ , https://help-lb.openai.com/en/articles/12293630-chatgpt-pulse
- Gemini: https://gemini.google/us/release-notes/?hl=en ; https://www.testingcatalog.com/gemini-gets-agent-mode-visual-layout-and-dynamic-view/
- NotebookLM: https://en.wikipedia.org/wiki/NotebookLM ; https://techcrunch.com/2026/06/08/notebooklms-new-update-will-help-you-build-source-repository-from-chat/
- Grok: https://releasebot.io/updates/xai/grok ; https://www.allthings-elon.com/articles/xai-grok-developer-platform-stt-goal-autonomous-2026
- Microsoft Copilot: https://supersimple365.com/whats-new-in-microsoft-365-and-copilot-november-2026/ ; https://techcommunity.microsoft.com/blog/microsoft-copilot-blog/whats-new-in-notebooks--october-2026/4559105
- Meta AI: https://about.fb.com/news/2026/07/meta-ai-muse-spark-doesnt-just-think-it-acts/ ; https://9to5mac.com/2026/05/12/meta-ai-app-enhanced-with-new-features-using-muse-spark-heres-whats-new/
- Alexa+: https://techcrunch.com/2026/01/05/alexa-without-an-echo-amazons-ai-chatbot-comes-to-the-web-and-a-revamped-alexa-app/ ; https://www.cnbc.com/2026/02/04/amazon-alexa-plus-us-releas.html
- OpenClaw: https://openclaw.ai/ ; https://mindwiredai.com/2026/07/01/openclaw-app-control-your-ai-agent-from-your-phone/
- Manus, Genspark, Perplexity: https://agentpedia.codes/blog/best-manus-alternatives-general-ai-agents-2026
