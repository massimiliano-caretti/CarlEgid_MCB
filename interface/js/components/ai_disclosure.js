/**
 * The visible AI disclosure for the network users (engine/security/auth/ai_disclosure.py; the owner's decision GR11,
 * EU AI Act Art. 50(1)). Shown only when /api/config says access.ai_disclosure: an account connected from another
 * device that is not the owner's, with server.network_ai_disclosure on (the default). The owner sees nothing new.
 *   - a line under the message box, visible in every chat;
 *   - a first-use dialog, acknowledged once per account in this browser (shown again when the browser keeps nothing).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";

const SEEN_KEY = "carlegid.aiDisclosure.seen";

function seenKey() {
  return `${SEEN_KEY}.${appState.get("user")?.id || "guest"}`;
}

function wasSeen() {
  try { return localStorage.getItem(seenKey()) === "1"; } catch (_) { return false; }
}

function remember() {
  try { localStorage.setItem(seenKey(), "1"); } catch (_) { /* storage not available: asked again next time */ }
}

function notice() {
  return t("You are talking to CarlEgid, an AI system: its answers are generated automatically and can be wrong. No person writes them.");
}

/**
 * Shows the disclosure when the configuration asks for it; returns the line under the message box (null: not shown).
 * Safe to call again (after signing in): the line is added once, the dialog only until it is acknowledged.
 */
export function showAiDisclosure(config, footer = document.querySelector(".composer-area")) {
  if (!config?.access?.ai_disclosure) return null;
  let line = footer?.querySelector(".ai-disclosure") || null;
  if (footer && !line) {
    line = el("p.ai-disclosure", { role: "note", text: notice() });
    const disclaimer = footer.querySelector(".disclaimer");
    if (disclaimer) disclaimer.before(line);
    else footer.append(line);
  }
  if (!wasSeen() && !document.querySelector(".ai-disclosure-dialog")) {
    const { body, footer: buttons, close, dialog } = openDialog({ title: t("You are talking to an AI"), closable: false, onClose: remember });
    dialog.classList.add("ai-disclosure-dialog");
    body.append(el("p", { text: notice() }),
      el("p", { text: t("Check what matters before relying on an answer. You can ask it at any time what it is.") }));
    buttons.append(el("button.button.primary", { text: t("I understand"), onclick: () => close() }));
  }
  return line;
}
