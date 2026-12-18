/**
 * Views of the conversation turns.
 *
 *  UserTurnView       bubble of the user with attachments and actions (copy, edit, delete)
 *  AssistantTurnView  answer of CarlEgid: a sequence of "segments" (one segment
 *                     for each step of the agent) with reasoning, Markdown text,
 *                     tool steps, produced files and actions (copy, read aloud, regenerate, delete)
 *
 * The same views are used both for streaming and for redrawing the history.
 */

import { copyToClipboard, el, icon } from "../utils/dom.js";
import { appendQueuedActions } from "../queued_messages.js";
import { ICONS } from "../utils/icons.js";
import { imageSource } from "../utils/photo_files.js";
import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { enhanceCodeBlocks, isSafeHttpUrl, renderMarkdown } from "../utils/markdown.js";
import { formatTime } from "../utils/dates.js";
import { appendToOpenCode, openCodeOf, stableBoundary } from "../utils/stream_markdown.js";
import { openDialog } from "./dialog.js";
import { renderArenaCard } from "./arena_card.js";
import { renderProposalCard } from "./proposal_card.js";
import { renderChoiceCard } from "./choice_card.js";
import { renderUserActionCard } from "./user_actions_panel.js";
import { renderPickUpCard } from "./pick_up_card.js";
import { renderTeamCard } from "./team_card.js";
import { renderGitCard } from "./git_card.js";
import { renderPlanCard } from "./plan_card.js";
import { renderReviewAttachment } from "./review_comments.js";
import { isMidiFileName, renderAudioAttachment } from "./audio_attachment.js";
import { COMMAND_SYMBOLS, commandLabel } from "./media_player.js";
import { TodoPanel } from "./todo_panel.js";
import { renderVerificationCard } from "./verification_card.js";
import { renderIntentCard } from "./intent_card.js";
import { renderExpertCard, showCloudBadge } from "./expert_card.js";
import { renderDeliveryReport } from "./run_view.js";
import { isMeshFileName, model3dPreview, routeNotice } from "./model3d_viewer.js";
import { citationMap, markUnsupported, renderEvidenceCard } from "./evidence_card.js";
import { ActivityLine, thoughtSummary, turnFooter } from "./activity_line.js";
import { CodeRender, OPEN_DIFF_ROWS, diffStatElement, fillToolOutput, renderCodeView, summaryDecoration } from "./code_view.js";
import { originLabel, userMessageOrigin } from "./user_origin.js";
import { actionButton, artifactOfferButton, deleteButton, replayButton } from "./message_buttons.js";

// Prefix of a user message sent while the agent was working (components/user_origin.js)
export { INTERJECTION_PREFIXES } from "./user_origin.js";

// Marker appended to an interrupted answer: the current one and the legacy Italian one of existing chats
const INTERRUPTED_MARKERS = ["*[answer interrupted]*", "*[risposta interrotta]*"];

/** Readable names of the tools shown in the agent steps (translated with t() where they are shown). */
const TOOL_LABELS = {
  web_search: mark("Searching the web"), fetch_webpage: mark("Reading a web page"), download_file: mark("Downloading a file"),
  look_at_image_url: mark("Looking at an image from the web"), check_links: mark("Checking links"),
  run_python: mark("Running a Python script"),
  run_shell: mark("Running a shell command"), install_package: mark("Installing libraries"),
  list_directory: mark("Listing a folder"), read_file: mark("Reading a file"), write_file: mark("Writing a file"),
  open_path: mark("Opening on the desktop"), inspect_file: mark("Inspecting a file"), extract_archive: mark("Extracting an archive"),
  create_document: mark("Creating a document"), create_spreadsheet: mark("Creating an Excel sheet"),
  compile_latex: mark("Compiling LaTeX"), list_fonts: mark("Listing the fonts"),
  look_through_camera: mark("Opening your camera"),
  speak_replies: mark("Turning voice replies on"),
  take_screenshot: mark("Taking a screenshot of the desktop"), mouse_click: mark("Clicking the mouse"),
  keyboard_type: mark("Typing text"), keyboard_key: mark("Pressing keys"), system_volume: mark("Adjusting the system volume"),
  hardware_sensors: mark("Reading the computer's temperatures"), analyze_image: mark("Analysing an image"),
  generate_image: mark("Generating an image"), generate_video: mark("Generating a video"),
  extend_video: mark("Extending a video"), add_audio_to_video: mark("Adding audio to a video"),
  text_to_audio: mark("Synthesising audio"), send_email: mark("Sending an email"), read_email: mark("Reading the email"),
  ask_model: mark("Consulting another model"), delegate_task: mark("Delegating to a specialist"),
  delegate_parallel: mark("Agents in parallel"), list_agents: mark("Listing the available agents"),
  update_working_memory: mark("Updating the working memory"),
  remember: mark("Saving a memory"), recall: mark("Searching the memories"), forget: mark("Forgetting a memory"),
  edit_file: mark("Editing a file"), multi_edit: mark("Editing a file in several places"),
  search_code: mark("Searching the code"), find_files: mark("Finding files"), run_tests: mark("Running the tests"),
  file_outline: mark("Reading the structure of the code"), code_navigation: mark("Navigating the code"),
  lookup_api: mark("Looking up the API documentation"), shell_session: mark("Working in the terminal"),
  summarize_document: mark("Summarising a document"), analyze_video: mark("Analysing a video"),
  show_data: mark("Showing the data"),
  search_conversations: mark("Searching the past conversations"), load_instructions: mark("Loading specialised instructions"),
  ask_user: mark("Asking you a question"), open_project: mark("Opening a project"), undo_changes: mark("Undoing the changes"),
  try_candidates: mark("Trying several versions"),
  update_todos: mark("Updating the todo list"),
  add_user_action: mark("Adding to your to-do list"), list_user_actions: mark("Reading your to-do list"),
  arena: mark("Arena: several isolated attempts"),
  team_task: mark("Team task: explorer, implementers, tester, reviewer"),
  project_knowledge: mark("Proposing project knowledge"),
  git_start_branch: mark("Creating a work branch"), git_commit_plan: mark("Planning the commits"),
  git_commit_changes: mark("Committing"), git_push: mark("Pushing the branch"), changelog_entry: mark("Updating the changelog"),
  forge_issue: mark("Reading the issue"), forge_pr: mark("Working on the pull request"), forge_ci: mark("Checking the CI"),
  forge_review: mark("Reading the review comments"), mod_create: mark("Drafting an interface mod"),
};

