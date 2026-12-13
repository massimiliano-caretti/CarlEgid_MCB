// @ts-check
/**
 * The artifact being written (docs/ARTIFACTS.md §7): when an artifact turn starts the engine sends
 * "artifact_writing" {kind, chosen} (engine/agents/chat/turn_phases/loop_run.py) and the panel beside the chat shows
 * at once "Writing the artifact…" with the kind and the seconds going by. The local model's artifact_publish call
 * arrives whole at its end (Ollama streams nothing of a tool call: measured, see the report), so this state is what
 * the user sees meanwhile; when the model writes the artifact in the answer instead (a fenced block, which CarlEgid
 * then publishes itself: answer_fallback.py), the block's text grows in the panel as the tokens come.
 * The real artifact takes the panel's place when its card opens it (the tool result); the state goes at the end of
 * the turn otherwise. Nothing happens on a page without the panel, nor over an artifact already shown.
 *
 * Live preview (interface.artifact_live_preview, on by default; artifact_live.js): a backend that streams the call
 * (llama-server, an OpenAI-compatible or Anthropic endpoint, a call written as text) sends its content as
 * "artifact_draft" {text, at} events (engine/assistant/artifacts/draft_stream.py), and the panel builds the artifact
 * up from them, or from the fenced block, as it is written. A gap in the offsets (a part missed by a reconnection)
 * stops the preview there; the timer always stays.
 *
 *   observeArtifactWriting(event, client)   every chat event (chat_events.js): cheap unless a writing state is shown
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { el, icon } from "../utils/dom.js";
import { KINDS } from "./artifacts_api.js";
import { openPanelHost, panelElement } from "./artifact_panel.js";

const FENCE = /```[^\n`]*\n([\s\S]*?)(?:```|$)/;
const FENCE_LANGUAGE = /```([\w+-]*)/;
const MAX_SHOWN = 200_000;
const MAX_DRAFT = 400_000;                // = draft_stream.py MAX_DRAFT_CHARS
/** A fence's language -> the kind its preview is drawn as. @type {Record<string, string>} */
const FENCE_KINDS = { html: "page", htm: "page", svg: "svg", mermaid: "mermaid", mmd: "mermaid", markdown: "document",
  md: "document", jsx: "react", tsx: "react", react: "react" };

/** @typedef {{element: HTMLElement, push: (text: string, info?: {kind?: string, path?: string}) => void, finish: () => void, destroy: () => void}} LivePreview */
/** @type {{host: any, text: string, pre: HTMLElement, clock: HTMLElement, started: number, timer: any, kind: string|null,
 *   client: any, draft: string, gap: boolean, live: LivePreview|null, loading: boolean, info: {kind?: string, path?: string},
 *   liveSlot: HTMLElement, complete?: boolean} | null} */
let writing = null;

/** The text of the first fenced block of an answer so far ("" before its first line). @param {string} answer */
export function fencedSoFar(answer) {
  const found = FENCE.exec(String(answer || ""));
  return found ? found[1] : "";
}

/** The kind a fenced block's language names ("" when none). @param {string} answer */
export function fenceKind(answer) {
  const found = FENCE_LANGUAGE.exec(String(answer || ""));
  return found ? FENCE_KINDS[found[1].toLowerCase()] || "" : "";
}

/** Whether the panel builds the artifact up as it is written (interface.artifact_live_preview). */
export function livePreviewOn() {
  return appState.get("config")?.artifact_live_preview !== false;
}

/** The draft so far into the live preview (made at its first text); false when the preview is off. @param {string} text */
function showLive(text) {
  if (!writing || !text || !livePreviewOn()) return false;
  if (writing.live) { writing.live.push(text, writing.info); return true; }
  if (writing.loading) return true;
  const made = writing;
  made.loading = true;
  import("./artifact_live.js").then(({ createLivePreview }) => {
    if (writing !== made) return;
    made.live = createLivePreview({ kind: made.info.kind || made.kind, path: made.info.path, client: made.client });
    made.liveSlot.replaceChildren(made.live.element);
    made.liveSlot.hidden = false;
    made.pre.hidden = true;
    made.live.push(made.draft || fencedSoFar(made.text), made.info);
    if (made.complete) made.live.finish();
  }).catch(() => { made.loading = false; });
  return true;
}

