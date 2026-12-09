/**
 * The composer's row made short (TODO 8e part B, approved by the owner 2026-10-24; data/proposals/8e/), laid out like
 * the message box of the big chat assistants since 2026-11-15 (the owner: "+", the tools, the icons). With the grouped
 * controls (the default; Settings > Interface > Classic controls keeps the old row) the existing buttons stay where
 * their code put them, hidden by CSS, and the menus CLICK them: every recording, camera and template keeps its own
 * logic and state, nothing is duplicated.
 *   + (paperclip and camera in one button, the owner 2026-11-27; the attach and camera buttons hidden)
 *                Add files or photos (the attach button), Capture a window, the live camera / screen sharing and
 *                Take a photo, Use a project folder (the code project button of the top bar), Tools of this chat,
 *                the connectors with their switches (composer_connectors.js), then More: Artifact (the kind of artifact
 *                the next message makes: composer_artifact_kind.js, a pill while chosen), request templates, send my
 *                location, "Try N approaches" (the selector itself; while N > 1 it stays visible in the row)
 *   tools        the sliders button: web search, Agents-W, think harder, effort, style, behaviour, permissions, the
 *                three switches that were chips in the row (composer_tools.js); a setting away from its usual
 *                state is a pill after it
 *   model        the model selector of the top bar moves to the right of the row (and back with Classic controls)
 *   microphone   tap = dictation (as before); hold HOLD_MS = a voice note, sent on release (WhatsApp / Telegram
 *                pattern); the chevron next to it opens the voice menu: voice conversation, voice note (click to
 *                start, click again to send: the keyboard / no-hold path), record a meeting or lecture
 *   camera       its button shows only while the camera or the screen is on (its menu turns them off)
 *   Send         round, accent colour, an arrow; dim while the box is empty; Stop (a square) while CarlEgid works
 * Menus: composer_menu_core.js (role="menu", arrows, Escape / a click outside closes them and the focus goes back).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { EFFORT_LEVELS } from "../state/effort_levels.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { menuButton, openMenu } from "./composer_menu_core.js";
import { connectorsSection } from "./composer_connectors.js";
import { artifactKindItem, onArtifactKind } from "./composer_artifact_kind.js";
import { renderPills, targets, toolSections } from "./composer_tools.js";
import { compactControls } from "./modes_menu.js";

export const HOLD_MS = 400;

const visible = (button) => button && !button.hidden && button.isConnected;
const pressed = (button) => button?.getAttribute("aria-pressed") === "true";
const cameraIcon = (button) => (button.dataset.kind === "screen" ? LUCIDE.monitorUp : LUCIDE.video);

/** Tap = the microphone's own click (dictation); hold = a voice note, sent when the press ends. */
function holdForVoiceNote(composer) {
  const mic = composer.micButton;
  let timer = null, holding = false;
  const release = () => {
    clearTimeout(timer);
    timer = null;
    if (holding) composer.voiceNoteButton.click();       // stop and send (chat_voice.recordVoiceNote toggles)
  };
  mic.addEventListener("pointerdown", (event) => {
    if (!compactControls() || event.button > 0 || !window.MediaRecorder || mic.disabled) return;
    holding = false;
    timer = setTimeout(() => { holding = true; composer.voiceNoteButton.click(); }, HOLD_MS);
  });
  mic.addEventListener("pointerup", release);
  mic.addEventListener("pointercancel", release);
  mic.addEventListener("pointerleave", () => { if (!holding) { clearTimeout(timer); timer = null; } });
  mic.addEventListener("contextmenu", (event) => { if (compactControls()) event.preventDefault(); });   // phones
  mic.addEventListener("click", (event) => {             // the click that ends a hold is not a dictation
    if (holding) { holding = false; event.stopImmediatePropagation(); event.preventDefault(); }
  }, true);
}

/** The camera / screen entries: the live modes (camera_mode.js buttons), Capture a window, Take a photo. */
function cameraItems(composer, cameraButtons) {
  return [
    ...cameraButtons().map((button) => ({ label: pressed(button) ? button.title : button.getAttribute("aria-label"),
      svg: cameraIcon(button), run: () => button.click(), on: pressed(button) })),
    { label: t("Capture a window"), svg: LUCIDE.appWindow, run: () => composer.windowCaptureButton.click(),
      hidden: composer.windowCaptureButton?.hidden ?? true },
    { label: t("Take a photo"), svg: LUCIDE.camera, run: () => composer.cameraButton.click(), hidden: composer.cameraButton.hidden },
  ];
}

