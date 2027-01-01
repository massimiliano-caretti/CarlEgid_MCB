/**
 * The commands of the "/" menu of the message box (slash_menu.js shows them). Each one maps to something the
 * interface can already do with a click: new chat, the per-chat switches, the panels, the actions on the last
 * answer, and the dialogs of command_dialogs.js (context breakdown, status, health checks, permissions, hooks, review,
 * rewind, export). The sensitive switches (Computer access, Approve everything) stay deliberate chips of the toolbar.
 *
 * main.js builds the context once the components exist; the list is computed every time the menu opens, so the
 * availability of each command follows the state of the chat (busy, messages, open conversation).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { EFFORT_LEVELS } from "../state/effort_levels.js";
import { featureOn } from "../state/features.js";
import { effectiveBindings, shortcutRows } from "../state/keybindings.js";
import { el } from "../utils/dom.js";
import {
  openContextDialog, openDoctorDialog, openExportDialog, openHooksDialog, openPermissionsDialog, openReviewDialog,
  openRewindDialog, openStatusDialog,
} from "./command_dialogs.js";
import { openAddedFolders, openWorktreeDialog } from "./chat_workspace.js";
import { askSideQuestion, openChatsDialog } from "./chat_links.js";
import { openDialog } from "./dialog.js";
import { openInitDraft } from "./init_draft.js";
import { fileCommandEntries, watchChatCommands } from "./file_commands.js";
import { allAgentMentions, openPromptForm, promptCommands } from "./library_panel.js";
import { openReviewDialog as openReviewPanel, reviewTarget } from "./review_dialog.js";
import { isDefaultTitle } from "./sidebar.js";
import { openStatsPanel } from "./stats_panel.js";
import { describeCommand } from "./slash_menu.js";
import { showToast } from "./toast.js";
import { toggleWorkflowRecording } from "./workflow_recording.js";

/** { keys }: the user's own combination of a rebindable action, for the descriptions that name a shortcut. */
export function userKeys(actionId, preferences = appState.get("preferences")) {
  return { keys: effectiveBindings(preferences?.keybindings || {})[actionId] || "" };
}

function lastMessage(role) {
  return [...(appState.get("messages") || [])].reverse().find((m) => m.role === role && (role !== "assistant" || m.content));
}

function toggle(key, label) {
  const on = !appState.get("preferences")[key];
  appState.setPreference(key, on);
  showToast(on ? t("{setting}: on", { setting: t(label) }) : t("{setting}: off", { setting: t(label) }));
}

/**
 * "/fast": the chat's fast mode on the SAME model (engine/agents/strategy/fast_mode.py: no thinking, lean coding,
 * light checks), remembered with the chat. Not the Fast effort, which may answer with a smaller model.
 */