function stop() {
  if (!writing) return;
  clearInterval(writing.timer);
  const { host } = writing;
  writing.live?.destroy();
  writing = null;
  if (host.body?.isConnected && host.body.querySelector?.(".artifact-writing")) host.close();
}

/** @param {{kind?: string|null}} event @param {any} [client] */
function start(event, client = null) {
  const panel = panelElement();
  if (!panel || (!panel.hidden && !panel.querySelector(".artifact-writing"))) return;   // an artifact is shown
  stop();
  const kind = KINDS[event.kind || ""] || KINDS.page;
  const host = openPanelHost({ onClose: () => { if (writing?.host === host) { clearInterval(writing.timer); writing.live?.destroy(); writing = null; } } });
  if (!host) return;
  const clock = el("span.artifact-writing-clock", { text: "0 s" });
  const pre = el("pre.artifact-writing-text", { "aria-live": "off" });
  const liveSlot = el("div.artifact-writing-live", { hidden: true });
  host.body.append(el("div.artifact-writing", { role: "status" }, [
    el("header.artifact-header", {}, [
      el("div.artifact-heading", {}, [
        el("span.artifact-kind-icon", { "aria-hidden": "true" }, [icon(kind.icon)]),
        el("div.artifact-heading-text", {}, [
          el("h2.artifact-title", { text: t("Writing the artifact…") }),
          el("span.artifact-subtitle", { text: t(kind.label) }),
        ]),
      ]),
      clock,
    ]),
    el("div.artifact-writing-body", {}, [el("div.artifact-writing-bar", { "aria-hidden": "true" }), pre, liveSlot]),
  ]));
  const started = Date.now();
  writing = { host, text: "", pre, clock, started, kind: event.kind || null, client, draft: "", gap: false, live: null,
    loading: false, info: {}, liveSlot,
    timer: setInterval(() => { if (writing) writing.clock.textContent = `${Math.round((Date.now() - started) / 1000)} s`; }, 1000) };
}

/** A part of the call's content (draft_stream.py): appended where its offset says, else the preview stops. @param {any} event */
function draft(event) {
  if (!writing || writing.gap) return;
  if (event.at === 0 && writing.draft) writing.draft = "";            // a new call: its draft starts again
  if (event.at !== writing.draft.length || writing.draft.length > MAX_DRAFT) { writing.gap = true; return; }
  writing.draft += event.text;
  for (const key of ["kind", "path"]) if (typeof event[key] === "string" && event[key]) writing.info[/** @type {"kind"|"path"} */ (key)] = event[key];
  if (!showLive(writing.draft) && writing.pre.textContent !== writing.draft) writing.pre.textContent = writing.draft.slice(0, MAX_SHOWN);
  if (event.complete) { writing.complete = true; writing.live?.finish(); }
}

/** @param {any} event a chat stream event @param {any} [client] the chat's engine client (a diagram is drawn by it) */
export function observeArtifactWriting(event, client = null) {
  const type = event?.type;
  if (type === "artifact_writing") { start(event, client); return; }
  if (!writing) return;
  if (type === "artifact_draft" && typeof event.text === "string") {
    draft(event);
  } else if (type === "token" && typeof event.text === "string") {
    if (writing.text.length > MAX_SHOWN || writing.draft) return;
    writing.text += event.text;
    const shown = fencedSoFar(writing.text);
    if (shown && !writing.info.kind) writing.info.kind = fenceKind(writing.text) || undefined;
    if (shown && !showLive(shown) && writing.pre.textContent !== shown) writing.pre.textContent = shown;
  } else if (type === "done" || type === "error" || (type === "activity" && event.phase === "done") || (type === "tool_result" && event.name === "artifact_publish" && !event.ok)) {
    stop();
  }
}
