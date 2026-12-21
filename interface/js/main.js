/**
 * Startup of the CarlEgid interface: creates the components, connects them to the
 * chat controller and loads configuration, account, models, profiles and history.
 */

import "./state/settings_view.js"; import { EngineClient, claimLocalSession } from "./api/engine_client.js";   // the first: what this browser held before it writes
import { ChatController } from "./chat_controller.js";
import { AccountPanel, completeOidcSignIn } from "./components/account_panel.js";
import { applyFeatures, featureOn } from "./state/features.js";
import { ActivityPanel } from "./components/activity_panel.js";
import { AgentsBadge } from "./components/agents_badge.js";
import { showAiDisclosure } from "./components/ai_disclosure.js"; import { showVersion } from "./components/version_badge.js"; import { enableTemporaryDelete } from "./components/temporary_delete.js";
import { ModelPill } from "./components/model_pill.js";
import { RemoteControlSwitch, openRemoteControlSetup } from "./components/remote_control.js";
import { MemoryClock } from "./components/memory_clock.js";
import { openAutomationProposal } from "./components/automation_dialog.js";
import { ChatSearch } from "./components/chat_search.js";
import { ChatArchive, archiveShortcut, askChatName } from "./components/chat_archive.js";
import { isDefaultTitle } from "./components/sidebar.js";
import { ChangesPanel } from "./components/changes_panel.js"; import { TrashPanel } from "./components/trash_panel.js";
import { CodeProject } from "./components/code_project.js";
import { dialogLayer, openDialog } from "./components/dialog.js";
import { DocumentsPanel } from "./components/documents_panel.js";
import { LibraryPanel, allAgentMentions } from "./components/library_panel.js";
import { FILE_MENTION_KINDS } from "./components/file_mentions.js";
import { ProjectsBar } from "./components/projects_bar.js";
import { WakeWordListener } from "./components/wake_word.js";
import { ChatView } from "./components/chat_view.js";
import { CodeCanvas } from "./components/code_canvas.js";
import { Composer, REQUEST_TEMPLATES } from "./components/composer.js";
import { MemoryPanel } from "./components/memory_panel.js";
import { UserActionsPanel } from "./components/user_actions_panel.js";
import { ModelSelector, contextCostText } from "./components/model_selector.js";
import { SteeringSlider } from "./components/steering_slider.js";
import { PermissionDialog } from "./components/permission_dialog.js";
import { maybeOpenFirstRunGuide } from "./components/model_guide.js";
import { WebActivity } from "./components/web_activity.js";
import { MCP_OAUTH_PENDING, SettingsPanel } from "./components/settings_panel.js"; import { afterStartAppearance, appearanceEngine, startAppearance } from "./state/appearance.js";
import { CONNECTOR_OAUTH_PENDING, completeConnectorSignIn } from "./components/connectors_dialog.js";
import { MAIL_OAUTH_PENDING, completeMailSignIn } from "./components/mail_signin.js";
import { Sidebar } from "./components/sidebar.js";
import { slashCommands } from "./components/slash_commands.js";
import { StatusBar } from "./components/status_bar.js";
import { effectiveBindings, eventMatches, isPlainCombo, lazyAction } from "./state/keybindings.js";
import { showToast } from "./components/toast.js";
import { Toolbar } from "./components/toolbar.js";
import { VoiceInput } from "./components/voice_input.js";
import { VoiceOutput } from "./components/voice_output.js";
import { CompanionController } from "./components/companion_panel.js";
import { openMaskEditor } from "./components/image_mask_editor.js";
import { openVideoActionDialog } from "./components/video_actions.js";
import { arrangeComposer } from "./components/composer_menus.js";
import { CameraMode, ScreenMode } from "./components/camera_mode.js";
import { MediaPlayer } from "./components/media_player.js";
import { interruptedChatToReopen } from "./components/resume_card.js";
import { SHARED_HASH_PATTERN, copySharedButton, openShareDialog } from "./components/share_dialog.js";
import { loadRuntimeConfig } from "./config.js";
import { chooseLanguage, setLanguage, t, tEngine, translateStaticPage } from "./i18n/index.js";
import { appState } from "./state/app_state.js";
import { copyToClipboard, el } from "./utils/dom.js";
import { FRAMEWORK_AVATAR } from "./utils/icons.js";
import { openLightbox } from "./components/lightbox.js";
import { setEngineBaseUrl, setHtmlPreviewHandler, setPreviewHandler, setTokenDecorator } from "./utils/markdown.js";
import { importTaskStateDialog, openRunView, openTraceDialog } from "./components/run_view.js";
import { openChatToolboxDialog } from "./components/project_toolbox.js";
import { chatTabUrl, startChatLinks } from "./components/chat_links.js";
import { escapeTaken } from "./utils/escape_owner.js"; import { registerAppWorker, startInstallableApp } from "./components/installable_app.js";
import { isHelpKey, openShortcutsHelp } from "./components/shortcuts_help.js";