const STREAM_RENDER_INTERVAL_MS = 60;
const TAIL_COLOUR_BUDGET_MS = STREAM_RENDER_INTERVAL_MS / 4;

// ---------------------------------------------------------------------------
// Attachments
// ---------------------------------------------------------------------------

export function renderAttachment(file, client, onImageClick, onOpenPreview, onChoice, onEditImage, onVideoAction) {
  if (file.kind === "choices") { const card = renderChoiceCard(file, onChoice); if (card) return card; }   // ask_user: choice_card.js
  if (file.kind === "choices" || file.kind === "suggestions") {
    // Answers proposed by CarlEgid (ask_user) or follow-up suggestions: a click sends them as a message
    return el(`div.choice-chips${file.kind === "suggestions" ? ".suggestion-chips" : ""}`, {},
      (file.options || []).map((option) => el("button.choice-chip", { text: option, onclick: () => onChoice && onChoice(option) })));
  }
  if (file.kind === "voice_replies") {
    const text = file.enabled === false ? t("Voice replies off") : (file.count ? t("Voice replies on for the next {count} answers", { count: file.count }) : t("Voice replies on"));
    return el("div.muted.voice-replies-card", { text: `🔊 ${text}` });
  }
  if (file.kind === "camera_request") return el("div.muted.camera-request-card", { text: t("CarlEgid looked through your camera") });
  if (file.kind === "memory_photo") {
    // "Remember where I put this": the photo of the memory (served to its owner only; ?token= for the <img>)
    const source = String(file.url || "").startsWith("/api/memory/") ? client.withToken(client.url(file.url)) : "";
    const caption = [file.name, file.taken_at, file.place].filter(Boolean).join(" · ");
    const image = el("img.memory-photo", { src: source, alt: caption || t("Photo of the memory"), loading: "lazy" });
    if (onImageClick && source) image.addEventListener("click", () => onImageClick(source));
    return el("figure.memory-photo-card", {}, [image, el("figcaption.muted", { text: caption })]);
  }
  if (file.kind === "arena") return renderArenaCard(file, client);   // Arena / isolated work: apply or discard
  if (file.kind === "team") return renderTeamCard(file, client);     // team task: roles, outcome, changes
  if (file.kind === "proposal") return renderProposalCard(file, client);   // "Make this a rule?" / knowledge diff
  if (file.kind === "user_action") return renderUserActionCard(file, client);   // "Add to your to-do list?" / item added
  if (file.kind === "pick_up") return renderPickUpCard(file, client);   // briefing: "Picking up where you left off"
  if (file.kind === "git") return renderGitCard(file);               // branch / commits / push / PR / CI / review step
  const lazyCards = { research_plan: ["div.research-plan-card", () => import("./research_plan_card.js")], interface_mod: ["div.mod-draft-card", () => import("./interface_mods_card.js")], agent_run: ["div.agent-run-card", () => import("./agent_run_card.js")], replay_comparison: ["div.replay-card", () => import("./replay_card.js")], diagnosis: ["div.scratch-card.diagnosis-card", () => import("./replay_card_diagnosis.js")] };
  if (lazyCards[file.kind]) { const box = el(lazyCards[file.kind][0]); lazyCards[file.kind][1]().then((m) => m.fillCard(box, file, client, onChoice)); return box; }   // RG-9; agent_run: write to a sub-agent at work
  if (file.kind === "deletion_guard") {
    // Deletion guard (engine/security/guards/deletion_runtime.py): what a command deleted without consent was put back
    const card = el("div.scratch-card.deletion-guard-card", {});
    if (file.restored_count) {
      card.append(el("p", { text: t("CarlEgid restored {count} files the command deleted without your consent", { count: file.restored_count }) }),
        el("div.impact-items", {}, (file.restored || []).slice(0, 12).map((path) => el("code", { text: path }))));
    }
    if ((file.trashed || []).length) {
      card.append(el("p.muted", { text: t("{count} approved deletes kept in the Trash (recoverable)", { count: file.trashed.length }) }));
    }
    if ((file.emptied_lost || []).length) {
      card.append(el("p.error-text", { text: t("Emptied and not recoverable by CarlEgid: {files}", { files: file.emptied_lost.slice(0, 6).join(", ") }) }));
    }
    if ((file.failed || []).length) {
      card.append(el("p.error-text", { text: t("Could not be restored: {files}", { files: file.failed.slice(0, 6).join(", ") }) }));
    }
    card.append(el("div.choice-chips", {}, [el("button.choice-chip", { text: t("Open the Trash"),
      onclick: () => document.dispatchEvent(new CustomEvent("carlegid:open-trash")) })]));
    return card;
  }
  if (file.kind === "scratch") {
    // Throwaway probes the agent left in the project (engine/coding/workspace/scratch.py): one click asks to move or delete them
    const files = (file.files || []).join(", ");
    const card = el("div.scratch-card", {}, [
      el("p.muted", { text: t("These new files look like throwaway probes: move them to the scratch folder or delete them?") }),
      el("div.impact-items", {}, (file.files || []).map((name) => el("code", { text: name }))),
    ]);
    card.append(el("div.choice-chips", {}, [
      el("button.choice-chip", { text: t("Move to scratch"), onclick: () => onChoice && onChoice(
        t("Move these probe files to the scratch folder {folder}: {files}", { folder: file.scratch || "", files })) }),
      el("button.choice-chip", { text: t("Delete them"), onclick: () => onChoice && onChoice(t("Delete these probe files: {files}", { files })) }),
      el("button.choice-chip", { text: t("Keep them"), onclick: () => card.remove() }),
    ]));
    return card;
  }
  if (file.kind === "localization") {
    // Fault localization of a bug / feature turn (engine/coding/analysis/localization/): where the agent starts reading
    const rows = (file.items || []).length ? file.items.map((item) => [
      item.end > item.start ? `${item.path}:${item.start}-${item.end}` : `${item.path}:${item.start}`,
      `${item.symbol ? `(${item.symbol}) ` : ""}${item.reason || ""}`,
    ]) : (file.files || []).map((item) => [item.path, (item.reasons || []).join(", ")]);
    return el("div.scratch-card.localization-card", {}, [
      el("p.muted", { text: t("Where to start (fault localization)") }),
      el("div.impact-items", {}, rows.map(([where, why]) => el("div", {}, [el("code", { text: where }), el("span.muted", { text: ` ${why}` })]))),
    ]);
  }
  if (file.kind === "evidence") return renderEvidenceCard(file, client);   // document evidence (searches, excerpts, check)
  if (file.kind === "sources") {   // web sources of the answer: numbered like the [n] citations in the text
    return el("div.source-pills", {}, [el("span.muted", { text: t("Sources") }), ...(file.items || []).map((source) => (
      isSafeHttpUrl(source.url)
        ? el("a.source-pill", { href: source.url, target: "_blank", rel: "noopener noreferrer", title: source.title },
          [el("span.source-number", { text: String(source.n) }), source.domain || source.title])
        : null))]);
  }
  if (file.kind === "media_command") {
    // Instant player command ("pausa", "louder"): executed without a model turn (engine/assistant/media_player.py)
    return el("div.media-command-card", {}, [
      el("span.media-command-symbol", { text: COMMAND_SYMBOLS[file.action] || "♪" }),
      el("span", { text: commandLabel(file.action, file.value) }),
    ]);
  }
  if (file.kind === "location") {
    // Location shared from the phone (geolocation) or a chat channel: a link to the map, nothing is loaded from outside
    const [lat, lon] = [Number(file.lat), Number(file.lon)];
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
    const href = `https://www.openstreetmap.org/?mlat=${lat.toFixed(6)}&mlon=${lon.toFixed(6)}#map=16/${lat.toFixed(6)}/${lon.toFixed(6)}`;
    const accuracy = Number.isFinite(Number(file.accuracy_m)) ? ` (±${Math.round(Number(file.accuracy_m))} m)` : "";
    return el("a.attachment-file.location-card", { href, target: "_blank", rel: "noopener noreferrer" }, [
      el("span.file-icon", { text: "📍" }),
      el("span.file-meta", {}, [el("strong", { text: file.label || t("Location") }), el("small", { text: `${lat.toFixed(5)}, ${lon.toFixed(5)}${accuracy}` })]),
    ]);
  }
  if (file.kind === "channel") return null;            // "via Telegram": shown in the label of the user turn
  if (file.kind === "review" || file.kind === "review_comments") return renderReviewAttachment(file, onChoice);   // findings, diff comments
  if (file.kind === "context") {             // editor context of an @ mention in VS Code: a chip, the text as tooltip
    return el("span.attachment-file.context-chip", { title: String(file.text || "").slice(0, 600) }, [
      el("span.file-icon", { text: "@" }),
      el("span.file-meta", {}, [el("strong", { text: `${file.name || "@context"} ${file.label || ""}`.trim() })]),
    ]);
  }
  if (file.kind === "model3d" || (file.kind === "preview" && file.preview_kind === "model3d")) {
    // A 3D model made or inspected by CarlEgid: the interactive viewer opens in the panel on the right
    const preview = file.kind === "preview" ? file : model3dPreview(file);
    return el("button.attachment-file.preview-chip.model3d-chip", { onclick: () => onOpenPreview && onOpenPreview(preview), title: t("Open in 3D viewer") }, [
      el("span.file-icon", { text: "3D" }),
      el("span.file-meta", {}, [el("strong", { text: file.name || file.title }), el("small", { text: t("Open in 3D viewer") }), routeNotice(file)]),
    ]);
  }
  if (file.kind === "preview") {
    return el("button.attachment-file.preview-chip", { onclick: () => onOpenPreview && onOpenPreview(file), title: t("Show in the panel") }, [
      el("span.file-icon", { text: "▶" }),
      el("span.file-meta", {}, [el("strong", { text: file.title }), el("small", { text: t("Show in the panel on the right") })]),
    ]);
  }
  const url = client.fileUrl(file);
  if (file.kind === "image" || file.kind === "model_image") {   // model_image: what read_file showed the model
    const image = el("img", { src: imageSource(file, client), alt: file.name, loading: "lazy" });
    image.addEventListener("click", () => onImageClick(imageSource(file, client)));
    // Brush: paint an area of the image and say what should change there
    const brush = onEditImage && file.id && file.kind === "image" ? el("button.icon-button.image-edit-button", {
      title: t("Edit an area of the image"), "aria-label": t("Edit an area of the image"), onclick: () => onEditImage(file),
    }, [icon(ICONS.edit)]) : null;
    return el("div.attachment-image", {}, [image, brush]);
  }
  if (file.kind === "video") {
    // Extend (continue from the last frame) and Add audio: the results are new videos in the chat
    const actions = onVideoAction && file.id ? el("div.video-actions", {}, [
      el("button.button.small", { text: t("Extend"), title: t("Continue the video from its last frame"), onclick: () => onVideoAction(file, "extend") }),
      el("button.button.small", { text: t("Add audio"), title: t("Add music, ambience or a narration"), onclick: () => onVideoAction(file, "audio") }),
    ]) : null;
    return el("div.attachment-video", {}, [el("video", { src: url, controls: true, preload: "metadata" }), actions]);
  }
  // A MIDI file (uploaded or made by create_midi): the browser cannot play it, so a download plus "Play", which
  // asks the server for a WAV rendering (GET /api/files/{id}/midi.wav, per user)
  if (file.id && isMidiFileName(file.name)) return renderMidiAttachment(file, client);
  if (file.kind === "audio") return renderAudioAttachment(file, url);
  // An attachment of a kind this page does not know yet (newer engine) may have no name: never break the turn
  const extension = (String(file.name || "").split(".").pop() || "file").slice(0, 4);
  const link = el("a.attachment-file", { href: client.fileUrl(file, true), download: file.name, title: file.path }, [
    el("span.file-icon", { text: extension }),
    el("span.file-meta", {}, [el("strong", { text: file.name }), el("small", { text: t("Download") })]),
  ]);
  if (!onOpenPreview || !file.id || !isMeshFileName(file.name)) return link;
  // A 3D mesh (uploaded or produced): next to the download, the interactive viewer of the right panel
  return el("span.attachment-model3d", {}, [link, el("button.button.small.model3d-open", {
    text: t("Open in 3D viewer"),
    onclick: () => onOpenPreview(model3dPreview({ file_id: file.id, file_name: file.name, name: file.name })),
  })]);
}