export async function toggleFastMode(client) {
  const id = appState.get("currentConversationId");
  if (!id) return;
  const on = !appState.get("currentConversation")?.fast_mode;
  try {
    const conversation = await client.updateConversation(id, { fast_mode: on });
    if (appState.get("currentConversationId") === id) appState.set({ currentConversation: conversation });
    showToast(on ? t("Fast mode on in this chat: the same model, no thinking, lean coding, light checks")
      : t("Fast mode off in this chat"));
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

/** A review by the engine's review panel; "Apply the fix" sends the fix message as a normal request. */
function openPanelReview({ controller }, target, reviewers) {
  if (!reviewers && target.target === "working_tree") {
    showToast(t("Give the branch, or the number of the pull request (#12)"));
    return;
  }
  openReviewPanel(controller.client, {
    conversationId: appState.get("currentConversationId"),
    body: reviewers ? { ...target, reviewers } : target,
    title: reviewers ? t("Security review") : t("Review of {ref}", { ref: target.ref }),
    onApply: (text) => (appState.get("busy") ? showToast(t("Wait for CarlEgid to finish answering")) : controller.send({ text })),
  });
}

/** The "/help" dialog: every command (available or not) and the keyboard shortcuts. */
export function openCommandsHelp(commands) {
  const { body } = openDialog({ title: t("Commands and shortcuts") });
  body.append(
    el("p.muted", { text: t("Type \"/\" at the start of the message box to open the menu; the text after it filters the list.") }),
    el("table.commands-table", {}, [el("tbody", {}, commands.map((command) => el("tr", {}, [
      el("td", {}, [el("code", { text: `/${command.id}` })]),
      el("td", { text: describeCommand(command) }),
    ])))]),
    el("h3", { text: t("Keyboard shortcuts") }),
    el("table.commands-table", {}, [el("tbody", {}, shortcutRows(appState.get("preferences").keybindings).map((shortcut) => el("tr", {}, [
      el("td", {}, [el("kbd", { text: shortcut.keys })]),
      el("td", { text: t(shortcut.description) }),
    ])))]),
  );
}

/**
 * The command descriptors for a context: { controller, composer, modelSelector, panels: { documents, memory,
 * settings, archive, search, userActions, library }, chatModels: () => [{name, ...}], toggleTemporary, share, templates,
 * savedPrompts: () => [the user's saved prompts], client, projectsBar, forkTitle: () => name of a fork of this chat }.
 */
/** The feature (engine/core/features.py) each command belongs to; a command not listed is always offered. */
const DOMAIN_AGENT_COMMANDS = ["diary", "social-science", "music", "physics", "julia", "film", "graphics", "electrical",
  "psychology", "robotics", "space", "architecture", "naval", "teacher", "aero", "business", "translation", "academic",
  "sysadmin", "agriculture", "cooking", "finance", "health", "security"];
export const COMMAND_FEATURES = {
  documents: "knowledge", collection: "knowledge", memory: "memory", voice: "voice",
  speech: "voice", record: "voice", cameras: "cameras", remote: "channels", share: "channels", terminal: "coding",
  agents: "agents",
  ...Object.fromEntries(DOMAIN_AGENT_COMMANDS.map((id) => [id, "agents"])),
};

export function slashCommands(context) {
  const { controller, composer, modelSelector, panels } = context;
  const hasConversation = () => Boolean(appState.get("currentConversationId"));
  const idle = () => !appState.get("busy");
  const owner = () => appState.get("config")?.access?.owner !== false;
  const commands = [
    { id: "new", label: mark("New chat"), description: mark("New chat, with a name if you type one"), argument: mark("Name of the chat"),
      run: (name) => controller.newChat(name ? { title: name } : {}) },
    { id: "temporary", label: mark("Temporary"), description: mark("Temporary chat: not saved in the history, no memories"),
      run: () => context.toggleTemporary() },
    { id: "plan", label: mark("Plan first"), description: mark("Plan first on/off: CarlEgid only explores and proposes a plan to approve"),
      run: () => toggle("planMode", mark("Plan first")) },
    { id: "investigate", label: mark("Investigate"), description: mark("Hard problem with no known answer: a notebook of sources, facts and hypotheses across turns (/investigate stop ends it)"),
      argument: mark("Goal to reach"), available: idle,
      run: (goal) => controller.send({ text: `/investigate ${goal || ""}`.trim() }) },
    // The browser pane (UNS-26, browser_pane.js, loaded now): CarlEgid's browser live, stop, take over, an address bar
    { id: "browser", label: mark("Browser"), description: mark("The browser pane: watch, stop or take over CarlEgid's browser, or open an address yourself"),
      argument: mark("Address (optional)"), available: owner,
      run: async (url) => { await controller.ensureConversation?.();
        const { openBrowserPane } = await import("./browser_pane.js"); await openBrowserPane(controller.client, { url: (url || "").trim() }); } },
    // Deep research with its plan first (UNS-14): the answer is the plan card (research_plan_card.js), nothing runs yet
    { id: "research", label: mark("Deep research"), description: mark("Deep research with its plan first: edit, reorder, remove or add the searches and choose the sites, then run it"),
      argument: mark("Research question"), available: idle,
      run: (question) => (question?.trim() ? controller.send({ text: question.trim(), research: { step: "plan" } })
        : showToast(t("Write the research question after /research"))) },
    { id: "hints", label: mark("Explain choices"), description: mark("Explain my choices on/off: short hints about the programming choices"),
      // a coding mode: offered where its chip is (a chat with a code folder), so a mode that is on stays visible
      available: () => Boolean(appState.get("currentConversation")?.code_folder),
      run: () => toggle("hintsMode", mark("Explain choices")) },
    { id: "effort", label: mark("Effort"), description: mark("How much effort to put into the answers"),
      options: () => EFFORT_LEVELS.map((level) => ({ value: level.value, label: level.label, title: level.title })),
      run: (value) => { appState.setPreference("effort", value); showToast(t("Effort: {level}", { level: t(EFFORT_LEVELS.find((l) => l.value === value)?.label || value) })); } },
    { id: "model", label: mark("Model"), description: mark("Model of the answers"),
      available: () => context.chatModels().length > 0,
      options: () => [
        ...(modelSelector.isInstalled("auto") ? [{ value: "auto", label: mark("Auto"), detail: t("the router picks the model") }] : []),
        ...context.chatModels().map((model) => ({ value: model.name, label: model.name })),
      ],
      run: (name) => modelSelector.select(name) },
    { id: "profile", label: mark("Profile"), description: mark("Behaviour profile of the chat"),
      available: () => (appState.get("profiles") || []).length > 0,
      options: () => appState.get("profiles").map((profile) => ({ value: profile.id, label: profile.label })),
      run: (id) => { appState.setPreference("profile", id); showToast(t("Profile: {name}", { name: t(appState.get("profiles").find((p) => p.id === id)?.label || id) })); } },
    { id: "collection", label: mark("Documents of the chat"), description: mark("Which documents this chat searches: all, or one collection"),
      available: () => (appState.get("knowledgeCollections") || []).length > 0,
      options: () => [{ value: "", label: mark("All documents") },
        ...appState.get("knowledgeCollections").map((collection) => ({ value: collection.id, label: collection.name }))],
      run: (id) => appState.setPreference("knowledgeCollection", id) },
    { id: "template", label: mark("Request templates"), description: mark("Insert a request template (bug report, feature, research...)"),
      options: () => context.templates.map((template) => ({ value: template.id, label: template.label })),
      run: (id) => { const template = context.templates.find((item) => item.id === id); if (template) composer.insertTemplate(template); } },
    { id: "documents", label: mark("Documents"), description: mark("Documents panel: indexed folders and collections"),
      run: () => panels.documents.open() },
    { id: "memory", label: mark("Memory"), description: mark("Memory panel: what CarlEgid remembers about you"),
      run: () => panels.memory.open() },
    { id: "remote", label: mark("Remote control"),
      description: mark("Remote control through Telegram: set up the bot, pair your account, switch it on or off (the R button)"),
      available: owner, run: () => panels.remote.open() },
    { id: "changes", label: mark("Changes"), description: mark("Files changed by the last turn: accept or reject every change"),
      available: () => hasConversation() && Boolean(panels.changes), run: () => panels.changes.open() },
    { id: "fast", label: mark("Fast mode"),
      description: mark("Fast mode on/off for this chat: the same model answers sooner (no thinking, lean coding, light checks); the Fast effort may use a smaller model instead"),
      available: hasConversation, run: () => toggleFastMode(controller.client) },
    { id: "record-workflow", label: mark("Record a workflow"),
      description: mark("Record what you do in this chat (requests, commands, files changed), then propose it as a skill (SKILL.md, saved only if you confirm); again to stop"),
      available: () => hasConversation() && owner(),
      run: () => toggleWorkflowRecording(controller.client,
        { onProposal: () => controller.reloadConversation(appState.get("currentConversationId")) }) },
    { id: "init", label: mark("Draft CarlEgid.md"), description: mark("Draft a CarlEgid.md from the open code project (shown as a diff, written only if you confirm)"),
      available: () => Boolean(appState.get("currentConversation")?.code_folder) && appState.get("config")?.access?.owner !== false,
      run: () => openInitDraft(controller.client) },
    { id: "terminal", label: mark("Terminal"), description: mark("The chat's terminal: what the agent runs, live, and your own commands"),
      available: () => hasConversation() && owner(), run: () => document.dispatchEvent(new CustomEvent("carlegid:open-terminal")) },
    { id: "trash", label: mark("Trash"), description: mark("Files you approved deleting: restore them"),
      available: () => Boolean(panels.trash), run: () => panels.trash.open() },
    { id: "trust", label: mark("Project trust"), description: mark("The projects whose own programs you allowed or denied: change or forget"),
      available: () => owner(), run: async () => (await import("./project_trust_panel.js")).openProjectTrust(controller.client) },
    { id: "todo", label: mark("To do for you"), description: mark("Your own to-do list: what CarlEgid left to you"),
      run: () => panels.userActions.open() },
    { id: "archive", label: mark("Chat archive"), description: mark("Chat archive: every chat, with search ({keys})"),
      descriptionParams: () => userKeys("archive"),
      run: () => panels.archive.open() },
    { id: "search", label: mark("Search in this chat"), description: mark("Search the words of this chat ({keys})"),
      descriptionParams: () => userKeys("search"),
      available: hasConversation, run: () => panels.search.open() },
    { id: "settings", label: mark("Settings"), description: mark("Settings of CarlEgid"),
      run: () => panels.settings.open() },
    { id: "share", label: mark("Share"), description: mark("Share this chat with a read-only link"),
      available: () => hasConversation() && Boolean(appState.get("currentConversation")),
      run: () => context.share(appState.get("currentConversation")) },
    { id: "voice", label: mark("Voice"), description: mark("Reading the answers aloud on/off"),
      run: () => toggle("autoSpeak", mark("Voice")) },
    { id: "stop", label: mark("Stop"), description: mark("Stop the answer in progress"),
      available: () => Boolean(appState.get("busy")), run: () => controller.stop() },
    { id: "retry", label: mark("Retry"), description: mark("Answer the last message again"),
      available: () => idle() && Boolean(lastMessage("assistant")), run: () => controller.regenerate() },
    { id: "continue", label: mark("Continue"), description: mark("Continue the last answer where it stopped"),
      available: () => idle() && Boolean(lastMessage("assistant")), run: () => controller.continueAnswer() },
    { id: "edit", label: mark("Edit"), description: mark("Edit your last message (the chat restarts from there)"),
      available: () => idle() && Boolean(lastMessage("user")),
      run: () => { const last = lastMessage("user"); if (last) controller.editMessage(last, last.content); } },
    { id: "copy", label: mark("Copy"), description: mark("Copy the last answer"),
      available: () => Boolean(lastMessage("assistant")),
      run: () => { const last = lastMessage("assistant"); if (last) { context.copy(last.content); showToast(t("Last answer copied")); } } },
    { id: "artifacts", label: mark("Showcase"), description: mark("Showcase: the AppliCE, documents and diagrams CarlEgid made for you, to open, share and keep"),
      run: () => document.dispatchEvent(new CustomEvent("carlegid:open-artifacts")) },
    { id: "library", label: mark("Library"), description: mark("Library: custom agents, saved prompts and recipes"),
      available: () => Boolean(panels.library), run: () => panels.library.open() },
    // Review panel of the engine (review_dialog.js): several reviewers, ranked findings, "Apply the fix" = a normal turn
    { id: "review-branch", label: mark("Review a branch or PR"), argument: mark("Branch, or #number of a pull request"),
      description: mark("Several reviewers (correctness, security, simplification) review a branch or a pull request"),
      available: () => hasConversation() && idle(), run: (ref) => openPanelReview(context, reviewTarget(ref), null) },
    { id: "security-review", label: mark("Security review"), argument: mark("Branch or #PR (empty: uncommitted changes)"),
      description: mark("Security review of the changes: the security reviewer plus the security tools"),
      available: () => hasConversation() && idle(), run: (ref) => openPanelReview(context, reviewTarget(ref), ["security"]) },
    { id: "style", label: mark("Output style"), description: mark("How the answers are written (explanatory, learning, structured...)"),
      available: () => (appState.get("outputStyles") || []).length > 0,
      options: () => appState.get("outputStyles").map((style) => ({ value: style.id, label: style.label })),
      run: (id) => { appState.setPreference("outputStyle", id); const style = appState.get("outputStyles").find((s) => s.id === id); showToast(t("Output style: {name}", { name: style?.builtin ? t(style.label) : (style?.label || id) })); } },
    // The features that had only a button or a menu (command_dialogs.js)
    { id: "rename", label: mark("Rename"), description: mark("Rename this chat"), argument: mark("New name of the chat"),
      initialArgument: () => {
        const title = appState.get("currentConversation")?.title || appState.get("pendingChatTitle") || "";
        return isDefaultTitle(title) ? "" : title;                // an untitled chat starts empty
      },
      run: (name) => (name ? controller.renameConversation(name) : null) },
    { id: "fork", label: mark("Fork"), description: mark("Continue in a new chat from the last answer (this chat stays as it is)"),
      argument: mark("Name of the new chat (optional)"),
      available: () => idle() && hasConversation() && Boolean(lastMessage("assistant")?.id),
      run: (name) => controller.forkFrom(lastMessage("assistant")?.id, name || context.forkTitle?.() || null) },
    { id: "resume", label: mark("Resume"), description: mark("Continue an interrupted chat, or pick one from the archive"),
      run: () => {
        const interrupted = (appState.get("conversations") || []).find((item) => item.interrupted);
        if (interrupted) controller.openConversation(interrupted.id);
        else panels.archive.open();
      } },
    { id: "rewind", label: mark("Rewind"), description: mark("Go back to one of your messages: undo the files and/or restart the conversation from there"),
      available: () => idle() && hasConversation() && Boolean(lastMessage("user")),
      run: () => openRewindDialog({ client: context.client, controller, conversationId: appState.get("currentConversationId"),
        messages: appState.get("messages") }) },
    { id: "export", label: mark("Export"), description: mark("Export this chat as Markdown, JSON or PDF"),
      available: hasConversation, run: () => openExportDialog(context.client, appState.get("currentConversationId")) },
    { id: "context", label: mark("Context"), description: mark("Context in use, broken down by part: system prompt, tools, memories, documents, conversation"),
      run: () => openContextDialog(context.client, appState.get("currentConversationId")) },
    { id: "review", label: mark("Review my diff"), description: mark("Review my diff: the uncommitted changes reviewed by CarlEgid"),
      available: owner, run: () => openReviewDialog(context.client, appState.get("currentConversationId")) },
    { id: "stats", label: mark("Usage statistics"), description: mark("Usage statistics"),
      run: () => openStatsPanel(context.client) },
    { id: "status", label: mark("Status"), description: mark("Engine, models and memory in use"),
      run: () => openStatusDialog(context.client) },
    { id: "doctor", label: mark("Health checks"), description: mark("Health checks of this installation (no model is used)"),
      available: owner, run: () => openDoctorDialog(context.client) },
    { id: "permissions", label: mark("Folder permissions"), description: mark("Folder permissions: allow, ask or deny per folder"),
      available: owner, run: () => openPermissionsDialog(context.client) },
    { id: "hooks", label: mark("Project hooks"), description: mark("Project hooks: commands after each edit and before finishing"),
      available: owner, run: () => openHooksDialog(context.projectsBar) },
    { id: "add-dir", label: mark("Add folder"), description: mark("Add a working folder to this chat (same rules as the project)"),
      argument: mark("Folder path"), available: hasConversation,
      run: (path) => openAddedFolders(controller.client, appState.get("currentConversationId"), path || "") },
    { id: "worktree", label: mark("Isolated worktree"), description: mark("Run this chat in an isolated git worktree: merge or discard at the end"),
      available: hasConversation, run: () => openWorktreeDialog(controller.client, appState.get("currentConversationId")) },
    // Every agent this user may call (custom, domain, the roles of PC-7.3): choosing one writes "@name " in the box
    { id: "agents", label: mark("Agents"), description: mark("Call an agent or a role: it answers your next message"),
      available: () => allAgentMentions(appState, () => {}).length > 0,
      options: () => allAgentMentions(appState, () => {}).map((entry) => ({ value: entry.id, label: entry.label })),
      run: (name) => (name ? composer.setText(`@${name} `) : null) },
    // The agents board (PC-3.5, agents_map_board.js, loaded now the first time): every running session, one card each
    { id: "board", label: mark("Agents board"),
      description: mark("Every agent session running now, one card each: open, stop or approve"),
      run: () => import("./agents_map_board.js").then((m) => m.openAgentsBoard(context.client, { controller })) },
    // Always there: a chat's own command or skill named "board" takes /board (the rule of ACP and the terminal chat)
    { id: "agents-board", label: mark("Agents board"),
      description: mark("Every agent session running now, one card each: open, stop or approve"),
      run: () => import("./agents_map_board.js").then((m) => m.openAgentsBoard(context.client, { controller })) },
    { id: "chats", label: mark("Open chats"), description: mark("The chats open in other tabs: open one, or send it a message"),
      run: () => openChatsDialog({ client: controller.client, controller }) },
    { id: "btw", label: mark("Side question"), description: mark("A quick question answered apart, without stopping or changing the answer in progress"),
      argument: mark("Your question"), available: hasConversation, run: (question) => askSideQuestion(controller.client, question) },
    { id: "help", label: mark("Help"), description: mark("Commands and keyboard shortcuts"),
      run: () => openCommandsHelp(commands) },
    { id: "loop", label: mark("Loop"), description: mark("Repeat a prompt in this chat until a condition holds (\"/loop stop\" stops it)"),
      argument: mark("[interval] prompt [until condition], or stop"), available: hasConversation,
      run: (text) => controller.client.request("/api/loops/command", { method: "POST", body: { conversation_id: appState.get("currentConversationId"), text: text || "" } })
        .then((reply) => showToast(reply.message_key ? t(reply.message_key, reply.message_params) : reply.message), (error) => showToast(error.message, { error: true })) },
    { id: "goal", label: mark("Goal"), description: mark("Pursue an objective over several turns within a budget, until a check proves it (tests pass, a command, a file)"),
      argument: mark("objective [30m | 50k tokens] [until tests pass], or pause, resume, stop, status"), available: hasConversation,
      run: (text) => controller.client.request("/api/loops/goal", { method: "POST", body: { conversation_id: appState.get("currentConversationId"), text: text || "" } })
        .then((reply) => showToast(reply.message_key ? t(reply.message_key, reply.message_params) : reply.message), (error) => showToast(error.message, { error: true })) },
    { id: "compact", label: mark("Compact"), description: mark("Summarise the conversation now (the messages stay in the history)"),
      available: () => idle() && hasConversation(), run: () => import("./compact_chat.js").then((m) => m.compactChat(controller.client)) },
    // Reading of this chat (engine/assistant/speech/speech_override.py): the same as saying "speak slower" in a voice conversation
    { id: "speech", label: mark("Reading speed"), description: mark("Reading of this chat: slower, faster, shorter, longer or reset"),
      argument: mark("slower | faster | shorter | longer | reset"),
      run: (argument) => import("./voice_commands.js").then(({ speechCommandFrom }) => {
        const command = speechCommandFrom(argument || "");
        if (command) controller.applySpeechCommand(command);
        else showToast(t("Say or type slower, faster, shorter, longer or reset"));
      }) },
    { id: "record", label: mark("Record"), description: mark("Record a meeting or lecture: live transcript, then notes and action items"),
      available: () => Boolean(window.MediaRecorder),
      run: () => import("./record_mode.js").then((m) => m.openRecordMode({ client: controller.client,
        ensureConversation: () => controller.ensureConversation(), onOpenPreview: (preview) => controller.canvas.openPreview(preview) })) },
    // CarlEgid.chat.md: the general notes read in every turn of a chat on the project (init_draft.js)
    { id: "init-chat", label: mark("Draft CarlEgid.chat.md"), description: mark("Draft the general notes read in every turn of a chat on the open project (tone, who you are, the project in words; shown as a diff, written only if you confirm)"),
      available: () => Boolean(appState.get("currentConversation")?.code_folder) && appState.get("config")?.access?.owner !== false,
      run: () => openInitDraft(controller.client, "chat") },
    // Pull request reviews of the forge watcher (engine/integrations/forge/watcher.py): drafts posted only on a click
    { id: "pr-reviews", label: mark("Pull request reviews"), description: mark("Reviews of the new pull requests of the watched repositories: post or dismiss the drafts"),
      available: owner, run: () => import("./forge_watch.js").then((m) => m.openForgeReviewsDialog(controller.client)) },
    // Security cameras of the cameras agent (engine/domains/everyday/cameras): the list and the live view (owner only)
    { id: "cameras", label: mark("Security cameras"), description: mark("Security cameras: the cameras added and their live view"),
      available: owner, run: () => import("./security_cameras.js").then((m) => m.openSecurityCamerasDialog(controller.client)) },
    // Diary of the day of the Presence agent (engine/domains/everyday/presence/diary.py): asked to the agent like any request
    { id: "diary", label: mark("Diary of the day"), description: mark("What was said today, the promises made and the people named (Presence agent)"),
      argument: mark("[morning | afternoon | evening | words to look for]"), available: () => owner() && idle(),
      run: (text) => {
        if (appState.get("config")?.presence_diary === false) {
          showToast(t("The diary of the day is off: turn on presence.diary in the settings"), { error: true });
          return;
        }
        controller.send({ text: `@presence ${t("What did we talk about today?")}${text ? ` (${text})` : ""}` });
      } },
    // Social-science analyst (engine/domains/humanities/social_science/agent.py): "@analyst" in the composer delegates to it
    { id: "social-science", label: mark("Social-science analyst"), description: mark("Ask the social-science analyst: IRaMuTeQ corpora, SPAD-like analyses, SPSS syntax, questionnaires, interviews"),
      argument: mark("Your request"), available: owner, run: (text) => composer.setText(`@analyst ${text || ""}`) },
    // Music agent (engine/domains/arts/music): "/music <request>" writes "@music <request>" in the message box (owner only)
    { id: "music", label: mark("Music agent"), description: mark("Ask the Music agent: singing, intonation, keys, chords, practice tracks, mastering"),
      argument: mark("What to ask the Music agent"), available: owner, run: (text) => composer.setText(`@music ${text || ""}`) },
    // Physics agent (engine/domains/science/physics): "/physics <request>" writes "@physics <request>" in the message box (owner only)
    { id: "physics", label: mark("Physics agent"), description: mark("Ask the Physics agent: problems, units, lab data with error bars, fits, videos of experiments, astrophysics"),
      argument: mark("What to ask the Physics agent"), available: owner, run: (text) => composer.setText(`@physics ${text || ""}`) },
    // The "julia" domain agent (engine/domains/computing/julia/agent.py): "@julia <request>" in the composer (owner only)
    { id: "julia", label: mark("Julia"), description: mark("Ask the Julia agent: numerical computing, benchmarks, GPU, translations to Julia, learning Julia"),
      argument: mark("Your request"), available: owner, run: (text) => composer.setText(`@julia ${text || ""}`) },
    // Film & Video agent (engine/domains/arts/film): "/film <request>" writes "@film <request>" in the message box (owner only)
    { id: "film", label: mark("Film & Video agent"), description: mark("Ask the Film & Video agent: screenplays, shot lists, schedules, rough cuts, timelines, colour, sound to spec, delivery"),
      argument: mark("What to ask the Film & Video agent"), available: owner, run: (text) => composer.setText(`@film ${text || ""}`) },
    // Graphic Design & Animation agent (engine/domains/arts/graphics): "/graphics <request>" writes "@graphics <request>" (owner only)
    { id: "graphics", label: mark("Graphic Design agent"), description: mark("Ask the Graphic Design & Animation agent: logos, brand kits, print-ready files, social sizes, mockups, animated logos"),
      argument: mark("What to ask the Graphic Design agent"), available: owner, run: (text) => composer.setText(`@graphics ${text || ""}`) },
    // Electrical & Energy agent (engine/domains/engineering/electrical): "/electrical <request>" writes "@electrical <request>" (owner only)
    { id: "electrical", label: mark("Electrical & Energy agent"), description: mark("Ask the Electrical & Energy agent: circuits, cables and breakers, machines, power plants, grids, photovoltaics, bills"),
      argument: mark("What to ask the Electrical & Energy agent"), available: owner, run: (text) => composer.setText(`@electrical ${text || ""}`) },
    // Clinical Psychology agent (engine/domains/humanities/psychology): "/psychology <request>" writes "@psychology <request>" (owner only)
    { id: "psychology", label: mark("Clinical Psychology agent"), description: mark("For psychologists and psychiatrists: scales, ICD-11 criteria, case formulation, risk alerts, session observation (proposals you decide)"),
      argument: mark("What to ask the Clinical Psychology agent"), available: owner, run: (text) => composer.setText(`@psychology ${text || ""}`) },
    // Robotics agent (engine/domains/engineering/robotics): "/robotics <request>" writes "@robotics <request>" in the message box (owner only)
    { id: "robotics", label: mark("Robotics agent"), description: mark("Ask the Robotics agent: wheeled, legged and arm robots, drone missions, marine robots, ROS 2, planning, control, safety"),
      argument: mark("What to ask the Robotics agent"), available: owner, run: (text) => composer.setText(`@robotics ${text || ""}`) },
    // Astronautics agent (engine/domains/engineering/astronautics): "/space <request>" writes "@astronautics <request>" in the message box (owner only)
    { id: "space", label: mark("Astronautics agent"), description: mark("Ask the Astronautics agent: orbits, launch windows, rockets, satellite and spacecraft design, budgets, amateur rocketry"),
      argument: mark("What to ask the Astronautics agent"), available: owner, run: (text) => composer.setText(`@astronautics ${text || ""}`) },
    // Architecture & Civil Engineering agent (engine/domains/engineering/architecture): "/architecture <request>" writes "@architecture <request>" (owner only)
    { id: "architecture", label: mark("Architecture & Civil Engineering agent"), description: mark("Ask the Architecture & Civil Engineering agent: structures and seismic (NTC 2018), geotechnics, building physics, permits, computo metrico, survey, cadastre, valuations"),
      argument: mark("What to ask the Architecture & Civil Engineering agent"), available: owner, run: (text) => composer.setText(`@architecture ${text || ""}`) },
    // Naval Architecture agent (engine/domains/engineering/naval): "/naval <request>" writes "@naval <request>" in the message box (owner only)
    { id: "naval", label: mark("Naval Architecture agent"), description: mark("Ask the Naval Architecture agent: hull lines, hydrostatics, stability, resistance and power, sails, scantlings, laminates, plates for CNC, sea trials"),
      argument: mark("What to ask the Naval Architecture agent"), available: owner, run: (text) => composer.setText(`@naval ${text || ""}`) },
    // Teacher agent (engine/domains/humanities/teacher): "/teacher <request>" writes "@teacher <request>" in the message box (owner only)
    { id: "teacher", label: mark("Teacher agent"), description: mark("Ask the Teacher agent: explanations, lessons, whole courses with materials, quizzes, flashcards, study plans, memory and speed-reading techniques"),
      argument: mark("What to ask the Teacher agent"), available: owner, run: (text) => composer.setText(`@teacher ${text || ""}`) },
    // Aeronautics agent (engine/domains/engineering/aeronautics): "/aero <request>" writes "@aeronautics <request>" in the message box (owner only)
    { id: "aero", label: mark("Aeronautics agent"), description: mark("Ask the Aeronautics agent: airfoils, aircraft design, performance, stability, propellers, drones and flight logs, METAR, drone rules"),
      argument: mark("What to ask the Aeronautics agent"), available: owner, run: (text) => composer.setText(`@aeronautics ${text || ""}`) },
    // Business & Marketing agent (engine/domains/professional/business): "/business <request>" writes "@business <request>" in the message box (owner only)
    { id: "business", label: mark("Business & Marketing agent"), description: mark("Ask the Business & Marketing agent: business plans, break-even and cash flow, prices and margins, market sizing, marketing plans, quotes and electronic invoices, clients, sales KPIs"),
      argument: mark("What to ask the Business & Marketing agent"), available: owner, run: (text) => composer.setText(`@business ${text || ""}`) },
    // Translation & Localisation agent (engine/domains/humanities/translation): "/translation <request>" writes "@translation <request>" (owner only)
    { id: "translation", label: mark("Translation & Localisation agent"), description: mark("Ask the Translation & Localisation agent: translation memories, term bases, XLIFF / PO / app strings, documents keeping their layout, translation QA"),
      argument: mark("What to ask the Translation & Localisation agent"), available: owner, run: (text) => composer.setText(`@translation ${text || ""}`) },
    // Academic Research & Publishing agent (engine/domains/science/academic): "/academic <request>" writes "@academic <request>" (owner only)
    { id: "academic", label: mark("Academic Research agent"), description: mark("Ask the Academic Research & Publishing agent: literature search, review matrix, BibTeX and Zotero references verified, LaTeX and venue checks, claim check, peer review, rebuttal, deadlines"),
      argument: mark("What to ask the Academic Research agent"), available: owner, run: (text) => composer.setText(`@academic ${text || ""}`) },
    // System administration agent (engine/domains/computing/sysadmin): "/sysadmin <request>" writes "@sysadmin <request>" (owner only)
    { id: "sysadmin", label: mark("System administration agent"), description: mark("Ask the System administration agent: slow PC, full disk, failed services, logs, network and Wi-Fi, packages, drivers, boot; every fix confirmed by you"),
      argument: mark("What to ask the System administration agent"), available: owner, run: (text) => composer.setText(`@sysadmin ${text || ""}`) },
    // Agriculture & Garden agent (engine/domains/everyday/agriculture): "/agriculture <request>" writes "@agriculture <request>" (owner only)
    { id: "agriculture", label: mark("Agriculture & Garden agent"), description: mark("Ask the Agriculture & Garden agent: irrigation from FAO-56 ET0 and the rain forecast, degree days, treatments and doses from the label, the field register, fertiliser plans, olive grove and vineyard, plant identification, garden layouts, bees"),
      argument: mark("What to ask the Agriculture & Garden agent"), available: owner, run: (text) => composer.setText(`@agriculture ${text || ""}`) },
    // Cooking & Nutrition agent (engine/domains/everyday/cooking): "/cooking <request>" writes "@cooking <request>" (owner only)
    { id: "cooking", label: mark("Cooking & Nutrition agent"), description: mark("Ask the Cooking & Nutrition agent: recipes from the pantry, scaling and cups to grams, nutrition per portion, allergens and diets, meal plans and shopping list, food safety and preserves"),
      argument: mark("What to ask the Cooking & Nutrition agent"), available: owner, run: (text) => composer.setText(`@cooking ${text || ""}`) },
    // Personal Finance & Taxes agent (engine/domains/professional/finance): "/finance <request>" writes "@finance <request>" (owner only)
    { id: "finance", label: mark("Personal Finance & Taxes agent"), description: mark("Ask the Personal Finance & Taxes agent: budget from bank statements, recurring payments, mortgages and loans, investment returns and fees, IRPEF, 730, IMU, ISEE, regime forfettario"),
      argument: mark("What to ask the Personal Finance & Taxes agent"), available: owner, run: (text) => composer.setText(`@finance ${text || ""}`) },
    // Health agent (engine/formats/health): "/health <request>" writes "@health <request>" in the message box (owner only)
    { id: "health", label: mark("Health agent"), description: mark("Ask the Health agent about your own medical data: lab reports and trends, lab units, medicines and leaflets, vaccines and screenings, visit preparation (not a doctor)"),
      argument: mark("What to ask the Health agent"), available: owner, run: (text) => composer.setText(`@health ${text || ""}`) },
    // Security agent (engine/domains/computing/security): "/security <request>" writes "@security <request>" (owner only)
    { id: "security", label: mark("Security agent"), description: mark("Ask the Security agent: security check of your computer, open ports, firewall, known vulnerabilities, malware scan, home network scan, leaked passwords"),
      argument: mark("What to ask the Security agent"), available: owner, run: (text) => composer.setText(`@security ${text || ""}`) },
  ];
  // A reduced feature profile (state/features.js) hides these commands with the buttons and panels they open
  const config = () => appState.get("config");
  for (const command of commands) {
    const feature = COMMAND_FEATURES[command.id];
    if (!feature) continue;
    const available = command.available;
    command.available = () => featureOn(config(), feature) && (!available || available());
  }
  // The user's saved prompts: "/name" opens their form (library_panel.js); built-in names always win
  if (context.savedPrompts) {
    commands.push(...promptCommands(context.savedPrompts(), commands.map((command) => command.id),
      (prompt) => openPromptForm(prompt, (text) => composer.setText(text))));
  }
  // The owner's command mods (RG-9, interface_mods_commands.js): the template sent as the message; built-in names win
  const modCommands = appState.get("modCommands");
  if (modCommands) commands.push(...modCommands(commands.map((command) => command.id), (text) => controller.send({ text })));
  // The chat's skills and file commands (file_commands.js): "/name arguments" goes to the engine as a message
  watchChatCommands(context.client);
  if ((appState.get("chatCommands") || []).some((item) => item && item.name === "board")) {
    commands.splice(commands.findIndex((command) => command.id === "board"), 1);   // the chat's own /board wins
  }
  commands.push(...fileCommandEntries(appState.get("chatCommands"), commands.map((command) => command.id),
    (text) => controller.send({ text })));
  return commands;
}