const HEALTH_CHECK_INTERVAL_MS = 15000;
const CONVERSATION_HASH_PATTERN = /^#\/c\/([A-Za-z0-9_-]+)/;
// "#/c/<id>/command/<name>" (or "#/command/<name>"): the VS Code extension opens one of these "/" commands in the
// browser for the dialogs it does not have; the manifest's shortcuts open "new" and "todo". Only commands that open a
// dialog or an empty new chat: nothing runs or changes by itself.
const COMMAND_HASH_PATTERN = /\/command\/([a-z-]+)$/;
const HASH_COMMANDS = ["context", "status", "doctor", "permissions", "hooks", "stats", "export", "rewind", "remote", "library", "new", "todo"];   // + the manifest shortcuts

// ---------------------------------------------------------------------------
// Interface utilities
// ---------------------------------------------------------------------------

/** The tab names the signed-in user and the host: several accounts and machines stay apart. */
function showUserInTitle(user) {
  if (user) document.title = `CarlEgid · ${user.display_name || user.username} · ${location.hostname}`;
}

/** Engine status and resources (VRAM/RAM, GPU/CPU split of the models) in the sidebar. */
// Polls can overlap (a slow engine): only the latest one may write the status
let monitorSequence = 0;

async function monitorEngine(client) {
  const sequence = ++monitorSequence;
  const status = document.getElementById("engine-status");
  const label = status.querySelector(".label");
  let health;
  try {
    health = await client.health();
  } catch (_) {
    if (sequence !== monitorSequence) return;
    status.className = "engine-status error";
    label.textContent = t("Engine not reachable");
    return;
  }
  if (sequence !== monitorSequence) return;
  status.className = `engine-status ${health.ollama ? "ok" : "error"}`;
  label.textContent = t("Engine running · Ollama {ollama} · ComfyUI {comfy}", {
    ollama: health.ollama ? t("ok") : t("not reachable"),
    comfy: health.comfyui ? t("running") : t("off"),
  });
  try {
    const resources = await client.resources();
    if (sequence !== monitorSequence) return;
    const gpu = resources.gpu.available
      ? t("VRAM {used}/{total} GB", {
        used: (resources.gpu.used_mb / 1024).toFixed(1),
        total: (resources.gpu.total_mb / 1024).toFixed(1),
      })
      : t("GPU n/a");
    const ram = resources.ram.total_mb ? t("Free RAM {free} GB", { free: (resources.ram.available_mb / 1024).toFixed(0) }) : "";
    const split = resources.models.map((m) => {
      const context = m.context ? ` · ${t("context {size}k", { size: Math.round(m.context / 1024) })}` : "";
      return `${m.name}: ${m.gpu_percent}% GPU / ${m.cpu_percent}% CPU${context}`;
    }).join(" · ");
    const reasons = resources.models.filter((m) => m.context_reason)
      .map((m) => [`${m.name}: ${tEngine(m.context_reason, m.context_reason_key, m.context_reason_params)}`,
        m.context_cost ? contextCostText(m.context_cost, m.context_cost_kb_per_token) : "",
        m.context_note ? tEngine(m.context_note, m.context_note_key, m.context_note_params) : ""]
        .filter(Boolean).join(" · ")).join("\n");
    if (reasons) status.title = reasons;
    label.textContent += `\n${gpu} · ${ram}${split ? `\n${split}` : ""}`;
  } catch (_) { /* the resources are secondary information */ }
}

/**
 * From the other devices the engine uses HTTPS with a self-signed certificate: the browser
 * accepts it only after opening it once (the interface and the engine have different ports).
 */
function explainEngineCertificate(engineUrl) {
  const { body, footer } = openDialog({ title: t("One step to connect"), closable: false });
  body.append(
    el("p", { text: t("CarlEgid uses a protected connection with a certificate created on the home computer. The browser asks to accept it once for the engine too:") }),
    el("ol", {}, [
      // The whole sentence is the link: one template, with no translated pieces to join
      el("li", {}, [el("a", { href: `${engineUrl}/api/health`, target: "_blank", rel: "noopener", text: t("Open this link.") })]),
      el("li", { text: t("Choose \"Advanced\" and then \"Proceed\" (or \"Accept the risk\").") }),
      el("li", { text: t("Come back here and reload the page.") }),
    ]),
  );
  footer.append(el("button.button.primary", { text: t("Reload"), onclick: () => location.reload() }));
}