/** Download link + "Play": the server renders the MIDI file to WAV, played in an audio element under the link. */
export function renderMidiAttachment(file, client) {
  const link = el("a.attachment-file", { href: client.fileUrl(file, true), download: file.name, title: file.path || file.name }, [
    el("span.file-icon", { text: "midi" }),
    el("span.file-meta", {}, [el("strong", { text: file.name }), el("small", { text: t("Download") })]),
  ]);
  const status = el("small.midi-status.muted");
  const root = el("div.attachment-midi", {}, []);
  const play = el("button.button.small.midi-play", {
    text: t("Play"),
    title: t("Listen to a rendering made by the server (a simple synthesizer unless a SoundFont is configured)"),
    onclick: async () => {
      play.disabled = true;
      status.textContent = t("Rendering the audio...");
      try {
        const response = await client.request(`/api/files/${file.id}/midi.wav`);
        const blob = await response.blob();
        const audio = el("audio", { src: URL.createObjectURL(blob), controls: true, autoplay: true });
        status.textContent = "";
        play.remove();
        root.append(audio);
      } catch (error) {
        play.disabled = false;
        status.textContent = t("The MIDI file cannot be played: {error}", { error: error.message });
      }
    },
  });
  root.append(el("span.attachment-model3d", {}, [link, play, status]));
  return root;
}

