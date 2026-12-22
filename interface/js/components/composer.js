/**
 * Message box: text, attachments (click, drag and drop, paste),
 * microphone, voice conversation, send / stop.
 * "Capture a window" (window_capture.js, desktop browsers): one image of a window the owner picks, attached here.
 * On the phone (PWA) also: a photo from the camera, the current location (a location card, sent with the
 * message) and voice notes (recorded, transcribed by CarlEgid's speech-to-text and sent at once).
 *
 * Optional request templates (bug report, feature, research, appointment, trip, document): a small menu that inserts
 * the few fields that matter as fill-in text. Never required, no model call; keyboard accessible (Escape closes it,
 * arrows move between the entries).
 *
 * "/" at the start of the box opens the command menu (slash_menu.js): the commands come from main.js
 * (handlers.commands) and run at once, with their options or with the text typed after them. "@" at the start opens
 * the same menu with the custom agents and then the domain agents (handlers.agents): "@reviewer ..." makes that
 * custom agent handle the message, "@physics ..." offers the turn to that domain agent alone.
 *
 * While CarlEgid is working the box stays active: a new message is
 * delivered to the agent as soon as possible (not at the end of the work).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { imageSource, isPhotoFileName } from "../utils/photo_files.js";
import { ArenaControl } from "./arena_control.js";
import { SlashMenu, parseMentionInput } from "./slash_menu.js";
import { dialogLayer } from "./dialog.js";
import { VimMode } from "./vim_mode.js";
import { FileMentionMenu, parseFileMentions } from "./file_mentions.js";
import {
  onReviewCommentsChange, pendingReviewComments, renderPendingReviewChips, takeReviewCommentsCard,
} from "./review_comments.js";
import { showToast } from "./toast.js";
import { handleModeShortcut, modeChip } from "./permission_mode.js";
import { captureWindowFile, windowCaptureSupported } from "./window_capture.js";
import { mountArtifactChip } from "./artifact_chat_chip.js";
import { watchRowFit } from "./composer_fit.js";
import { faceImage } from "./persona_face.js";

/** The box's invitation. */
function writeTo() {
  return t("Write to {assistant}...");
}

/** While an answer is written. */
export function busyTexts() {
  return { send: t("Send while CarlEgid is working (it will read it as soon as possible)"),
    box: t("CarlEgid is working: you can write to it, it will read your message as soon as possible...") };
}

const MAX_TEXTAREA_HEIGHT_PX = 240;
// Request templates: a title and the few fields that matter (English source, translated when inserted)
export const REQUEST_TEMPLATES = [
  { id: "bug", label: mark("Bug report"),
    fields: [mark("What happens:"), mark("What should happen:"), mark("How to reproduce:"), mark("File or function:")] },
  { id: "feature", label: mark("New feature"),
    fields: [mark("What it should do:"), mark("Example (input -> expected result):"), mark("Where in the project:"), mark("Constraints:")] },
  { id: "research", label: mark("Research"),
    fields: [mark("Question:"), mark("What I already know:"), mark("Sources to prefer or avoid:"), mark("Answer format:")] },
  { id: "appointment", label: mark("Appointment"),
    fields: [mark("What:"), mark("When (date and time):"), mark("Where:"), mark("With whom:"), mark("Reminder:")] },
  { id: "trip", label: mark("Trip"),
    fields: [mark("Destination:"), mark("Dates:"), mark("Leaving from:"), mark("Budget:"), mark("Preferences:")] },
  { id: "document", label: mark("Document"),
    fields: [mark("Type of document:"), mark("Purpose and readers:"), mark("Main points:"), mark("Length and tone:")] },
];

/** Fill-in text of a template and the caret position (right after the first field). */
export function templateText(template) {
  const fields = template.fields.map((field) => `${t(field)} `);
  const text = `${t(template.label)}\n${fields.join("\n")}`;
  return { text, caret: t(template.label).length + 1 + fields[0].length };
}