/**
 * Element of the chat that shows a message: a user message has its own turn; an answer is in the assistant
 * turn that follows the user message before it.
 */
function messageElement(column, match) {
  const messages = appState.get("messages") || [];
  const index = messages.findIndex((m) => m.id === match.message_id || m.seq === match.seq);
  if (index < 0) return null;
  const message = messages[index];
  if (message.role === "user") return column.querySelector(`[data-message-id="${CSS.escape(message.id)}"]`);
  const question = messages.slice(0, index).reverse().find((m) => m.role === "user");
  const questionNode = question ? column.querySelector(`[data-message-id="${CSS.escape(question.id)}"]`) : null;
  const answer = questionNode ? questionNode.nextElementSibling : column.querySelector(".turn-assistant");
  return answer && answer.classList.contains("turn-assistant") ? answer : questionNode;
}

/** "Back to the bottom" button when the chat is scrolled up. */
function enableScrollToBottom(chatView) {
  const button = document.getElementById("scroll-bottom");
  // At most once per frame: while an answer streams the column changes many times a second, and every check reads
  // the layout (scrollHeight)
  let frame = 0;
  const update = () => {
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = 0; button.hidden = chatView.isNearBottom(); });
  };
  chatView.scroller.addEventListener("scroll", update, { passive: true });
  new MutationObserver(update).observe(chatView.column, { childList: true, subtree: true });
  button.addEventListener("click", () => chatView.scrollToBottom(true));
}

/**
 * Keyboard shortcuts (like ChatGPT/Claude), rebindable in Settings > Interface (state/keybindings.js has the
 * defaults): Ctrl+Shift+O new chat · Ctrl+K (Cmd+K) chat archive · Ctrl+F search in this chat · Ctrl+Shift+C copies
 * the last answer · "/" puts the cursor in the input box. Fixed: Esc stops the answer / cancels the edit, ↑ in an
 * empty box edits the last message. A combination without Ctrl / Alt acts only with the focus on the page.
 * The "/" commands of the box are in components/slash_commands.js ("/help" lists these with the user's keys).
 */
function enableShortcuts({ controller, composer, archive, search }) {
  const actions = {
    newChat: () => { controller.newChat(); return true; },
    archive: () => { archive.open(); return true; },
    search: () => { if (!appState.get("currentConversationId")) return false; search.open(); return true; },
    copyLast: () => {
      const last = [...appState.get("messages")].reverse().find((m) => m.role === "assistant" && m.content);
      if (!last) return false;
      copyToClipboard(last.content);
      showToast(t("Last answer copied"));
      return true;
    },
    focusComposer: () => { composer.textarea.focus(); return true; },
    captureWindow: () => { composer.captureWindow(); return true; },
  };
  document.addEventListener("keydown", (event) => {
    const inDialog = dialogLayer().childElementCount > 0;
    if (event.key === "Escape") {
      if (inDialog || escapeTaken(event, composer.textarea)) return;
      if (appState.get("busy")) controller.stop();
      else if (composer.editMessageId) composer.cancelEditing();
      return;
    }
    if (!inDialog && isHelpKey(event)) { event.preventDefault(); openShortcutsHelp(); return; }   // "?": the shortcuts
    const bindings = effectiveBindings(appState.get("preferences").keybindings);
    for (const [id, combo] of Object.entries(bindings)) {
      if (!eventMatches(event, combo)) continue;
      // A plain key ("/") never steals the typing: only with the focus on the page and no dialog open
      if (isPlainCombo(combo) && (inDialog || document.activeElement !== document.body)) return;
      if ((actions[id] || lazyAction(id))()) event.preventDefault();
      return;
    }
  });
  // the skip link of index.html: past the sidebar straight into the message box
  document.getElementById("skip-to-message")?.addEventListener("click", (event) => {
    event.preventDefault();
    composer.textarea.focus();
  });
  composer.textarea.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowUp" || composer.textarea.value || appState.get("busy")) return;
    const lastUser = [...appState.get("messages")].reverse().find((m) => m.role === "user");
    if (lastUser) {
      event.preventDefault();
      controller.editMessage(lastUser, lastUser.content);
    }
  });
}

