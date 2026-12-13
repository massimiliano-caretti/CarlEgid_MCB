// @ts-check
/**
 * The "Artifact" output choice of the message box (docs/ARTIFACTS.md §7, like the output picker of the big chat
 * assistants): "+" > Artifact opens a small menu of kinds (Document, Spreadsheet, Presentation, Dashboard,
 * Whiteboard, Page, React, Diagram, Voice); the kind picked shows as a pill in the row ("×" takes it off) and the NEXT
 * message carries it as `artifact_kind` (ChatBody), so CarlEgid makes that kind of artifact without guessing it from
 * the words (engine/assistant/artifacts/turn_intent.py). Sent once, then the pill goes. Nothing is chosen by default:
 * the requests stay as they were. It goes out through artifact_chat_chip.js fields() (what chat_controller.js sends).
 *
 *   artifactKindItem(composer)   the "+" menu entry (opens the kinds' menu over the "+" button)
 *   artifactKindPill()           the pill of the chosen kind for composer_tools.js toolPills (null: none)
 *   takeArtifactKind()           {artifact_kind} for the message being sent (once), {} without a choice
 *   chosenArtifactKind(), chooseArtifactKind(kind), onArtifactKind(listener)
 */

import { mark, t } from "../i18n/index.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS } from "./artifacts_api.js";
import { nounGroup, nounOf } from "./artifact_noun.js";
import { openMenu } from "./composer_menu_core.js";

/** The kinds offered, in this order (labels as in the creation tiles). */
export const OUTPUT_KINDS = Object.freeze([
  { kind: "document", label: mark("Document") },
  { kind: "spreadsheet", label: mark("Spreadsheet") },
  { kind: "slides", label: mark("Presentation") },
  { kind: "dashboard", label: mark("Dashboard") },
  { kind: "whiteboard", label: mark("Whiteboard") },
  { kind: "page", label: mark("Page") },
  { kind: "react", label: mark("React") },
  { kind: "mermaid", label: mark("Diagram") },
  { kind: "voice", label: mark("Voice") },
]);

/** Kinds not in the menu that a request of the interface may still choose (an example's "Customize in chat"). */
const BY_REQUEST = ["svg", "code"];

/** @type {string|null} */
let chosen = null;
/** @type {Set<() => void>} */
const listeners = new Set();

export function chosenArtifactKind() { return chosen; }

/** Picks a kind (null takes the choice off); the row redraws its pills. @param {string|null} kind */
export function chooseArtifactKind(kind) {
  const next = OUTPUT_KINDS.some((item) => item.kind === kind) || BY_REQUEST.includes(String(kind)) ? kind : null;
  if (next === chosen) return;
  chosen = next;
  listeners.forEach((listener) => { try { listener(); } catch (_) { /* a closed composer */ } });
}

/** Calls `listener` when the choice changes; returns the function that stops it. @param {() => void} listener */
export function onArtifactKind(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The label of a kind, translated. @param {string} kind */
export function outputLabel(kind) {
  const item = OUTPUT_KINDS.find((entry) => entry.kind === kind);
  return item ? t(item.label) : kind;
}

/** The pill's words: "Applice: Dashboard", or the noun alone for a kind with its own name ("Document"). @param {string} kind */
export function pillLabel(kind) {
  return nounGroup(kind) === "applice" ? t("Applice: {kind}", { kind: outputLabel(kind) }) : nounOf(kind);
}

/** The field of the message being sent: the choice goes with this message only. */
export function takeArtifactKind() {
  const kind = chosen;
  if (!kind) return {};
  chooseArtifactKind(null);
  return { artifact_kind: kind };
}

/** The kinds' menu over `anchor`: a command per kind, the chosen one marked, and "None" while one is chosen. */
export function openArtifactKindMenu(anchor) {
  return openMenu(anchor, t("Applices"), [{ title: t("Make one of these"), items: [
    ...OUTPUT_KINDS.map((item) => ({ label: t(item.label), svg: KINDS[item.kind]?.icon || LUCIDE.appWindow,
      on: chosen === item.kind, run: () => chooseArtifactKind(item.kind) })),
    { label: t("None"), svg: LUCIDE.x, hidden: !chosen, run: () => chooseArtifactKind(null) },
  ] }], { className: "artifact-kind-menu" });
}

/** The "+" menu entry. @param {{root?: HTMLElement}} composer */
export function artifactKindItem(composer) {
  return {
    label: chosen ? pillLabel(chosen) : t("Applice"), svg: LUCIDE.layoutTemplate,
    hint: t("Choose what CarlEgid makes with your next message"), on: Boolean(chosen),
    run: () => {
      const anchor = /** @type {HTMLElement|null} */ (composer?.root?.querySelector?.(".plus-menu-button")
        || document.querySelector(".plus-menu-button"));
      if (anchor) setTimeout(() => openArtifactKindMenu(anchor));
    },
  };
}

/** The pill of the chosen kind (composer_tools.js toolPills), or null. */
export function artifactKindPill() {
  if (!chosen) return null;
  return { key: `artifact:${chosen}`, label: pillLabel(chosen), svg: KINDS[chosen]?.icon || LUCIDE.appWindow,
    title: t("The next message makes this"), off: () => chooseArtifactKind(null) };
}