/** The sections of the "+" menu. */
export function plusSections(composer, cameraButtons) {
  const project = document.getElementById("code-project");
  const conversation = appState.get("currentConversation");
  const client = composer.handlers?.client;
  const arena = composer.arenaControl.select;
  return [
    { items: [
      { label: t("Add files or photos"), svg: LUCIDE.paperclip, run: () => composer.attachButton.click() },
      { label: t("Add context or an agent (@)"), svg: LUCIDE.atSign, run: () => composer.mentionButton.click() },
      ...cameraItems(composer, cameraButtons),
      { label: t("Use a project folder"), svg: LUCIDE.folderOpen, run: () => project.click(), hidden: !visible(project),
        hint: project?.title },
      { label: t("Tools of this chat"), svg: LUCIDE.blocks, hidden: !conversation?.id || !client,
        run: () => import("./project_toolbox.js").then((m) => m.openChatToolboxDialog(client, conversation)) },
    ] },
    connectorsSection(client),
    { title: t("More"), items: [
      artifactKindItem(composer),
      { label: t("Request templates"), svg: LUCIDE.layoutTemplate, run: () => composer.toggleTemplates(true) },
      { label: t("Send my location"), svg: LUCIDE.mapPin, run: () => composer.locationButton.click(), hidden: composer.locationButton.hidden },
      { label: t("Approaches"), node: arena, hidden: arena.hidden },
    ] },
  ].filter(Boolean);
}

/** The effort chosen for the next messages ("auto" when none). */
function currentEffort() {
  return appState.get("preferences").effort || "auto";
}

/** The model selector of the top bar: in the row with the grouped controls, back at its place with the classic ones. */
function placeModelSelector(slot, compact) {
  const selector = document.getElementById("model-selector");
  if (!selector) return;
  if (compact && selector.parentNode !== slot) {
    slot.home = slot.home || [selector.parentNode, selector.nextSibling];
    slot.append(selector);
  } else if (!compact && slot.home && selector.parentNode === slot) {
    slot.home[0].insertBefore(selector, slot.home[1]);
  }
}

/** Lucide icons on the buttons the short row shows (their logic is untouched). */
function lucideFaces(composer) {
  composer.micButton.replaceChildren(icon(LUCIDE.mic));
  // the voice conversation button keeps its face of who answers (persona_face.js)
  composer.sendButton?.replaceChildren(icon(LUCIDE.arrowUp));
  composer.stopButton?.replaceChildren(icon(LUCIDE.square));
  composer.stopButton?.classList.add("stop-button");
}

/**
 * Builds the menu buttons into the composer's row (after the camera modes added their buttons) and follows the
 * box's content for the Send button. Returns {refresh} (main.js calls it when the preferences change).
 */