export class Composer {
  /**
   * @param {{ onSend: Function, onStop: Function, onMicrophone: Function, onVoiceMode: Function, onVoiceNote: Function,
   *           onRecord?: Function,
   *           ensureConversation: Function, client: EngineClient, commands?: () => object[],
   *           fileMentions?: { available(), suggest(kind, query), resolve(text) } }} handlers
   *   commands: the descriptors of the "/" menu (slash_commands.js), read every time the menu opens
   *   fileMentions: "@file:" / "@folder:" of the chat's project folder (file_mentions.js); resolve() gives the cards
   */
  constructor(handlers) {
    this.handlers = handlers;
    this.root = document.getElementById("composer");
    this.attachments = [];          // { file, info, previewUrl, uploading }
    this.cards = [];                // file-less cards sent with the message (a shared location)
    this.editMessageId = null;
    this.build();
    appState.on("busy", () => this.updateButtons());
    onReviewCommentsChange(() => this.renderAttachments());     // inline comments on a diff wait here as chips
    // Text another panel adds to the message being written (an annotation of a local preview, local_preview.js)
    document.addEventListener?.("carlegid:append-text", (event) => this.appendText(event.detail?.text || ""));
    // Files another panel hands to the message (the artifacts page imports an office file through a chat)
    document.addEventListener?.("carlegid:attach-files", (event) => this.addFiles([...(event.detail?.files || [])]));
  }

  appendText(text) {
    if (!text) return;
    const current = this.textarea.value.trimEnd();
    this.setText(current ? `${current}\n${text}` : text);
  }

