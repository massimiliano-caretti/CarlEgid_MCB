// @ts-check
/**
 * The transcript of a recording in step with its audio (GRK-15): Record mode keeps every chunk as its own audio file
 * and its timed segments (and words, with speaker labels on): GET /api/record/{id}/timeline. The word being played
 * (or the segment, when the chunk has no word times) is lit; a click on a word, or Enter on it, plays from there;
 * the speed changes without losing the place; at the end of a chunk the next one plays. The audio is streamed from
 * the engine (GET /api/record/{id}/chunks/{n}/audio), never copied into the page.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const SPEEDS = [0.75, 1, 1.25, 1.5, 2];

/** The index of the timed piece playing at `time` ([start, end] pairs sorted by start), -1 before the first. */
export function activeIndex(times, time) {
  let low = 0, high = times.length - 1, found = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (times[middle][0] <= time) { found = middle; low = middle + 1; } else high = middle - 1;
  }
  return found;
}

/** The pieces a chunk is lit by: its words when it has them, else its segments ({start, end, text}). */
export function piecesOf(chunk) {
  const pieces = [];
  for (const segment of chunk.segments || []) {
    if ((segment.words || []).length) {
      for (const [start, end, word] of segment.words) pieces.push({ start, end, text: String(word).trim() });
    } else {
      pieces.push({ start: segment.start, end: segment.end, text: segment.text });
    }
  }
  return pieces.filter((piece) => piece.text);
}

/** @param {any} client @param {string} recordingId */
export async function openRecordPlayer(client, recordingId) {
  let data;
  try {
    data = await client.request(`/api/record/${recordingId}/timeline`);
  } catch (error) {
    showToast(error.message, { error: true });
    return;
  }
  const chunks = (data.chunks || []).filter((chunk) => chunk.audio && (chunk.segments || []).length);
  const audio = /** @type {HTMLAudioElement} */ (el("audio", { controls: true, preload: "metadata" }));
  const { body, footer, close } = openDialog(/** @type {any} */ ({ title: t("Listen with the transcript"), wide: true,
    onClose: () => { audio.pause(); audio.removeAttribute("src"); } }));
  if (!chunks.length) {
    body.append(el("p.muted", { text: t("Nothing to play: the audio or its transcript is not there") }));
    footer.append(el("button.button", { text: t("Close"), onclick: () => close() }));
    return;
  }
  const speed = el("select", { "aria-label": t("Speed") }, SPEEDS.map((value) => el("option", {
    value: String(value), text: `${value}×`, selected: value === 1 })));
  speed.addEventListener("change", () => { audio.playbackRate = Number(speed.value) || 1; });
  const text = el("div.record-transcript.record-player-text");
  const views = chunks.map((chunk) => {
    const pieces = piecesOf(chunk);
    const nodes = pieces.map((piece) => el("span.record-piece", { tabindex: "0", role: "button", text: `${piece.text} ` }));
    nodes.forEach((node, n) => {
      const play = () => seek(chunks.indexOf(chunk), pieces[n].start);
      node.addEventListener("click", play);
      node.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); play(); } });
    });
    text.append(el("p.record-chunk", {}, nodes));
    return { chunk, times: pieces.map((piece) => [piece.start, piece.end]), nodes };
  });
  let current = -1, lit = null;

  function load(position) {
    if (position === current) return;
    current = position;
    audio.src = client.withToken(client.url(`/api/record/${recordingId}/chunks/${chunks[position].index}/audio`));
    audio.playbackRate = Number(speed.value) || 1;
  }

  function seek(position, time) {
    load(position);
    const go = () => { audio.currentTime = Math.max(0, time); audio.play().catch(() => {}); };
    if (audio.readyState >= 1) go(); else audio.addEventListener("loadedmetadata", go, { once: true });
  }

  function follow() {
    const view = views[current];
    if (!view) return;
    const index = activeIndex(view.times, audio.currentTime);
    const node = index >= 0 ? view.nodes[index] : null;
    if (node === lit) return;
    lit?.classList.remove("playing");
    lit = node;
    if (node) {
      node.classList.add("playing");
      node.scrollIntoView({ block: "nearest" });
    }
  }

  let frame = 0;
  const loop = () => { follow(); frame = audio.paused ? 0 : requestAnimationFrame(loop); };
  audio.addEventListener("play", () => { if (!frame) frame = requestAnimationFrame(loop); });
  audio.addEventListener("seeked", follow);
  audio.addEventListener("ended", () => { if (current + 1 < chunks.length) seek(current + 1, 0); });
  load(0);
  body.append(el("div.record-player-bar", {}, [audio, el("label.record-player-speed", {}, [t("Speed"), speed])]), text,
    el("p.muted", { text: t("Click a word to play from there. The transcript is automatic: it can contain mistakes.") }));
  footer.append(el("button.button", { text: t("Close"), onclick: () => close() }));
}
