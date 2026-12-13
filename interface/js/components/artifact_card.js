// @ts-check
/**
 * Chat card of an artifact (docs/ARTIFACTS.md §7): when the assistant's artifact_publish tool creates or updates one,
 * its result ({artifact_id, url, version}) becomes a card under the answer with "Open the artifact", which opens it in
 * the panel beside the chat (artifact_viewer.js, loaded on demand). The history redraw shows the same card from the
 * saved tool result. chat_events.js (live) and chat_view.js (history) call showArtifactCard after a tool result
 * (turn_views.js is over its size limit and may not grow); a live one also opens the panel at once (not on a phone,
 * where the panel would cover the chat) and tells the chat's artifact list; a panel already showing that artifact moves to
 * the new version (artifact_viewer.js showLatest).
 */

import { t } from "../i18n/index.js";
import { TEXTS, kindText, nounOf } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { KINDS, announceChange, kindOf } from "./artifacts_api.js";

const PHONE_WIDTH = 768;          // = artifact_panel.js PHONE_WIDTH (that module loads only with the viewer)

/** Opens the artifact in the panel (the viewer module is loaded then). */
export function openArtifact(client, id) {
  return import("./artifact_viewer.js").then((m) => m.openArtifactViewer(client, id));
}

/** The tools whose result names an artifact to open. */
export const ARTIFACT_RESULT_TOOLS = new Set(["artifact_publish"]);

/** The first JSON object of a tool output (the whole text, or the {...} inside it); null when there is none. */
function jsonObject(output) {
  if (output && typeof output === "object") return output;
  const text = String(output || "").trim();
  for (const candidate of [text, text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1)]) {
    if (!candidate.startsWith("{")) continue;
    try {
      const value = JSON.parse(candidate);
      if (value && typeof value === "object" && !Array.isArray(value)) return value;
    } catch (_) { /* not JSON: the next candidate */ }
  }
  return null;
}

/** {id, url, version, title, kind} of an artifact tool's result, or null (another tool, an error, no id). */
export function artifactFromToolResult(name, output) {
  if (!ARTIFACT_RESULT_TOOLS.has(name)) return null;
  const value = jsonObject(output);
  const id = value?.artifact_id ?? value?.artifact?.id ?? value?.id;
  if (typeof id !== "string" && typeof id !== "number") return null;
  if (!/^[A-Za-z0-9_-]{1,80}$/.test(String(id))) return null;
  const version = Number(value.version ?? value.artifact?.current_version);
  return {
    id: String(id), url: typeof value.url === "string" ? value.url : "",
    version: Number.isFinite(version) && version > 0 ? version : null,
    title: String(value.title ?? value.artifact?.title ?? ""), kind: kindOf(value.artifact || value),
  };
}

/**
 * The card. context.client opens the viewer; without one (a shared, read-only chat) the card has no button.
 * @param {{id: string, url: string, version: number | null, title: string, kind: string}} artifact
 * @param {{client?: any}} context
 */
export function renderArtifactCard(artifact, context = {}) {
  const kind = KINDS[artifact.kind] || KINDS.page;
  const status = artifact.version && artifact.version > 1
    ? kindText(artifact, TEXTS.updated, { version: artifact.version })
    : kindText(artifact, TEXTS.created);
  const canOpen = Boolean(context.client?.request);
  const open = canOpen ? el("button.button.small.artifact-card-open", {
    text: kindText(artifact, TEXTS.open),
    onclick: (event) => { event?.stopPropagation?.(); openArtifact(context.client, artifact.id); },
  }, [icon(LUCIDE.chevronRight)]) : null;
  return el(`div.artifact-card${canOpen ? ".clickable" : ""}`, {
    "data-artifact-id": artifact.id,
    onclick: canOpen ? () => openArtifact(context.client, artifact.id) : null,
  }, [
    el("span.artifact-card-icon", {}, [icon(kind.icon)]),
    el("div.artifact-card-text", {}, [
      el("strong", { text: artifact.title || nounOf(artifact) }),
      el("div.muted", { text: `${t(kind.label)} · ${status}` }),
    ]),
    open,
  ]);
}

/**
 * After a tool result: the card under the turn when the tool was artifact_publish and it succeeded.
 * @param {{toolSteps?: Map<string, {name: string}>, attachments?: HTMLElement, context?: any}} turn an AssistantTurnView
 * @param {{call_id?: string, ok?: boolean, output?: any}} result
 * @param {{live?: boolean}} [options] live: the answer in progress (chat_events.js), not the history redraw
 */
export function showArtifactCard(turn, { call_id: callId, ok, output }, { live = false } = {}) {
  const artifact = ok && callId ? artifactFromToolResult(turn?.toolSteps?.get(callId)?.name, output) : null;
  placeCard(turn, artifact, live);
}

/** The artifact of a card attachment ({kind: "artifact", id, title, artifact_kind, version, url}), or null. */
export function artifactFromAttachment(file) {
  if (file?.kind !== "artifact" || !/^[A-Za-z0-9_-]{1,80}$/.test(String(file.id ?? ""))) return null;
  const version = Number(file.version);
  return { id: String(file.id), url: typeof file.url === "string" ? file.url : "", title: String(file.title ?? ""),
    version: Number.isFinite(version) && version > 0 ? version : null, kind: kindOf({ kind: file.artifact_kind }) };
}

/**
 * A card attachment (artifact_publish's result, or the artifact CarlEgid made from the answer:
 * engine/assistant/artifacts/answer_fallback.py): the same card, once per artifact version in a turn.
 * @param {{attachments?: HTMLElement, context?: any}} turn
 * @param {any} file
 * @param {{live?: boolean}} [options]
 */
export function showArtifactAttachment(turn, file, { live = false } = {}) {
  placeCard(turn, artifactFromAttachment(file), live);
}

function placeCard(turn, artifact, live) {
  if (!artifact || !turn?.attachments) return;
  const key = `${artifact.id}:${artifact.version ?? ""}`;
  const shown = Array.from(turn.attachments.children || []).some((node) => node?.dataset?.artifactKey === key);
  if (!shown) {
    const node = renderArtifactCard(artifact, turn.context || {});
    if (node.dataset) node.dataset.artifactKey = key;
    turn.attachments.append(node);
  }
  announceChange({ id: artifact.id });
  const wide = typeof window === "undefined" || !(Number(window.innerWidth) > 0) || window.innerWidth >= PHONE_WIDTH;
  // the panel already showing it moves to the new version ("Updated to v3"); a wide window opens it otherwise
  if (live && turn.context?.client?.request) {
    import("./artifact_viewer.js").then((m) => m.showLatest(turn.context.client, artifact.id, artifact.version, { open: wide }))
      .catch(() => {});
  }
}