// ---------------------------------------------------------------------------
// Kind of the turn (conversation / coding) with the optional thumbs (engine/coding/turn/turn_kind_votes.py)
// ---------------------------------------------------------------------------

const TURN_KIND_LABELS = { conversation: mark("Conversation"), coding: mark("Coding") };
const turnKindVoteCache = new Map();                 // chat id -> Promise<{run id: vote}> (one request per chat)

function turnKindVotes(client, conversationId) {
  if (!turnKindVoteCache.has(conversationId)) {
    turnKindVoteCache.set(conversationId, client.request(`/api/runs/${conversationId}/turn-kind-votes`)
      .then((data) => data.votes || {}, () => ({})));
  }
  return turnKindVoteCache.get(conversationId);
}

// ---------------------------------------------------------------------------
// User turn
// ---------------------------------------------------------------------------

/** The badge of an arena run (engine/tools/orchestration/arena.py): several complete attempts, each in its own copy. */
function arenaBadge(name, args) {
  if (name !== "arena" || (args?.action && args.action !== "run")) return null;
  const attempts = Number(args?.attempts) || 0;
  return el("span.tool-badge-arena", {
    text: attempts ? t("Arena · {count} attempts", { count: attempts }) : t("Arena"),
    title: t("Several complete attempts at the task, each in an isolated copy of the project; nothing is applied until you choose"),
  });
}

export class UserTurnView {
  constructor(message, { client, onEdit, onDelete, onImageClick, onSelectBranch, onOpenPreview, pending = false, queued = null }) {
    // Typed while CarlEgid was working, on a chat channel, by another chat or a callback: the note for the model is
    // not shown, a label is (components/user_origin.js)
    const origin = userMessageOrigin(message);
    const { text, fromChat, callback, background } = origin;
    const images = (message.attachments || []).filter((a) => a.kind === "image");
    const others = (message.attachments || []).filter((a) => !["image", "channel", "chat_message", "callback", "background_task"].includes(a.kind));
    this.root = el(`div.turn.turn-user${fromChat || callback || background ? ".from-chat" : ""}`, { "data-message-id": message.id || "" });
    if (images.length || others.length) {
      this.root.append(el("div.user-attachments", {}, [...images, ...others].map((f) => renderAttachment(f, client, onImageClick, onOpenPreview))));
    }
    if (text) this.root.append(el("div.user-bubble", { text, title: message.created_at ? formatTime(message.created_at) : "" }));
    this.label = el("div.muted", { style: "font-size:12px;margin-top:4px", text: pending ? t("Queued: CarlEgid will read it as soon as possible") : originLabel(origin) });
    this.root.append(this.label);

    const actions = appendQueuedActions(el("div.message-actions", {}, [actionButton("copy", t("Copy"), () => copyToClipboard(text))]),
      pending && queued, actionButton);                  // a queued message: "send now" and the bin
    if (onEdit && message.id && !pending && !fromChat && !callback) actions.append(actionButton("edit", t("Edit and resend"), () => onEdit(message, text)));
    const bin = pending ? null : deleteButton(onDelete, message.id, "user");
    if (bin) actions.append(bin);
    if (message.branches && message.branches.total > 1 && onSelectBranch) {
      // The message was edited: < 1/2 > switches between the branches of the conversation
      const { current, total } = message.branches;
      actions.append(el("span.variant-switcher", { title: t("Versions of this message: each one continues the chat in its own way") }, [
        el("button.icon-button", { disabled: current <= 1, onclick: () => onSelectBranch(message.id, current - 1), text: "‹",
          title: t("Previous version"), "aria-label": t("Previous version") }),
        el("span", { text: `${current}/${total}` }),
        el("button.icon-button", { disabled: current >= total, onclick: () => onSelectBranch(message.id, current + 1), text: "›",
          title: t("Next version"), "aria-label": t("Next version") }),
      ]));
    }
    this.root.append(actions);
  }
}