  build() {
    this.attachmentRow = el("div.composer-attachments");
    this.textarea = el("textarea", { rows: 1, placeholder: writeTo(), "aria-label": t("Message") });
    this.fileInput = el("input", { type: "file", multiple: true, hidden: true });
    this.attachButton = el("button.icon-button", { title: t("Attach files"), "aria-label": t("Attach files") }, [icon(ICONS.paperclip)]);
    this.templatesButton = el("button.icon-button.templates-button", {
      type: "button", title: t("Request templates (optional)"), "aria-label": t("Request templates"),
      "aria-haspopup": "menu", "aria-expanded": "false",
    }, [icon(ICONS.plan)]);
    this.templatesMenu = el("div.templates-menu", { role: "menu", "aria-label": t("Request templates"), hidden: true },
      REQUEST_TEMPLATES.map((template) => el("button.template-chip", {
        type: "button", role: "menuitem", "data-template": template.id, text: t(template.label),
        onclick: () => this.insertTemplate(template),
      })));
    // Phone: a photo straight from the camera (the browser opens the camera app; elsewhere it is a normal image picker)
    this.cameraInput = el("input", { type: "file", accept: "image/*", capture: "environment", hidden: true });
    this.cameraButton = el("button.icon-button", { title: t("Take a photo"), "aria-label": t("Take a photo"),
      hidden: !window.matchMedia?.("(pointer: coarse)").matches }, [icon(ICONS.camera)]);
    this.windowCaptureButton = el("button.icon-button.window-capture-button", { title: t("Capture a window"),
      "aria-label": t("Capture a window"), hidden: !windowCaptureSupported() }, [icon(ICONS.camera)]);
    this.locationButton = el("button.icon-button", { title: t("Send my location"), "aria-label": t("Send my location"),
      hidden: !("geolocation" in navigator) }, [icon(ICONS.mapPin)]);
    this.voiceNoteButton = el("button.icon-button.voice-note-button", { "data-feature": "voice", title: t("Voice note: record and send"),
      "aria-label": t("Voice note"), hidden: !window.MediaRecorder }, [icon(ICONS.voiceNote)]);
    // Record mode (record_mode.js): a long recording of a meeting or lecture, with live transcript and notes
    this.recordButton = el("button.icon-button.record-button", { "data-feature": "voice", title: t("Record a meeting or lecture"),
      "aria-label": t("Record a meeting or lecture"), hidden: !window.MediaRecorder || !this.handlers?.onRecord }, [icon(ICONS.record)]);
    this.micButton = el("button.icon-button.mic-button", {
      "data-feature": "voice", title: t("Dictate with the microphone"), "aria-label": t("Microphone"),
    }, [icon(ICONS.mic)]);
    // The CarlEgid mark in a round icon (persona_face.js), where the waves were
    this.voiceModeButton = el("button.icon-button.voice-mode-button", {
      "data-feature": "voice", title: t("Continuous voice conversation"), "aria-label": t("Voice conversation"),
    }, [faceImage()]);
    // The Model pill (model_pill.js) and the R button (mounted by main.js): on the side opposite the microphone
    this.powerSlot = el("span.composer-switch-slot");
    // The commands button, as in Claude (the owner, 2026-11-16): a square with a slash; it writes "/" and opens the list
    this.commandsButton = el("button.icon-button.commands-button", { type: "button", title: t("Commands"),
      "aria-label": t("Commands"), onclick: () => this.openCommands() },
      [icon('<rect width="18" height="18" x="3" y="3" rx="2"/><line x1="9" x2="15" y1="15" y2="9"/>')]);
    // Not in the row since 2026-12-09 (the owner: "Add context" is already in the paperclip and camera menu): kept
    // for that menu entry, which clicks it. It writes "@" at the caret, which opens the
    // agents' list at the start of the box (with @file / @folder) and the file / folder kinds after other text
    this.mentionButton = el("button.icon-button.mention-button", { type: "button", title: t("Add context or an agent (@)"),
      "aria-label": t("Add context or an agent (@)"), onclick: () => this.openMention() },
      [icon('<rect width="18" height="18" x="3" y="3" rx="2"/><circle cx="12" cy="12" r="2.4"/><path d="M14.4 12v.9a1.7 1.7 0 0 0 3.4 0V12a5.8 5.8 0 1 0-2.3 4.6"/>')]);
    this.sendButton = el("button.send-button", { title: t("Send"), "aria-label": t("Send") }, [icon(ICONS.send)]);
    this.arenaControl = new ArenaControl();       // "Try N approaches": the next message runs as an Arena
    this.artifactChip = mountArtifactChip(this);   // the artifact open beside the chat: its id goes with each message
    this.stopButton = el("button.icon-button.stop-button", { title: t("Stop {assistant}"), "aria-label": t("Stop"), hidden: true }, [icon(ICONS.stopSquare)]);
    this.editBanner = el("div.muted", { hidden: true });
    // Kept as a reference (chat_controller.js updates it): never looked up by id once answers are on screen
    // A ring that fills with the context in use, only its percentage inside; a click opens its panel (context_panel.js)
    this.contextMeter = el("button.context-meter#context-meter", { type: "button",
      "aria-label": t("Context in use") }, [el("span.context-pct", { text: "0%" })]);
    // Memory clock (memory_clock.js fills it): minutes the model stays loaded, chat warm / cold
    this.memoryClock = el("span.memory-clock#memory-clock", { hidden: true });
    // Optional vim mode (Settings > Interface): its NORMAL / INSERT label sits in the row, hidden while it is off
    this.vim = new VimMode(this.textarea, {
      onChange: () => { this.autosize(); this.updateButtons(); this.slashMenu.refresh(); this.mentionMenu.refresh(); },
      dialogOpen: () => (dialogLayer()?.childElementCount || 0) > 0,
    });
    this.vim.setEnabled(appState.get("preferences").vimMode);
    appState.on("preferences", (preferences) => { if (Boolean(preferences.vimMode) !== this.vim.enabled) this.vim.setEnabled(preferences.vimMode); });

    clear(this.root).append(
      this.templatesMenu,
      this.editBanner,
      this.attachmentRow,
      this.artifactChip.element,
      // The text and the microphone on one line, as in Claude (the owner, 2026-11-16); the icons below a divider
      this.inputLine = el("div.composer-input-line", {}, [this.textarea]),
      this.row = el("div.composer-row", {}, [
        this.powerSlot, this.attachButton, this.commandsButton, this.fileInput, this.templatesButton, this.arenaControl.element, this.cameraButton, this.cameraInput,
        this.windowCaptureButton,
        this.locationButton, this.contextMeter, this.memoryClock, this.vim.indicator, modeChip(),
        el("span.spacer"), this.recordButton, this.voiceNoteButton, this.micButton, this.voiceModeButton, this.stopButton, this.sendButton,
      ]),
    );
    watchRowFit(this.root, this.row);              // one line of icons whenever it fits (composer_fit.js)

    // "/" command menu above the box; its keys (arrows, Enter, Tab, Escape) come before the box's own
    this.slashMenu = new SlashMenu({ textarea: this.textarea, container: this.root,
      commands: () => (this.handlers.commands ? this.handlers.commands() : []), onRun: () => this.updateButtons() });
    // "@" at the start of the box: the custom agents (engine/agents/custom), then the domain agents
    // (engine/domains); choosing one writes "@name " in the box
    this.mentionMenu = new SlashMenu({ textarea: this.textarea, container: this.root, prefix: "@", parse: parseMentionInput,
      label: mark("Agents"), commands: () => (this.handlers.agents ? this.handlers.agents() : []),
      onRun: () => this.updateButtons() });
    // "@file:" / "@folder:" anywhere in the box: the files of the chat's project folder (only when it has one)
    const files = this.handlers.fileMentions;
    this.fileMenu = new FileMentionMenu({ textarea: this.textarea, container: this.root,
      available: () => Boolean(files && files.available()), suggest: (kind, query) => files.suggest(kind, query),
      onChange: () => { this.autosize(); this.updateButtons(); } });
    this.textarea.addEventListener("input", () => {
      this.autosize(); this.updateButtons(); this.slashMenu.refresh(); this.mentionMenu.refresh(); this.fileMenu.refresh();
    });
    this.textarea.addEventListener("keydown", (event) => {
      if (this.slashMenu.handleKeydown(event)) return;
      if (this.mentionMenu.handleKeydown(event)) return;
      if (this.vim.handleKeydown(event)) return;
      if (this.fileMenu.handleKeydown(event)) return;
      if (handleModeShortcut(event)) return;       // Shift+Tab: the next permission mode (permission_mode.js)
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        this.submit();
      }
    });
    this.textarea.addEventListener("paste", (event) => {
      const files = [...(event.clipboardData?.files || [])];
      if (files.length) { event.preventDefault(); this.addFiles(files); }
    });
    this.attachButton.addEventListener("click", () => this.fileInput.click());
    this.templatesButton.addEventListener("click", () => this.toggleTemplates());
    this.templatesMenu.addEventListener("keydown", (event) => this.templatesKeydown(event));
    document.addEventListener("click", (event) => {
      if (!this.templatesMenu.hidden && !this.templatesMenu.contains(event.target) && !this.templatesButton.contains(event.target)) {
        this.toggleTemplates(false);
      }
    });
    this.fileInput.addEventListener("change", () => { this.addFiles([...this.fileInput.files]); this.fileInput.value = ""; });
    this.cameraButton.addEventListener("click", () => this.cameraInput.click());
    this.cameraInput.addEventListener("change", () => { this.addFiles([...this.cameraInput.files]); this.cameraInput.value = ""; });
    this.locationButton.addEventListener("click", () => this.addLocation());
    this.windowCaptureButton.addEventListener("click", () => this.captureWindow());
    this.voiceNoteButton.addEventListener("click", () => this.handlers.onVoiceNote && this.handlers.onVoiceNote());
    this.recordButton.addEventListener("click", () => this.handlers.onRecord && this.handlers.onRecord());
    this.sendButton.addEventListener("click", () => this.submit());
    this.stopButton.addEventListener("click", () => this.handlers.onStop());
    this.micButton.addEventListener("click", () => this.handlers.onMicrophone());
    this.voiceModeButton.addEventListener("click", () => this.handlers.onVoiceMode());
    this.enableDragAndDrop();
    this.updateButtons();
  }

  /** Read-only chat (e.g. of another member of a shared project): nothing can be written or attached. */
  setReadOnly(readOnly, note = "") {
    this.readOnly = readOnly;
    this.textarea.disabled = readOnly;
    if (readOnly) { this.toggleTemplates(false); this.slashMenu.close(); this.mentionMenu.close(); this.fileMenu.close(); }
    [this.attachButton, this.mentionButton, this.templatesButton, this.cameraButton, this.locationButton, this.recordButton, this.voiceNoteButton, this.micButton, this.voiceModeButton,
      this.sendButton, this.arenaControl.select].forEach((button) => { button.disabled = readOnly; });
    if (readOnly) this.textarea.placeholder = note;
    else this.updateButtons();
  }

  // ------------------------------------------------------------ request templates
  toggleTemplates(open = this.templatesMenu.hidden) {
    this.templatesMenu.hidden = !open;
    this.templatesButton.setAttribute("aria-expanded", String(open));
    if (open) this.templatesMenu.querySelector(".template-chip")?.focus();
  }

  templatesKeydown(event) {
    const chips = [...this.templatesMenu.querySelectorAll(".template-chip")];
    const index = chips.indexOf(document.activeElement);
    if (event.key === "Escape") {
      event.preventDefault();
      this.toggleTemplates(false);
      this.templatesButton.focus();
    } else if (["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"].includes(event.key) && chips.length) {
      event.preventDefault();
      const step = event.key === "ArrowRight" || event.key === "ArrowDown" ? 1 : -1;
      chips[(index + step + chips.length) % chips.length].focus();
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      chips[event.key === "Home" ? 0 : chips.length - 1]?.focus();
    }
  }

  /** Inserts the fill-in text of a template (after what is already written) and puts the caret on the first field. */
  insertTemplate(template) {
    this.toggleTemplates(false);
    const { text, caret } = templateText(template);
    const current = this.textarea.value.replace(/\s+$/, "");
    const prefix = current ? `${current}\n\n` : "";
    this.setText(prefix + text);
    this.textarea.setSelectionRange(prefix.length + caret, prefix.length + caret);
  }

  enableDragAndDrop() {
    // A file dropped outside the chat must not make the browser open it (leaving the app)
    document.addEventListener("dragover", (event) => event.preventDefault());
    document.addEventListener("drop", (event) => event.preventDefault());
    const target = document.querySelector(".main");
    target.addEventListener("dragover", (event) => { event.preventDefault(); this.root.classList.add("drag-over"); });
    target.addEventListener("dragleave", () => this.root.classList.remove("drag-over"));
    target.addEventListener("drop", (event) => {
      event.preventDefault();
      this.root.classList.remove("drag-over");
      this.addFiles([...(event.dataTransfer?.files || [])]);
    });
  }

  autosize() {
    this.textarea.style.height = "auto";
    this.textarea.style.height = `${Math.min(this.textarea.scrollHeight, MAX_TEXTAREA_HEIGHT_PX)}px`;
  }

  // ------------------------------------------------------------ attachments
  async addFiles(files) {
    if (!files.length) return;
    let conversationId;
    try {
      conversationId = await this.handlers.ensureConversation();
    } catch (error) {
      showToast(t("Cannot upload the files: {error}", { error: error.message }), { error: true });
      return;
    }
    for (const file of files) {
      // Another chat opened while the earlier files were uploading: the rest would join that chat's message
      if (appState.get("currentConversationId") !== conversationId) break;
      const entry = { file, info: null, uploading: true, previewUrl: file.type.startsWith("image/") && !isPhotoFileName(file.name) ? URL.createObjectURL(file) : null };
      this.attachments.push(entry);
      this.renderAttachments();
      try {
        entry.info = await this.handlers.client.uploadFile(conversationId, file);
      } catch (error) {
        showToast(t("Upload failed: {error}", { error: error.message }), { error: true });
        this.releasePreview(entry);
        this.attachments = this.attachments.filter((a) => a !== entry);
      }
      entry.uploading = false;
      if (!this.attachments.includes(entry)) this.releasePreview(entry);     // removed (or the box reset) meanwhile
      this.renderAttachments();
    }
  }

  /** The owner's click or shortcut: the browser asks which window, its image joins the attachments (never by itself). */
  async captureWindow() {
    if (this.readOnly) return;
    if (!windowCaptureSupported()) {
      showToast(t("This browser cannot capture a window here: attach a screenshot made with your system's tool"));
      return;
    }
    try {
      const file = await captureWindowFile();
      if (file) await this.addFiles([file]);
    } catch (error) {
      showToast(t("The window could not be captured: {error}", { error: error.message }), { error: true });
    }
  }

  /** The current position of the device as a location card (asks the browser; needs a secure page). */
  addLocation() {
    if (!("geolocation" in navigator)) return;
    this.locationButton.disabled = true;
    navigator.geolocation.getCurrentPosition((position) => {
      this.locationButton.disabled = false;
      const { latitude, longitude, accuracy } = position.coords;
      this.cards = [{ kind: "location", lat: latitude, lon: longitude, accuracy_m: Math.round(accuracy || 0) }];
      this.renderAttachments();
    }, (error) => {
      this.locationButton.disabled = false;
      showToast(t("Location not available: {error}", { error: error.message || String(error.code) }), { error: true });
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }

  renderAttachments() {
    clear(this.attachmentRow);
    for (const card of this.cards) {
      this.attachmentRow.append(el("div.pending-attachment", {}, [
        icon(ICONS.mapPin),
        el("span", { text: t("Location (±{meters} m)", { meters: card.accuracy_m }) }),
        el("button.remove", { title: t("Remove"), onclick: () => { this.cards = this.cards.filter((c) => c !== card); this.renderAttachments(); } },
          [icon(ICONS.close)]),
      ]));
    }
    this.attachmentRow.append(...renderPendingReviewChips());
    for (const entry of this.attachments) {
      const remove = el("button.remove", {
        title: t("Remove"),
        onclick: () => { this.releasePreview(entry); this.attachments = this.attachments.filter((a) => a !== entry); this.renderAttachments(); },
      }, [icon(ICONS.close)]);
      this.attachmentRow.append(el(`div.pending-attachment${entry.uploading ? ".uploading" : ""}`, {}, [
        entry.previewUrl ? el("img", { src: entry.previewUrl, alt: "" }) : icon(ICONS.file),
        el("span", { text: entry.uploading ? t("Uploading {name}...", { name: entry.file.name }) : entry.file.name }),
        remove,
      ]));
    }
    this.updateButtons();
  }

  // ------------------------------------------------------------ sending
  setText(text) {
    this.textarea.value = text;
    this.autosize();
    this.updateButtons();
    this.slashMenu.refresh();
    this.mentionMenu.refresh();
    this.fileMenu?.refresh();
    this.textarea.focus();
  }

  /** Releases the local preview of an attachment (only the ones created by the browser, blob:). */
  releasePreview(entry) {
    if (entry.previewUrl && entry.previewUrl.startsWith("blob:")) URL.revokeObjectURL(entry.previewUrl);
  }

  /** Empties the box, the attachments and the edit mode (change of chat). */
  reset() {
    this.attachments.forEach((entry) => this.releasePreview(entry));
    this.attachments = [];
    this.cards = [];
    this.cancelEditing();
    this.renderAttachments();
    this.setText("");
  }

  /** Editing of a message already sent: the original text and attachments go back into the box. */
  startEditing(messageId, text, attachments = []) {
    this.attachments.forEach((entry) => this.releasePreview(entry));
    this.attachments = attachments
      .filter((info) => info.id && info.kind !== "preview")
      .map((info) => ({
        file: { name: info.name }, info, uploading: false,
        previewUrl: info.kind === "image" ? imageSource(info, this.handlers.client) : null,
      }));
    this.renderAttachments();
    this.editMessageId = messageId;
    this.editBanner.hidden = false;
    this.editBanner.replaceChildren(`${t("You are editing a message: the conversation will restart from there.")} `,
      el("button.button.small", { text: t("Cancel"), onclick: () => this.cancelEditing() }));
    this.setText(text);
  }

  cancelEditing() {
    this.editMessageId = null;
    this.editBanner.hidden = true;
  }

  async submit() {
    if (this.readOnly || this.resolvingMentions) return;
    const text = this.textarea.value.trim();
    const ready = this.attachments.filter((a) => a.info);
    if (!text && !ready.length && !this.cards.length && !pendingReviewComments().length) return;
    if (this.attachments.some((a) => a.uploading)) {
      showToast(t("Wait for the attachments to finish uploading"));
      return;
    }
    let cards = this.cards;
    const files = this.handlers.fileMentions;
    if (files && files.available() && parseFileMentions(text).length) {
      // The engine reads the mentioned files of the project folder: they go with the message as context cards
      this.resolvingMentions = true;
      try {
        const resolved = await files.resolve(text);
        cards = [...cards, ...(resolved.cards || [])];
        if (resolved.missing?.length) {
          showToast(t("Not attached (not found or empty): {mentions}", { mentions: resolved.missing.join(", ") }));
        }
      } catch (error) {
        showToast(error.message, { error: true });
        return;
      } finally {
        this.resolvingMentions = false;
      }
      if (this.textarea.value.trim() !== text) return;          // the box changed meanwhile: the user sends again
    }
    const review = takeReviewCommentsCard();          // the inline comments on diffs go with this message
    if (review) cards = [...cards, review];
    this.handlers.onSend({ text, attachments: ready.map((a) => a.info), cards, editMessageId: this.editMessageId });
    this.textarea.value = "";
    this.slashMenu.close();
    this.mentionMenu.close();
    this.fileMenu.close();
    this.attachments.forEach((entry) => this.releasePreview(entry));
    this.attachments = [];
    this.cards = [];
    this.cancelEditing();
    this.renderAttachments();
    this.autosize();
    this.vim.reset();                 // a new message starts in INSERT, like a new box
  }

  /** The commands button: "/" at the start of an empty box opens the command list (the same as typing it). */
  /** The "@" button: "@" at the caret (a space before it after other text), then the mention lists open. */
  openMention() {
    if (this.readOnly) return;
    const box = this.textarea;
    const start = box.selectionStart ?? box.value.length;
    const end = box.selectionEnd ?? start;
    const before = box.value.slice(0, start);
    const insert = before && !/\s$/.test(before) ? " @" : "@";
    box.value = `${before}${insert}${box.value.slice(end)}`;
    box.focus();
    box.setSelectionRange(start + insert.length, start + insert.length);
    this.autosize(); this.updateButtons(); this.mentionMenu.refresh(); this.fileMenu.refresh();
  }

  openCommands() {
    if (this.readOnly) return;
    if (!this.textarea.value.startsWith("/")) this.textarea.value = `/${this.textarea.value}`;
    this.textarea.focus();
    this.textarea.setSelectionRange(1, 1);
    this.autosize(); this.updateButtons(); this.slashMenu.refresh();
  }

  updateButtons() {
    if (this.readOnly) return;                  // a read-only chat keeps its own placeholder and disabled buttons
    const busy = appState.get("busy");
    const hasContent = Boolean(this.textarea.value.trim()) || this.attachments.some((a) => a.info) || this.cards.length > 0
      || pendingReviewComments().length > 0;
    this.sendButton.disabled = !hasContent;
    const texts = busy ? busyTexts() : null;
    this.sendButton.title = busy ? texts.send : t("Send");
    this.stopButton.hidden = !busy;
    this.stopButton.title = t("Stop {assistant}");
    this.textarea.placeholder = busy ? texts.box : writeTo();
  }

  // The toggles also tell their state to screen readers (aria-pressed), not only with a colour
  setMicState(recording) {
    this.micButton.classList.toggle("recording", recording);
    this.micButton.setAttribute("aria-pressed", String(Boolean(recording)));
  }

  setVoiceNoteState(recording) {
    this.voiceNoteButton.classList.toggle("recording", recording);
    this.voiceNoteButton.setAttribute("aria-pressed", String(Boolean(recording)));
  }

  setVoiceModeState(active) {
    this.voiceModeButton.classList.toggle("active", active);
    this.voiceModeButton.setAttribute("aria-pressed", String(Boolean(active)));
  }
}
