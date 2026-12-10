// @ts-check
/**
 * The sandbox of the remote workspaces (PC-3.3, engine/coding/remote/isolation.py), owner only:
 *
 *  isolationText(isolation)                     what runs a remote host's commands, in plain words with an icon
 *                                               (bubblewrap, firejail, a Podman / Docker container, none found,
 *                                               refused, off, not checked yet) and whether they are isolated
 *  renderRemoteIsolationSettings(body, client)  Settings > Programming's "Remote workspaces (SSH)": each allowed host
 *                                               of remote_workspace.hosts with its state as last checked
 *                                               (GET /api/remote/hosts) and "Check now" (POST /api/remote/isolation:
 *                                               one SSH command that looks for the programs; nothing is installed)
 * Words and icons together (never a colour alone); the icons are hidden from screen readers; nothing moves.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const KINDS = {
  bubblewrap: { icon: "🛡", ready: true, text: [mark("Isolated with bubblewrap.")] },
  firejail: { icon: "🛡", ready: true, text: [mark("Isolated with firejail.")] },
  container: { icon: "📦", ready: true, text: [mark("Isolated in a {runtime} container ({image}).")] },
  none: { icon: "⚠", ready: false, text: [
    mark("No isolation found there (bubblewrap, firejail, or Podman / Docker with the image)."),
    mark("Its commands run without a sandbox, the secret variables removed.")] },
  refused: { icon: "⊘", ready: false, text: [
    mark("Its commands are refused: the sandbox is set to containers (agent.sandbox_backend)."),
    mark("This host has no Podman / Docker with the image {image}.")] },
  off: { icon: "⚠", ready: false, text: [mark("No sandbox: agent.sandbox is off.")] },
  unknown: { icon: "?", ready: false, text: [mark("Not checked yet.")] },
};
const INTRO = [
  mark("A chat bound to a folder of another computer runs its commands in the sandbox found there, chosen as here."),
  mark("CarlEgid never installs anything on that computer.")];
const STOPS = mark("Background processes started there stop when the chat is deleted or moved, or CarlEgid stops.");

/**
 * The state of one host's sandbox. @param {any} isolation {kind, runtime, image, error}
 * @returns {{icon: string, ready: boolean, text: string}}
 */
export function isolationText(isolation) {
  const known = KINDS[isolation?.kind] || KINDS.unknown;
  const values = { runtime: String(isolation?.runtime || ""), image: String(isolation?.image || "") };
  const text = known.text.map((/** @type {string} */ line) => t(line, values)).join(" ");
  if (isolation?.error) {
    const failed = t("Cannot be checked now: {error}", { error: isolation.error });
    return { icon: "⚠", ready: false, text: `${text} ${failed}` };
  }
  return { icon: known.icon, ready: known.ready, text };
}

/** One host: its state, then "Check now". @param {any} row @param {any} client */
function hostItem(row, client) {
  const state = el("span.remote-isolation-state", { role: "status" });
  const item = el("li.session-project", {}, []);
  const show = (/** @type {any} */ isolation) => {
    const { icon, ready, text } = isolationText(isolation);
    item.className = `session-project state-${ready ? "present" : "missing"}`;
    state.replaceChildren(el("span.session-project-icon", { "aria-hidden": "true", text: icon }), " ",
      el("span", { text }));
  };
  const check = el("button.button", {
    text: t("Check now"),
    onclick: async () => {
      check.setAttribute("disabled", "");
      item.setAttribute("aria-busy", "true");
      try {
        show((await client.request("/api/remote/isolation", { method: "POST", body: { host: row.name } })).isolation);
      } catch (error) {
        show({ kind: "unknown", error: error instanceof Error ? error.message : String(error) });
      } finally {
        check.removeAttribute("disabled");
        item.removeAttribute("aria-busy");
      }
    },
  });
  show(row.isolation);
  item.append(el("strong", { text: row.name }), " · ", state, " ", check);
  return item;
}

/**
 * Settings > Programming's "Remote workspaces (SSH)" section; returns `body`.
 * @param {HTMLElement} body @param {any} client
 */
export function renderRemoteIsolationSettings(body, client) {
  const section = el("div", { "aria-busy": "true", "aria-live": "polite" });
  body.append(el("h4", { text: t("Remote workspaces (SSH)") }),
    el("p.muted", { text: INTRO.map((line) => t(line)).join(" ") }), section);
  client.request("/api/remote/hosts").then((/** @type {any} */ answer) => {
    const allowed = (answer?.hosts || []).filter((/** @type {any} */ row) => row?.allowed);
    section.replaceChildren(allowed.length
      ? el("ul.session-projects", { "aria-label": t("Remote workspaces (SSH)") },
        allowed.map((/** @type {any} */ row) => hostItem(row, client)))
      : el("p.muted", { text: t("No SSH host allowed yet: add one to remote_workspace.hosts in the settings.") }),
    el("p.muted", { text: t(STOPS) }));
  }).catch((error) => section.replaceChildren(el("p.error-box", { text: error.message })))
    .finally(() => section.removeAttribute("aria-busy"));
  return body;
}
