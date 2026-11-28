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
 *   observeArtifactWriting(event)   every chat event (chat_events.js): cheap unless a writing state is shown
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { KINDS } from "./artifacts_api.js";
import { openPanelHost, panelElement } from "./artifact_panel.js";

const FENCE = /```[^\n`]*\n([\s\S]*?)(?:```|$)/;
const MAX_SHOWN = 200_000;

/** @type {{host: any, text: string, pre: HTMLElement, clock: HTMLElement, started: number, timer: any} | null} */
let writing = null;

/** The text of the first fenced block of an answer so far ("" before its first line). @param {string} answer */
export function fencedSoFar(answer) {
  const found = FENCE.exec(String(answer || ""));
  return found ? found[1] : "";
}

function stop() {
  if (!writing) return;
  clearInterval(writing.timer);
  const { host } = writing;
  writing = null;
  if (host.body?.isConnected && host.body.querySelector?.(".artifact-writing")) host.close();
}

/** @param {{kind?: string|null}} event */
function start(event) {
  const panel = panelElement();
  if (!panel || (!panel.hidden && !panel.querySelector(".artifact-writing"))) return;   // an artifact is shown
  stop();
  const kind = KINDS[event.kind || ""] || KINDS.page;
  const host = openPanelHost({ onClose: () => { if (writing?.host === host) { clearInterval(writing.timer); writing = null; } } });
  if (!host) return;
  const clock = el("span.artifact-writing-clock", { text: "0 s" });
  const pre = el("pre.artifact-writing-text", { "aria-live": "off" });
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
    el("div.artifact-writing-body", {}, [el("div.artifact-writing-bar", { "aria-hidden": "true" }), pre]),
  ]));
  const started = Date.now();
  writing = { host, text: "", pre, clock, started,
    timer: setInterval(() => { if (writing) writing.clock.textContent = `${Math.round((Date.now() - started) / 1000)} s`; }, 1000) };
}

/** @param {any} event a chat stream event */
export function observeArtifactWriting(event) {
  const type = event?.type;
  if (type === "artifact_writing") { start(event); return; }
  if (!writing) return;
  if (type === "token" && typeof event.text === "string") {
    if (writing.text.length > MAX_SHOWN) return;
    writing.text += event.text;
    const shown = fencedSoFar(writing.text);
    if (shown && writing.pre.textContent !== shown) writing.pre.textContent = shown;
  } else if (type === "done" || type === "error" || (type === "activity" && event.phase === "done") || (type === "tool_result" && event.name === "artifact_publish" && !event.ok)) {
    stop();
  }
}