// ---------------------------------------------------------------------------
// Assistant turn
// ---------------------------------------------------------------------------

export class AssistantTurnView {
  /**
   * @param {{client, onOpenCanvas, onImageClick, onRegenerate, onSpeak, avatarUrl}} context
   */
  constructor(context) {
    this.context = context;
    this.segments = [];
    this.toolSteps = new Map();
    this.attachmentIds = new Set();
    this.body = el("div.assistant-body");
    this.attachments = el("div.attachments");
    this.actions = el("div.message-actions");
    this.footer = el("div.turn-footer", { hidden: true });      // "34 s · 2.1k tokens · 12 t/s" (stored with the answer)
    // Kind of the turn in a chat bound to a code folder, with optional thumbs (never required, never asked)
    this.kindLine = el("div.turn-kind", { hidden: true });
    // Run page of the turn (components/run_view.js), next to the statistics once the answer is saved
    this.runButton = context.onOpenRun ? el("button.turn-run-link", { text: t("Run details"), hidden: true, title: t("Timeline, task state and Reproduce for this turn"),
      onclick: () => this.lastMessageId && context.onOpenRun({ messageId: this.lastMessageId }) }) : null;
    this.activityLine = null;                                    // live activity line while the turn streams
    this.root = el("div.turn.turn-assistant", {}, [
      el("img.assistant-avatar", { src: context.avatarUrl, alt: "" }),
      this.body,
    ]);
    this.body.append(...[this.attachments, this.footer, this.kindLine, this.runButton, this.actions].filter(Boolean));
  }

  // ------------------------------------------------------------ live activity (engine/agents/runs/activity/)
  /** "activity" event: updates the line at the bottom of the turn; phase "done" replaces it with the footer. */
  setActivity(activity, onStop = this.context.onStop) {
    if (!activity) return;
    if (activity.phase === "done") {
      this.finishActivity(activity.turn);
      return;
    }
    if (!this.activityLine) {
      this.activityLine = new ActivityLine({ onStop });
      this.body.insertBefore(this.activityLine.root, this.footer);
    }
    this.activityLine.update(activity);
  }

  /** End of the turn (or of following it): the line goes away, the statistics of the answer stay. */
  finishActivity(stats) {
    if (this.activityLine) this.activityLine.destroy();
    this.activityLine = null;
    if (stats) this.setTurnStats(stats);
  }

  setTurnStats(stats) {
    this.turnStats = stats;
    const text = turnFooter(stats, t);
    this.footer.textContent = text;
    this.footer.hidden = !text;
    this.renderTurnKind(stats?.turn_kind); showCloudBadge(this.body, stats?.cloud);   // the cloud step (PC-2.1)
  }

  /** "Conversation" / "Coding" with the thumbs: up = the right kind, down = the wrong one (a labelled example). */
  renderTurnKind(info) {
    this.turnKind = info && TURN_KIND_LABELS[info.kind] ? info : null;
    this.kindLine.hidden = !this.turnKind;
    if (!this.turnKind) return this.kindLine.replaceChildren();
    const conversationId = appState.get("currentConversationId");
    const label = el("span.turn-kind-label", { text: t(TURN_KIND_LABELS[info.kind]), title: info.reason ? t(info.reason) : "" });
    const parts = [label];
    if (info.votes && info.run_id && conversationId && this.context.client && !appState.get("currentConversation")?.read_only) {
      this.kindButtons = {
        up: actionButton("thumbUp", t("Right kind for this message"), () => this.voteTurnKind("up")),
        down: actionButton("thumbDown", t("Wrong kind for this message"), () => this.voteTurnKind("down")),
      };
      this.redoButton = el("button.button.small", { text: t("Redo as coding"), hidden: true,
        title: t("Answer this message again as a coding request"),
        onclick: () => this.context.onRegenerate?.({ turnKind: "coding" }) });
      parts.push(this.kindButtons.up, this.kindButtons.down, this.redoButton);
      turnKindVotes(this.context.client, conversationId).then((votes) => this.showTurnKindVote(votes[info.run_id] || null));
    }
    this.kindLine.replaceChildren(...parts);
  }

  showTurnKindVote(vote) {
    this.turnKindVote = vote;
    if (!this.kindButtons) return;
    for (const [name, button] of Object.entries(this.kindButtons)) button.classList.toggle("active", vote === name);
    // A thumbs down on a Conversation turn: the turn can be answered again as coding (the last turn only)
    this.redoButton.hidden = !(vote === "down" && this.turnKind?.kind === "conversation" && this.canRegenerate
      && this.context.onRegenerate);
  }

  async voteTurnKind(vote) {
    const conversationId = appState.get("currentConversationId");
    const next = this.turnKindVote === vote ? null : vote;          // the same thumb again undoes the vote
    try {
      const reply = await this.context.client.request(
        `/api/runs/${conversationId}/run/${encodeURIComponent(this.turnKind.run_id)}/turn-kind-vote`,
        { method: "PUT", body: { vote: next } });
      const votes = await turnKindVotes(this.context.client, conversationId);
      if (reply.vote) votes[this.turnKind.run_id] = reply.vote; else delete votes[this.turnKind.run_id];
      this.showTurnKindVote(reply.vote || null);
    } catch (error) {
      this.kindLine.append(el("span.error-text", { text: error.message }));
    }
  }