/** "CarlEgid" switch: continuous listening for the wake word. */
function enableWakeWord(client, controller) {
  const listener = new WakeWordListener(client, () => controller.onWakeWord(listener));
  listener.onError = (message) => { showToast(message, { error: true }); appState.setPreference("wakeWord", false); };
  const apply = async () => {
    const wanted = appState.get("preferences").wakeWord && appState.get("config")?.wake_word && !appState.get("companionMicOff");
    if (wanted && !listener.active) {
      try {
        await listener.start();
        if (listener.active) showToast(t("I am listening: say \"Ehi {assistant}\" and then your request", { assistant: "CarlEgid" }));
      } catch (error) {
        showToast(t("Microphone not available: {error}", { error: error.message }), { error: true });
        appState.setPreference("wakeWord", false);
      }
    } else if (!wanted && listener.active) {
      listener.stop();
    }
  };
  for (const key of ["preferences", "config", "companionMicOff"]) appState.on(key, apply);   // the avatar's mic off: none
}

/** "Temporary" button: the next chat is neither saved in the history nor used for the memories. Returns the toggle. */
function enableTemporaryChat(controller) {
  const button = document.getElementById("temporary-chat");
  const render = (on = Boolean(appState.get("temporaryChat"))) => {
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", String(on));       // the state for screen readers, not only a colour
  };
  const toggle = async () => {
    if (appState.get("currentConversation")?.temporary) controller.client.deleteConversation(appState.get("currentConversationId")).catch(() => {});   // leaving it ends it
    appState.set({ temporaryChat: !appState.get("temporaryChat") });
    render();
    await controller.newChat();
  };
  button.addEventListener("click", toggle);
  render();
  return toggle;
}

// ---------------------------------------------------------------------------
// Startup
// ---------------------------------------------------------------------------

/**
 * Shared chat opened from a read-only link (#/s/<token>): only the conversation is shown,
 * with no sidebar, composer or tools, and without signing in.
 */
async function showSharedConversation(client, token) {
  document.body.classList.add("shared-mode");
  const chatView = new ChatView({ client, avatarUrl: FRAMEWORK_AVATAR, onOpenCanvas: () => {}, onOpenPreview: () => {}, onImageClick: openLightbox },
    { onSuggestion: () => {}, onEditMessage: null });
  const column = document.getElementById("chat-column");
  try {
    const shared = await client.sharedConversation(token);
    document.title = `${shared.title} · CarlEgid`;
    chatView.renderMessages(shared.messages, { pendingAnswer: true });
    column.prepend(el("div.shared-banner", {}, [
      el("strong", { text: shared.title }),
      el("span.muted", { text: shared.shared_by ? t("Chat shared by {name} (read only)", { name: shared.shared_by }) : t("Shared chat (read only)") }),
      copySharedButton(client, token),
    ]));
  } catch (error) {
    column.replaceChildren(el("div.welcome", {}, [el("h1", { text: t("Shared chat not available") }), el("p", { text: error.message })]));
  }
}

