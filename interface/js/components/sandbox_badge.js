// @ts-check
/**
 * Which sandbox ran a tool's commands (PC-3.1, while sandbox.session_container is on; always for the commands of a
 * remote workspace, PC-3.3, with the host they ran on): a small badge on the tool's
 * own card, from the result's {kind: "sandbox", runs: [...]} attachment (engine/sandbox/core/run_cards.py).
 *
 *  showSandboxBadge(turn, result)   the badge before the step's state: the most important fact first, in words and
 *                                   an icon ("Session container · python:3.12-slim", "Bubblewrap", "Not isolated"),
 *                                   the network when it was on; its tooltip and screen-reader label add the runtime
 *                                   and, when the session container was not used, why (in plain words)
 *  sandboxText(run)                 the badge's words and its longer label, for one run
 * Nothing moves: the badge appears with the result (no animation). The icons are hidden from screen readers.
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const KINDS = {
  container: { icon: "📦", label: mark("Container") },
  session: { icon: "📦", label: mark("Session container") },
  bubblewrap: { icon: "🛡", label: mark("Bubblewrap") },
  firejail: { icon: "🛡", label: mark("Firejail") },
  limits: { icon: "⚠", label: mark("Limits only") },
  host: { icon: "⚠", label: mark("Not isolated") },
  off: { icon: "⚠", label: mark("Sandbox off") },
  refused: { icon: "⊘", label: mark("Refused") },
};
// Why a command ran in bubblewrap instead of the session container (engine/sandbox/session/binding.py, manager.py)
const WHY = {
  no_runtime: mark("neither Podman nor Docker is installed"),
  image_missing: mark("the image {image} is not on this computer: CarlEgid never downloads it"),
  build_needed: mark("the devcontainer's image must be built first: CarlEgid never builds it"),
  declaration: mark("the project's container declaration cannot be used"),
  start_failed: mark("the container did not start"),
  setup_failed: mark("the container's setup commands failed"),
  needs_paths: mark("the command needs folders outside the project"),
  gpu: mark("the command needs the GPU"),
  limited_network: mark("the command's network is limited to some sites"),
  host_program: mark("the command uses a program of this computer"),
  no_bash: mark("the image has no bash for the terminal"),
};
const NETWORK = { on: mark("network on"), limited: mark("network limited"),
  "limited (not enforced)": mark("network limited (not enforced)") };

/**
 * The badge's words (short) and label (long) for one run.
 * @param {any} run @returns {{icon: string, text: string, label: string, kind: string}}
 */
export function sandboxText(run) {
  const session = run?.kind === "container" && run.session;
  const kind = session ? "session" : (KINDS[run?.kind] ? run.kind : "bubblewrap");
  const known = KINDS[kind];
  const image = run?.kind === "container" ? String(run.image || "") : "";
  // A remote workspace's command (PC-3.3): the host it ran on is part of the fact
  const where = run?.remote ? t("on {host}", { host: String(run.remote) }) : "";
  const text = [t(known.label), image, where].filter(Boolean).join(" · ");
  const parts = [text];
  if (run?.runtime) parts.push(String(run.runtime));
  if (NETWORK[run?.network]) parts.push(t(NETWORK[run.network]));
  else if (run?.network === "off") parts.push(t("network off"));
  if (run?.session_reason && WHY[run.session_reason]) {
    parts.push(t("not the session container: {why}", {
      why: t(WHY[run.session_reason], { image: run.session_image || "" }) }));
  }
  return { icon: known.icon, text, label: parts.join(" · "), kind };
}

/** @param {any} run */
function badge(run) {
  const { icon, text, label, kind } = sandboxText(run);
  const network = NETWORK[run?.network] ? el("span.sandbox-badge-network", { text: `· ${t(NETWORK[run.network])}` })
    : null;
  return el(`span.sandbox-badge.kind-${kind}`, { title: label, role: "note", "aria-label": t("Sandbox: {label}",
    { label }) }, [el("span.sandbox-badge-icon", { "aria-hidden": "true", text: icon }),
    el("span.sandbox-badge-text", { text }), network]);
}

/**
 * The badge on the tool's card, once per result (a reconnection replays the result: the badge is drawn again).
 * @param {any} turn an assistant turn view (turn_views.js) @param {any} result {call_id, attachments}
 */
export function showSandboxBadge(turn, result) {
  const card = (result?.attachments || []).find((file) => file?.kind === "sandbox");
  const step = card && turn?.toolSteps?.get(result.call_id);
  const runs = Array.isArray(card?.runs) ? card.runs.filter((run) => run && typeof run === "object") : [];
  if (!step || !runs.length) return;
  step.sandboxBadges?.remove();
  step.sandboxBadges = el("span.sandbox-badges", {}, runs.slice(-2).map(badge));
  step.state.before(step.sandboxBadges);
}