  /** Statistics saved with a message (live at message_end, or from the history). */
  applyMessageStats(message, segment = this.segments[this.segments.length - 1]) {
    const stats = message && message.stats;
    if (!stats) return;
    if (stats.thinking && segment) {
      segment.thinkingStats = stats.thinking;
      if (segment.thinkingLabel) segment.thinkingLabel.textContent = thoughtSummary(stats.thinking, t);
    }
    if (stats.turn) this.setTurnStats(stats.turn);
  }

  // ------------------------------------------------------------ segments
  startSegment(model) {
    const segment = { text: "", thinking: "", model, renderTimer: null };
    segment.thinkingHost = el("div");
    segment.textHost = el("div");
    segment.root = el("div.segment", {}, [segment.thinkingHost, segment.textHost]);
    if (!this.segments.length && model) this.body.prepend(el("div.assistant-model-label", { text: model }));
    this.body.insertBefore(segment.root, this.attachments);
    this.segments.push(segment);
    return segment;
  }

  /** The engine withdrew the segment being streamed (e.g. a copy of the previous answer): it disappears. */
  withdrawSegment() {
    const segment = this.segments.pop();
    if (!segment) return;
    clearTimeout(segment.renderTimer);
    segment.root.remove();
  }

  currentSegment() {
    return this.segments[this.segments.length - 1] || this.startSegment();
  }

  appendToken(text) {
    const segment = this.currentSegment();
    segment.text += text;
    this.scheduleRender(segment, true);
  }

  appendThinking(text) {
    const segment = this.currentSegment();
    segment.thinking += text;
    if (segment.thinkingNode) segment.thinkingNode.appendData(text); else this.renderThinking(segment, true);   // P2-1
  }

  setSegmentContent(segment, content, thinking) {
    if (this.pendingStats) {
      segment.thinkingStats = this.pendingStats.thinking || null;      // stored "Thought for 12 s · 830 tokens"
      this.pendingStats = null;
    }
    segment.text = content || "";
    segment.thinking = thinking || "";
    if (segment.thinking) this.renderThinking(segment, false);
    this.renderText(segment, false);
  }

  /** Closes the segment: final rendering, and returns the code blocks. */
  finishSegment() {
    const segment = this.segments[this.segments.length - 1];
    if (!segment) return [];
    clearTimeout(segment.renderTimer);
    segment.renderTimer = null;
    if (segment.thinkingDetails) segment.thinkingDetails.open = false;
    return this.renderText(segment, false);
  }

  scheduleRender(segment, streaming) {
    if (segment.renderTimer) return;
    segment.renderTimer = setTimeout(() => {
      segment.renderTimer = null;
      this.renderText(segment, streaming);
    }, Math.max(STREAM_RENDER_INTERVAL_MS, 2 * (segment.renderMs || 0)));      // a slow render is spaced out
  }

  renderText(segment, streaming) {
    if (!segment.text.trim()) {
      segment.stream = null;
      segment.textHost.replaceChildren();
      return [];
    }
    if (streaming) return this.renderStreaming(segment);
    segment.stream = null;                 // final rendering: always the whole text, as before
    const markdown = renderMarkdown(segment.text);
    const blocks = enhanceCodeBlocks(markdown, this.context.onOpenCanvas, true);
    if (this.sources) linkCitations(markdown, this.sources);
    segment.textHost.replaceChildren(markdown);
    return blocks;
  }

  /**
   * While streaming only the open tail is parsed again: the blocks before the last safe boundary
   * (utils/stream_markdown.js) are rendered once and kept. The final rendering redoes everything.
   */
  renderStreaming(segment) {
    const text = segment.text;
    let state = segment.stream;
    if (!state || state.length > text.length || !state.root.isConnected) {
      state = segment.stream = { root: el("div.markdown.streaming-cursor"), stable: 0, length: 0, tail: [] };
      segment.textHost.replaceChildren(state.root);
    }
    if (appendToOpenCode(state, text)) return [];      // P2-1: an open plain code block grows in place
    const begun = performance.now();
    state.length = text.length;
    state.tail.forEach((node) => node.remove());
    const boundary = stableBoundary(text, state.stable);
    if (boundary > state.stable) {
      const closed = renderMarkdown(text.slice(state.stable, boundary));
      enhanceCodeBlocks(closed, this.context.onOpenCanvas, true);      // closed blocks no longer change: coloured once
      state.root.append(...closed.childNodes);
      state.stable = boundary;
    }
    const open = renderMarkdown(text.slice(state.stable));
    // The code block being written is coloured too (no flash of plain code when it closes), as long as colouring it
    // stays cheap on this machine: once it takes more than a quarter of the render interval, the rest of the segment
    // streams uncoloured and is coloured when the block closes.
    const colourTail = segment.colourTail !== false;
    const started = performance.now();
    enhanceCodeBlocks(open, this.context.onOpenCanvas, colourTail);
    if (colourTail && open.querySelector("pre > code") && performance.now() - started > TAIL_COLOUR_BUDGET_MS) segment.colourTail = false;
    state.tail = [...open.childNodes];
    state.root.append(...state.tail);
    state.openCode = openCodeOf(state.tail, text.slice(state.stable), state.stable);
    segment.renderMs = performance.now() - begun;
    return [];
  }

  renderThinking(segment, open) {
    if (!segment.thinkingDetails) {
      segment.thinkingText = el("div.thinking-text");
      segment.thinkingLabel = el("span.thinking-label", { text: segment.thinkingStats ? thoughtSummary(segment.thinkingStats, t) : t("Reasoning") });
      segment.thinkingDetails = el("details.thinking-block", { open }, [el("summary", {}, [icon(ICONS.brain), segment.thinkingLabel]), segment.thinkingText]);
      segment.thinkingHost.append(segment.thinkingDetails);
    }
    segment.thinkingText.replaceChildren(segment.thinkingNode = document.createTextNode(segment.thinking));   // grows
  }