/** Back from the sign-in page of a remote MCP connector, a native one or the mail account (OAuth): code + state posted with this session. */
async function completeMcpSignIn(client) {
  const params = new URLSearchParams(location.search);
  const keys = [MCP_OAUTH_PENDING, CONNECTOR_OAUTH_PENDING, MAIL_OAUTH_PENDING];
  let pending = [null, null, null];
  try { pending = keys.map((key) => sessionStorage.getItem(key)); } catch (_) { /* storage not available */ }
  const [, connector, mail] = pending;
  if (!pending.some(Boolean) || !params.has("state") || !(params.has("code") || params.has("error"))) return;
  try { keys.forEach((key) => sessionStorage.removeItem(key)); } catch (_) { /* storage not available */ }
  history.replaceState(null, "", location.pathname + location.hash);     // the code never stays in the address bar
  try {
    if (mail) return showToast(t("Signed in: {name}", { name: (await completeMailSignIn(client, params)).label }));
    const result = connector ? (await completeConnectorSignIn(client, params)).connector
      : await client.completeMcpOAuth(params.get("state"), params.get("code") || "", params.get("error") || "");
    showToast(t("Signed in: {name}", { name: connector ? result.label : result.server }));
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

async function main() {
  startAppearance();                    // theme, contrast, accent, font, text size, motion, wallpaper (UNS-20)
  // Language: the saved choice, otherwise the browser's language, otherwise the keyboard layout, otherwise English
  await setLanguage(await chooseLanguage(appState.get("preferences").language));
  translateStaticPage();
  const runtime = await loadRuntimeConfig();
  const client = await claimLocalSession(new EngineClient(runtime.engine_url, runtime.engine_direct_url));   // SEC-16b
  appearanceEngine(client);              // the Earth wallpaper can fetch its live data before any sign-in
  setEngineBaseUrl(client.baseUrl);
  setTokenDecorator((url) => client.withToken(url));
  const sharedLink = location.hash.match(SHARED_HASH_PATTERN);
  if (sharedLink) {
    await showSharedConversation(client, sharedLink[1]);
    return;
  }
  completeMcpSignIn(client); completeOidcSignIn(client);   // FEAT-20: back from the identity provider
  if (new URLSearchParams(location.search).has("mcp_approve")) {   // MCPP-C4: an MCP client asks the owner (OAuth)
    import("./components/mcp_approval.js").then((m) => m.showMcpApproval(client)).catch(() => {});
  }

  // --- components -------------------------------------------------------
  const canvas = new CodeCanvas(client, openLightbox);
  // Media player next to the chat (play_media, videos of show_to_user): it survives messages and chat switches
  const mediaPlayer = new MediaPlayer({ client, toast: (text) => showToast(text) });
  canvas.mediaPlayer = mediaPlayer;
  setPreviewHandler((preview) => canvas.openPreview(preview));
  setHtmlPreviewHandler((code, language) => canvas.openHtmlPreview(code, language));
  const permissions = new PermissionDialog(client);
  const voiceOutput = new VoiceOutput(client, () => appState.get("preferences").voice || appState.get("config")?.default_voice);
  voiceOutput.getConversationId = () => appState.get("currentConversationId");   // the chat's reading speed
  const voiceInput = new VoiceInput(client);
  const companion = new CompanionController({ client, voiceOutput, voiceInput });   // the companion window, the top bar's living form
  const modelSelector = new ModelSelector(client);
  new SteeringSlider(client, modelSelector);        // live steering scale, only for steered models (engine/llm/activation_steering)
  const toolbar = new Toolbar();
  const memoryPanel = new MemoryPanel(client);

  let controller = null;
  const turnContext = {
    client,
    avatarUrl: FRAMEWORK_AVATAR,
    onOpenCanvas: (code, language) => canvas.open(code, language),
    onOpenPreview: (preview) => canvas.openPreview(preview),
    onImageClick: openLightbox,
    onRegenerate: (options) => controller.regenerate(options), onContinue: () => controller.continueAnswer(),
    onChoice: (option) => controller.send({ text: option }),
    onApprovePlan: (text) => controller.approvePlan(text),        // plan mode: "Approve and run" on a plan card
    onSelectBranch: (messageId, position) => controller.selectBranch(messageId, position),
    onEditImage: (file) => openMaskEditor(file, client, () => controller.reloadConversation(appState.get("currentConversationId"))),
    onVideoAction: (file, mode) => openVideoActionDialog(file, client, mode, () => controller.reloadConversation(appState.get("currentConversationId"))),
    onSpeak: (text) => controller.toggleSpeak(text),
    onRate: (messageId, rating, comment) => controller.rateMessage(messageId, rating, comment),
    onSelectVariant: (messageId, position) => controller.selectVariant(messageId, position),
    onDelete: (messageId, role) => controller.deleteMessage(messageId, role),     // the bin under a message
    // "Turn into automation" under an answer: proposal from the current chat
    onAutomate: () => openAutomationProposal(client, appState.get("currentConversationId"),
      { onOpenConversation: (id) => controller.openConversation(id) }),
    // Changes of the turn (accept / reject per hunk, "/changes"): from the verification card
    onOpenChanges: () => panels.changes && panels.changes.open(),
    // Run page of a turn (timeline, task state, Reproduce): from the turn footer, verification and delivery cards
    onOpenRun: ({ messageId, runId }) => openRunView({ client, onOpenCanvas: (code, language) => canvas.open(code, language),
      onOpenConversation: (id) => controller.openConversation(id), onSend: (text) => controller.send({ text }) }, { conversationId: appState.get("currentConversationId"), messageId, runId }),
  };
  // Name of a fork of the open chat ("Budget (fork)"); null for an untitled chat (the engine keeps it untitled)
  const forkTitle = () => {
    const title = appState.get("currentConversation")?.title;
    return title && !isDefaultTitle(title) ? t("{title} (fork)", { title }) : null;
  };
  turnContext.onFork = (messageId) => controller.forkFrom(messageId, forkTitle());   // "Continue in a new chat from here"
  // "@file:" / "@folder:" of the message box: only in a chat with a project folder, for the owner (the engine reads it)
  const fileMentions = {
    available: () => Boolean(appState.get("currentConversation")?.code_folder) && appState.get("config")?.access?.owner !== false,
    suggest: async (kind, query) => (await client.mentionSuggestions(appState.get("currentConversationId"), kind, query)).items || [],
    resolve: (text) => client.resolveMentions(appState.get("currentConversationId"), text),
  };
  const fileKindMentions = () => (fileMentions.available() ? FILE_MENTION_KINDS.map((item) => ({
    id: item.kind, label: item.kind, description: item.description, run: () => composer.setText(`@${item.kind}:`),
  })) : []);
  let toggleTemporary = null;                               // set below, once the controller exists
  const panels = {};                                        // the panels the "/" commands open (filled below)
  const composer = new Composer({
    client,
    onSend: (message) => controller.send(message),
    onStop: () => controller.stop(),
    onMicrophone: () => controller.toggleMicrophone(),
    onVoiceNote: () => controller.recordVoiceNote(),          // phone: record, transcribe and send at once
    onRecord: () => import("./components/record_mode.js").then((m) => m.openRecordMode({    // meetings and lectures
      client, ensureConversation: () => controller.ensureConversation(), onOpenPreview: (preview) => canvas.openPreview(preview) })),
    onVoiceMode: () => controller.toggleVoiceMode(),
    ensureConversation: () => controller.ensureConversation(),
    // "@" menu: the custom agents of the user (and of the chat's open project), then CarlEgid's domain agents this user
    // may use and its roles, loaded by refreshLibrary below, and "@file:" / "@folder:" with a project folder
    agents: () => allAgentMentions(appState, (text) => composer.setText(text)).concat(fileKindMentions()),
    fileMentions,
    // "/" menu: computed when it opens, so every component below exists by then
    commands: () => slashCommands({
      controller, composer, modelSelector, panels, templates: REQUEST_TEMPLATES,
      savedPrompts: () => appState.get("savedPrompts") || [],
      chatModels: () => modelSelector.chatModels(),
      toggleTemporary: () => toggleTemporary && toggleTemporary(),
      share: (conversation) => openShareDialog(client, conversation),
      copy: copyToClipboard,
      client, projectsBar, forkTitle,
    }),
  });
  const chatView = new ChatView(turnContext, {
    onSuggestion: (text) => composer.setText(text),
    onEditMessage: (message, text) => controller.editMessage(message, text),
  });
  let archive = null;
  const sidebar = new Sidebar(client, {
    onOpenArchive: () => archive.open(),
    onNewNamedChat: () => askChatName((name) => controller.newChat({ title: name })),
    onTemporaryChat: () => toggleTemporary && toggleTemporary(),      // 8e: the chip shows only while it is on
    // The archive button's tooltip names the user's own combination when they changed it (Settings > Interface)
    archiveShortcut: () => {
      const keys = effectiveBindings(appState.get("preferences").keybindings).archive;
      return keys === "Ctrl+K" ? archiveShortcut() : keys;
    },
    onShare: (conversation) => openShareDialog(client, conversation),
    onTrace: (conversation) => openTraceDialog(client, conversation),          // per-chat trace mode (owner)
    onTools: (conversation) => openChatToolboxDialog(client, conversation),    // the chat's own tool groups (I217 M4)
    onOpenInNewTab: (conversation) => window.open(chatTabUrl(conversation.id), "_blank", "noopener"),
    onImportTaskState: () => importTaskStateDialog(client, (conversationId) => { window.location.hash = `#/c/${conversationId}`; }),
    onAutomate: (conversation) => openAutomationProposal(client, conversation.id, { onOpenConversation: (id) => controller.openConversation(id) }),
    onSelect: (id) => controller.openConversation(id),
    commands: () => composer.handlers.commands(),       // the command palette (UNS-19): the "/" commands as they are now
    onNewChat: () => controller.newChat(),
    onDeleted: (id) => { if (appState.get("currentConversationId") === id) controller.newChat(); },
  });
  controller = new ChatController({
    client, chatView, composer, sidebar, canvas, permissions, voiceInput, voiceOutput, modelSelector,
  });
  controller.mediaPlayer = mediaPlayer;
  // Agenti: grey idle, green while agents run (the count opens the agents map, the caret their list), red when blocked
  controller.agentsBadge = new AgentsBadge(document.getElementById("agents-badge"), { client, controller });
  // Memory clock of the chat bar; a chat just opened also gets its last known context fill in the meter
  new MemoryClock(client, composer.memoryClock, { onContext: (usage) => controller.updateContextMeter(usage) });
  new WebActivity(client, document.getElementById("web-activity"), document.getElementById("mcp-web"));   // WEB, MCP-W
  // The Model pill next to the attach button (the side opposite the microphone): grey off, green loaded / in use
  composer.powerSlot.append(new ModelPill({ client, currentModel: () => controller.currentModel() }).element);
  // The R button of the remote control (Telegram) after it: grey off, green on; the first click opens the setup
  const remoteSwitch = new RemoteControlSwitch({ client });
  composer.powerSlot.append(remoteSwitch.element);
  // Status line under the box (Settings > Interface: which items; none = hidden): it follows the chat events
  const statusBar = new StatusBar({ client, element: document.getElementById("status-bar") });
  controller.eventObservers = [(event) => statusBar.observe(event), (event) => companion.observeChat(event)];
  mediaPlayer.restore();                          // the player of the last session comes back paused
  // Camera mode: with the camera on, every message carries the current frame
  const cameraMode = new CameraMode({ client, controller, composer, voiceOutput });
  // Screen sharing (desktop browsers): the same mode with the shared screen as the source; both may be on at once
  const screenMode = new ScreenMode({ client, controller, composer, voiceOutput });
  controller.cameraAttach = async (text, attachments) => screenMode.attachFrame(text, await cameraMode.attachFrame(text, attachments));
  controller.onCameraRequest = (card) => cameraMode.answerRequest(card);   // CarlEgid asks to look through the camera
  appState.on("preferences", arrangeComposer(composer).refresh);           // 8e: mic + voice menu, camera, + menu
  const codeProject = new CodeProject(client, () => controller.ensureConversation());
  codeProject.render(); const desktopChip = (config) => { if (config?.desktop_agent) import("./components/desktop_chip.js").then((m) => m.startDesktopChip(client, () => controller.ensureConversation(), controller)).catch(() => {}); }; desktopChip(appState.get("config")); appState.on("config", desktopChip);   // DESK-02: the module only with desktop_agent on
  const settingsPanel = new SettingsPanel(client, () => toolbar.render());
  // After signing in/out: restart from a new chat with the history of the current user
  const projectsBar = new ProjectsBar(client, {
    onEnter: async (projectId) => { appState.set({ currentProjectId: projectId }); await controller.newChat(); await sidebar.reload(); },
    onLeave: async () => { appState.set({ currentProjectId: null }); await controller.newChat(); await sidebar.reload(); },
  });
  const accountPanel = new AccountPanel(client, async () => {
    appState.set({ currentProjectId: null, config: await client.config() });   // the role changes what can be done
    applyFeatures(appState.get("config"));
    await controller.newChat();
    await Promise.all([sidebar.reload(), projectsBar.reload()]);
  });
  accountPanel.render();
  const activityPanel = new ActivityPanel(client, (conversationId) => controller.openConversation(conversationId));
  const documentsPanel = new DocumentsPanel(client);
  const chatSearch = new ChatSearch(chatView.column);
  // Chat archive: opening a search hit scrolls to the matching message and highlights the words found
  archive = new ChatArchive(client, {
    onOpen: async (conversationId, match) => {
      await controller.openConversation(conversationId);
      sidebar.collapseOnMobile();
      if (match && appState.get("currentConversationId") === conversationId) {
        await chatView.drawn;                     // a long chat draws its older turns after the latest ones
        chatView.unstick();                       // the hit is shown, not the bottom
        requestAnimationFrame(() => chatSearch.focusMessage(messageElement(chatView.column, match), match.term));
      }
    },
    onNewNamedChat: (name) => controller.newChat({ title: name }),
    onChanged: () => sidebar.reload(),
  });
  toggleTemporary = enableTemporaryChat(controller); enableTemporaryDelete(controller);   // CANC: only in a temporary chat
  enableWakeWord(client, controller);

  document.getElementById("open-memory").addEventListener("click", () => memoryPanel.open());
  // The Skills page (SKC-1): installed skills, the Skill Creator, import / export, official catalogs; loaded on click
  document.getElementById("open-skills").addEventListener("click", () => import("./components/skill_editor_page.js")
    .then(({ openSkillsPage }) => openSkillsPage(client, { conversationId: appState.get("currentConversationId") || null }))
    .catch((error) => showToast(error.message, { error: true })));
  document.getElementById("open-documents").addEventListener("click", () => documentsPanel.open());
  const userActionsPanel = new UserActionsPanel(client);     // "To do for you (N)": the user's own to-do list
  const changesPanel = new ChangesPanel(client, () => appState.get("currentConversationId"));
  const trashPanel = new TrashPanel(client);              // approved deletes, recoverable ("/trash", deletion guard card)
  // Library page (custom agents, saved prompts, recipes): "/library"; a recipe run opens its chat
  const libraryPanel = new LibraryPanel({ client, composer, onOpenConversation: (id) => controller.openConversation(id),
    onChanged: async () => appState.set({ profiles: await client.profiles() }) });
  Object.assign(panels, { documents: documentsPanel, memory: memoryPanel, settings: settingsPanel, archive, changes: changesPanel,
    remote: { open: () => openRemoteControlSetup(client, () => remoteSwitch.refresh()) },
    search: chatSearch, userActions: userActionsPanel, library: libraryPanel, trash: trashPanel });
  // The "@" agents depend on the chat's open project: read again when the chat changes (one small request)
  const refreshLibrary = () => {
    if (!featureOn(appState.get("config"), "agents")) return;   // not in this profile (I217): no library to read
    client.agents(appState.get("currentConversationId"))
      .then((data) => appState.set({ agents: data.agents, domainAgents: data.domain_agents || [],
        builtInAgents: data.built_in || [], roleAgents: data.roles || [] })).catch(() => {});
    client.savedPrompts().then((items) => appState.set({ savedPrompts: items })).catch(() => {});
  };
  appState.on("currentConversationId", refreshLibrary);
  document.getElementById("open-settings").addEventListener("click", () => settingsPanel.open());
  enableShortcuts({ controller, composer, archive, search: chatSearch });
  enableScrollToBottom(chatView);
  // A #/c/<id> link pasted in the address bar opens that chat
  window.addEventListener("hashchange", () => {
    const linked = location.hash.match(CONVERSATION_HASH_PATTERN);
    if (linked && linked[1] !== appState.get("currentConversationId")) controller.openConversation(linked[1]);
  });

  // --- initial data -----------------------------------------------------
  chatView.showWelcome();
  toolbar.render();
  monitorEngine(client);
  setInterval(() => monitorEngine(client), HEALTH_CHECK_INTERVAL_MS);
  try {
    await accountPanel.restoreSession();
    appState.set({ config: await client.config() });
    applyFeatures(appState.get("config"));
    if (appState.get("config").access?.login_required && !appState.get("user")) {
      await accountPanel.requireLogin();                       // connection from the network: an account is needed
      appState.set({ config: await client.config() });
      applyFeatures(appState.get("config"));
    }
    showUserInTitle(appState.get("user"));                    // the tab with his name
    showAiDisclosure(appState.get("config")); showVersion(appState.get("config"));   // GR11 (network users); the version, stale page warned
    const updateNotice = (config) => { if (config?.update_notice) import("./components/update_notice.js").then((m) => m.showUpdateNotice(config.update_notice)).catch(() => {}); }; updateNotice(appState.get("config")); appState.on("config", updateNotice);   // FEAT-2 (updates.notify on): the module only when the saved check says so
    appState.set({ profiles: await client.profiles() });
    client.outputStyles().then((items) => appState.set({ outputStyles: items })).catch(() => {});
    if (featureOn(appState.get("config"), "knowledge")) {
      client.knowledgeCollections().then((items) => appState.set({ knowledgeCollections: items })).catch(() => {});
    }
    refreshLibrary();
    chatView.showWelcome();
    await Promise.all([modelSelector.reload(), sidebar.reload(), projectsBar.reload()]);
    activityPanel.startPolling();
    // several chats open at once: this tab reports its chat (a callback CarlEgid wrote here redraws it)
    startChatLinks({ client, chatView, onCallback: (conversationId) => controller.reloadConversation(conversationId) });
    maybeOpenFirstRunGuide(client);       // first start without any chat model: the model guide (never downloads)
    afterStartAppearance(client);         // the look kept per user (read when idle) and its first-start step
    const linked = location.hash.match(CONVERSATION_HASH_PATTERN);
    const hashCommand = location.hash.match(COMMAND_HASH_PATTERN)?.[1];
    if (linked) {
      await controller.openConversation(linked[1]);
    } else {
      // After a reboot: the chat CarlEgid was working on when it was interrupted reopens by itself (crash-safe resume)
      const interrupted = await interruptedChatToReopen(client);
      if (interrupted) await controller.openConversation(interrupted);
    }
    if (HASH_COMMANDS.includes(hashCommand)) {
      const command = composer.handlers.commands().find((item) => item.id === hashCommand);
      if (command && (!command.available || command.available())) command.run("");
    }
    startInstallableApp({ newChat: () => controller.newChat(), composer, runtime });   // RG-11: a share from the phone (#/share/<id>)
  } catch (error) {
    // the certificate help only when the engine is another address than the page (never a loop on any TypeError)
    if (runtime.engine_url.startsWith("https:") && error instanceof TypeError && !runtime.engine_url.startsWith(location.origin)) explainEngineCertificate(runtime.engine_url);
    else showToast(t("Engine not reachable at {url}: start it with scripts/launch/start_carlegid.sh", { url: runtime.engine_url }), { error: true });
  }
}

registerAppWorker();          // installable app: the service worker lets the interface be opened as an application

main();