export function arrangeComposer(composer) {
  const row = composer.root.querySelector(".composer-row");
  const cameraButtons = () => [...row.querySelectorAll(".camera-button")];
  const voice = menuButton("voice-menu-button", t("Voice"), LUCIDE.chevronDown, (anchor) => openMenu(anchor, t("Voice"), [{ items: [
    { label: t("Voice conversation"), svg: LUCIDE.audioLines, run: () => composer.voiceModeButton.click(),
      on: composer.voiceModeButton.classList.contains("recording") || pressed(composer.voiceModeButton) },
    { label: t("Voice note: record and send"), svg: LUCIDE.audioWaveform, run: () => composer.voiceNoteButton.click(),
      hidden: composer.voiceNoteButton.hidden, on: pressed(composer.voiceNoteButton) },
    { label: t("Record a meeting or lecture"), svg: LUCIDE.circleDot, run: () => composer.recordButton.click(),
      hidden: composer.recordButton.hidden },
  ] }]));
  const camera = menuButton("camera-menu-button", t("Camera and screen"), LUCIDE.camera, (anchor) => openMenu(anchor,
    t("Camera and screen"), [{ items: cameraItems(composer, cameraButtons) }]));
  const plus = menuButton("plus-menu-button", t("Add files, connectors and more"), LUCIDE.plus,
    (anchor) => openMenu(anchor, t("Add files, connectors and more"), plusSections(composer, cameraButtons), { className: "plus-menu" }));
  // One button for attaching and the camera (the owner, 2026-11-27): a small paperclip then a small camera, its menu the
  // "+" one (files, every camera / screen entry, project folder, connectors and more); the paperclip and camera
  // buttons of the row are hidden by the CSS of the short row, and it lights up while the camera or the screen is on
  plus.replaceChildren(Object.assign(document.createElement("span"), { className: "combo-icons" }));
  plus.firstChild.append(icon(LUCIDE.paperclip), icon(LUCIDE.camera));
  const tools = menuButton("tools-menu-button", t("Search and tools"), LUCIDE.slidersHorizontal,
    (anchor) => openMenu(anchor, t("Search and tools"), toolSections(), { className: "tools-menu" }));
  // The effort beside the model (the owner, 2026-11-28): its level always in sight (Auto, Low, Medium, High, Max, as
  // Claude's) and chosen from here; each level explains itself on hover
  const effort = menuButton("effort-menu-button", t("Effort"), LUCIDE.brain, (anchor) => openMenu(anchor, t("Effort"),
    [{ title: t("Effort"), items: EFFORT_LEVELS.map((level) => ({ label: t(level.label), hint: t(level.title),
      on: currentEffort() === level.value, run: () => appState.setPreference("effort", level.value) })) }]));
  const showEffort = () => {
    const level = EFFORT_LEVELS.find((item) => item.value === currentEffort()) || EFFORT_LEVELS[0];
    effort.replaceChildren(icon(LUCIDE.brain), el("span.effort-name", { text: t(level.label) }));
    effort.title = `${t("Effort")}: ${t(level.title)}`;
    effort.classList.toggle("raised", level.value === "deep" || level.value === "heavy");
  };
  showEffort();
  appState.on("preferences", showEffort);
  const pills = document.createElement("span");
  pills.className = "composer-pills";
  const modelSlot = /** @type {HTMLElement & {home?: any}} */ (document.createElement("span"));
  modelSlot.className = "composer-model-slot";
  voice.dataset.menuAlign = "end";
  camera.dataset.menuAlign = "end";
  composer.cameraButton.classList.add("photo-button");          // the hidden originals the CSS of the short row hides
  composer.locationButton.classList.add("location-button");
  composer.attachButton.classList.add("attach-button");
  composer.micButton.after(voice);
  composer.micButton.before(camera);
  composer.micButton.before(modelSlot);
  modelSlot.after(effort);
  composer.attachButton.after(plus);
  plus.after(tools);
  tools.after(pills);
  lucideFaces(composer);
  holdForVoiceNote(composer);
  // The microphone and its menu beside the text, on the box's first line (the owner, 2026-11-16)
  composer.inputLine?.append(composer.micButton, voice);

  const refresh = () => {
    const compact = compactControls();
    composer.root.classList.toggle("compact-row", compact);
    placeModelSelector(modelSlot, compact);
    const empty = !composer.textarea.value.trim() && !composer.attachments.length && !(composer.cards || []).length;
    composer.root.classList.toggle("empty", empty);
    composer.root.classList.toggle("busy", Boolean(appState.get("busy")));
    const lit = cameraButtons().some(pressed);
    camera.classList.toggle("on", lit);
    plus.classList.toggle("on", lit);
    const none = !cameraButtons().some(visible) && composer.cameraButton.hidden && (composer.windowCaptureButton?.hidden ?? true);
    if (camera.hidden !== none) camera.hidden = none;          // only a change: the observer below sees attributes
    if (compact) renderPills(pills);
    const title = compact ? t("Microphone: tap to dictate, hold for a voice note") : t("Dictate with the microphone");
    if (composer.micButton.title !== title) composer.micButton.title = title;
  };
  const update = composer.updateButtons.bind(composer);
  composer.updateButtons = () => { update(); refresh(); };
  const observer = new MutationObserver(refresh);
  observer.observe(row, { subtree: true, attributes: true, attributeFilter: ["aria-pressed", "hidden", "class"] });
  for (const target of [targets.web(), targets.mcp()]) {        // the top bar's WEB / Agents-W states feed the pills
    if (target) observer.observe(target, { attributes: true, attributeFilter: ["class", "hidden"] });
  }
  appState.on("outputStyles", refresh);                         // busy: composer.updateButtons runs refresh
  onArtifactKind(refresh);                                      // the "Artifact" pill comes and goes
  refresh();
  return { refresh };
}