  // ------------------------------------------------------------ tools
  // (arenaBadge: "ARENA · 3 attempts" on the row of an arena run, so the long multi-attempt work is visible)
  // The code of write/edit/run tools is shown as highlighted code or a coloured diff (components/code_view.js),
  // with the file name and "+N −M" on the summary line; the other tools keep their arguments as text.
  addToolCall({ call_id: callId, name, arguments: rawArgs, agent }) {
    const args = CodeRender.normalizeArguments(rawArgs);
    const state = el("span.tool-state", { text: t("running...") });
    const output = el("pre", { text: "" });
    const view = CodeRender.toolCodeView(name, args);
    const codeView = view ? renderCodeView(view) : null;
    const decoration = view ? summaryDecoration(view, codeView.stats) : null;
    const rest = view && Object.keys(view.rest || {}).length ? el("pre.tool-arguments-rest", { text: formatArguments(view.rest) }) : null;
    const details = el("details.tool-step.running", {}, [
      el("summary", {}, [
        icon(ICONS.tool),
        el("span", { text: TOOL_LABELS[name] ? t(TOOL_LABELS[name]) : name }),
        el("span.tool-name", { text: name }),
        decoration,
        agent ? el("span.tool-agent", { text: agent }) : null,
        arenaBadge(name, args),
        state,
      ]),
      el("div.tool-detail", {}, [
        codeView ? null : el("div.tool-detail-label", { text: t("Arguments") }),
        codeView ? codeView.root : el("pre", { text: formatArguments(rawArgs) }),
        rest,
        el("div.tool-detail-label", { text: t("Result") }),
        output,
      ]),
    ]);
    // A small edit is shown open, like an IDE shows it; a long one (or a whole file) stays folded
    if (view?.kind === "diff" && codeView.rowCount <= OPEN_DIFF_ROWS) details.open = true;
    this.currentSegment().root.append(details);
    this.toolSteps.set(callId, { details, state, output, name, codeView, decoration });
  }

  setToolResult({ call_id: callId, output, ok, attachments }) {
    const step = this.toolSteps.get(callId);
    if (step) {
      step.details.classList.remove("running");
      step.details.classList.add(ok ? "ok" : "failed");
      step.state.textContent = ok ? t("completed") : t("error");
      fillToolOutput(step.output, output || "");
      const files = CodeRender.resultDiff(step.name, output, ok);    // real diff of an edit (or a harness run: added)
      if (files && !step.codeView) step.output.before((step.codeView = renderCodeView(CodeRender.resultDiffView(files))).root);
      else if (files) {
        step.codeView.setFiles(files);
        step.decoration?.querySelector(".diff-stat")?.replaceWith(diffStatElement(step.codeView.stats));
      }
    }
    (attachments || []).forEach((file) => this.addAttachment(file));
  }

  // ------------------------------------------------------------ attachments and actions
  addAttachment(file) {
    if (file?.kind === "todos") {
      // Todo list (update_todos): one checklist per turn, redrawn in place at every update
      if (!this.todoPanel) {
        this.todoPanel = new TodoPanel();
        this.attachments.prepend(this.todoPanel.root);
      }
      this.todoPanel.update(file);
      return;
    }
    if (file?.kind === "requirements") {
      // Requirements checklist of a coding turn: one panel per turn, pending at the start, checked at the end
      if (!this.requirementsPanel) {
        this.requirementsPanel = new TodoPanel({ requirements: true });
        this.attachments.prepend(this.requirementsPanel.root);
      }
      this.requirementsPanel.update(file);
      return;
    }
    if (file?.kind === "intent") {
      // "Here is what I understood" (Intent Contract of a long task): one card per turn, the last one wins
      const card = renderIntentCard(file, this.context);
      if (this.intentCard) this.intentCard.remove();
      this.intentCard = card;
      if (card) this.attachments.prepend(card);
      return;
    }
    if (!file || file.kind === "artifact" || file.kind === "sandbox") return;   // artifact_card.js, sandbox_badge.js
    // Only an id identifies a repeated attachment: without one every attachment is distinct (they all had the
    // same "undefined" key before, so only the first was shown)
    if (file.id !== undefined && file.id !== null && file.id !== "") {
      if (this.attachmentIds.has(file.id)) return;
      this.attachmentIds.add(file.id);
    }
    if (file.kind === "verification") {
      // Coding turn: what was verified, reviewer findings, report corrections (engine/agents/review/card.py)
      this.attachments.append(renderVerificationCard(file, this.runContext()));
      return;
    }
    if (file.kind === "expert_call") {
      // Opt-in external expert (engine/agents/strategy/expert_call/): exactly what left this computer and the reply
      this.attachments.append(renderExpertCard(file));
      return;
    }
    if (file.kind === "delivery_report") {
      // Turn that changed files: goal, files +/-, decisions, tests, limits, undo, how to try (review/delivery.py)
      this.attachments.append(renderDeliveryReport(file, this.runContext()));
      return;
    }
    if (file.kind === "plan") {
      // Plan mode: the answer IS the plan, shown once as a card with Approve / Edit / Discard
      const answer = this.segments[this.segments.length - 1];
      if (answer) answer.textHost.hidden = true;
      this.attachments.append(renderPlanCard(file, this.context));
      return;
    }
    if (file.kind === "sources") {
      // The [n] numbers in the text become links to the sources
      this.sources = new Map((file.items || []).map((source) => [String(source.n), source]));
      this.segments.forEach((segment) => linkCitations(segment.textHost, this.sources));
    }
    if (file.kind === "evidence") {
      // Document evidence: the [n] numbers open the documents at their page, the unbacked sentences are marked
      this.sources = citationMap(file, this.context.client);
      this.segments.forEach((segment) => {
        linkCitations(segment.textHost, this.sources);
        markUnsupported(segment.textHost, file.grounding?.unsupported);
      });
      this.attachments.append(renderEvidenceCard(file, this.context.client));
      return;
    }
    this.attachments.append(renderAttachment(file, this.context.client, this.context.onImageClick, this.context.onOpenPreview,
      this.context.onChoice, this.context.onEditImage, this.context.onVideoAction));
  }

  /** Context of the cards with a "Run details" link: the run of the message of this turn. */
  runContext() {
    if (!this.context.onOpenRun) return this.context;
    return { ...this.context, onOpenRun: (target = {}) => this.context.onOpenRun(target.runId ? target : { messageId: this.lastMessageId }) };
  }

  /** Follow-up suggestions arrived after the end of the turn. */
  showSuggestions(options) {
    this.addAttachment({ id: `suggestions-${Date.now()}`, kind: "suggestions", options });
  }

  showError(text) {
    this.body.insertBefore(el("div.error-box", { text }), this.attachments);
  }

  fullText() {
    return this.segments.map((s) => s.text).filter((t) => t.trim()).join("\n\n");
  }

  /** Data of the last saved message of the turn: needed for the rating and the time. */
  setMessageMeta(message) {
    this.pendingStats = message.stats || null;          // used by the segment of this message (setSegmentContent)
    if (message.stats && message.stats.turn) this.setTurnStats(message.stats.turn);
    this.lastMessageId = message.id;
    if (this.runButton) this.runButton.hidden = !message.id;
    this.feedback = message.feedback || null;
    this.createdAt = message.created_at;
  }

  looksIncomplete() {
    const text = this.fullText().trim();
    return INTERRUPTED_MARKERS.some((marker) => text.endsWith(marker)) || (text.length > 0 && !/[.!?)`*"»。！？」』）]$/.test(text));
  }

  showActions({ canRegenerate }) {
    this.canRegenerate = canRegenerate;
    if (this.kindButtons) this.showTurnKindVote(this.turnKindVote || null);
    const text = this.fullText();
    const feedbackButton = (rating, iconName, title) => {
      const button = actionButton(iconName, title, () => this.rate(rating, button));
      if (this.feedback === rating) button.classList.add("active");
      return button;
    };
    // replaceChildren does not discard null values: the buttons that do not apply are filtered out
    this.actions.replaceChildren(...[
      actionButton("copy", t("Copy the answer"), () => copyToClipboard(text)),
      actionButton("speaker", t("Read aloud (click again to stop)"), () => this.context.onSpeak(text)),
      this.lastMessageId ? feedbackButton("up", "thumbUp", t("Good answer")) : null,
      this.lastMessageId ? feedbackButton("down", "thumbDown", t("Answer to improve")) : null,
      canRegenerate ? actionButton("refresh", t("Regenerate the answer"), () => this.context.onRegenerate()) : null,
      canRegenerate && this.looksIncomplete() ? actionButton("continue", t("Continue the answer"), () => this.context.onContinue()) : null,
      this.lastMessageId && this.context.onAutomate ? actionButton("bolt", t("Turn into automation"), () => this.context.onAutomate()) : null, artifactOfferButton(this.context.client, this.lastMessageId, text),
      // A copy of the chat up to this answer opens as a new chat (this one is not changed)
      this.lastMessageId && this.context.onFork && !appState.get("currentConversation")?.read_only
        ? actionButton("fork", t("Continue in a new chat from here"), () => this.context.onFork(this.lastMessageId)) : null, replayButton(this.context.client, this.lastMessageId),
      deleteButton(this.context.onDelete, this.lastMessageId, "assistant"),     // the whole answer turn
      this.createdAt ? el("span.message-time", { text: formatTime(this.createdAt) }) : null,
    ].filter(Boolean));
  }

  /** Thumb up/down; the thumb down asks (optionally) what was wrong, which CarlEgid will remember. */
  rate(rating, button) {
    const next = this.feedback === rating ? null : rating;
    const apply = (comment) => {
      this.feedback = next;
      this.actions.querySelectorAll(".icon-button.active").forEach((b) => b.classList.remove("active"));
      if (next) button.classList.add("active");
      this.context.onRate(this.lastMessageId, next, comment);
    };
    if (next !== "down") return apply(null);
    const { close, body, footer } = openDialog({ title: t("What was wrong?") });
    const area = el("textarea", { placeholder: t("Optional: CarlEgid will remember it for the next answers") });
    body.append(el("label.form-field", {}, [area]));
    footer.append(
      el("button.button", { text: t("Skip"), onclick: () => { close(); apply(null); } }),
      el("button.button.primary", { text: t("Send"), onclick: () => { close(); apply(area.value.trim() || null); } }),
    );
    area.focus();
  }
}

/** Turns the "[3]" citation numbers of a rendered answer into links to its sources (code is left alone). */
function linkCitations(root, sources) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (node) => (node.parentElement.closest("pre, code, a") || !/\[\d{1,3}\]/.test(node.nodeValue)
      ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const fragment = document.createDocumentFragment();
    node.nodeValue.split(/(\[\d{1,3}\])/).forEach((piece) => {
      const source = /^\[\d{1,3}\]$/.test(piece) ? sources.get(piece.slice(1, -1)) : null;
      if (source && isSafeHttpUrl(source.url)) {
        fragment.append(el("a.citation", { href: source.url, target: "_blank", rel: "noopener noreferrer", title: source.title, text: piece.slice(1, -1) }));
      } else {
        fragment.append(piece);
      }
    });
    node.replaceWith(fragment);
  }
}

function formatArguments(args) {
  if (!args || typeof args !== "object") return String(args ?? "");
  return Object.entries(args).map(([key, value]) => {
    const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
    return text.includes("\n") ? `${key}:\n${text}` : `${key}: ${text}`;
  }).join("\n");
}
