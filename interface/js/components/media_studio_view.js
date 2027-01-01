// @ts-check
/**
 * The Media studio's results (UNS-11): the jobs (what runs, the tool's own status line, what it made) and the
 * studio's files, each playable or viewable in place and downloadable. Media load only when played (preload none,
 * lazy pictures): a long list costs nothing until it is used.
 *
 *   jobView(job, ctx)        one job; ctx = {client, stop(id), label(operation)}
 *   fileView(file, client)   one file: a player for audio and video, the picture, else a link; always a download
 *   enginesLine(text)        the Translate tab's line from translation_mt status (installed engines and pairs)
 */

import { t, tEngine } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const ACTIVE = ["waiting", "running"];
const STATES = { waiting: "Waiting", running: "Running", done: "Done", failed: "Failed", stopped: "Stopped" };

export function elapsed(job, now = Date.now() / 1000) {
  const seconds = Math.max(0, Math.round((job.finished || now) - (job.started || now)));
  if (seconds < 60) return t("{seconds} s", { seconds });
  return t("{minutes} min {seconds} s", { minutes: Math.floor(seconds / 60), seconds: seconds % 60 });
}

function mediaUrl(client, file, download = false) {
  return client.withToken(client.fileUrl(file, download));
}

export function fileView(file, client) {
  const url = mediaUrl(client, file);
  const shown = file.kind === "audio" ? el("audio.media-studio-player", { src: url, controls: true, preload: "none" })
    : file.kind === "video" ? el("video.media-studio-player", { src: url, controls: true, preload: "none" })
      : file.kind === "image" ? el("img.media-studio-picture", { src: url, alt: file.name, loading: "lazy" }) : null;
  return el("div.media-studio-file-item", {}, [
    el("div.media-studio-file-head", {}, [
      el("span.media-studio-file-name", { text: file.name, title: file.name }),
      el("a.media-studio-download", { href: mediaUrl(client, file, true), download: file.name, text: t("Download") })]),
    shown]);
}

function draftsTable(drafts) {
  return el("table.media-studio-drafts", {}, [
    el("tr", {}, [el("th", { text: t("Text") }), el("th", { text: t("Draft translation") })]),
    ...drafts.map((item) => el("tr", {}, [el("td", { text: item.source || "" }), el("td", { text: item.draft || "" })]))]);
}

export function jobView(job, ctx) {
  const active = ACTIVE.includes(job.state);
  const status = job.status?.text ? tEngine(job.status.text, job.status.key, job.status.params) : "";
  const head = el("div.media-studio-job-head", {}, [
    el("span.media-studio-job-label", { text: ctx.label(job.operation) }),
    el(`span.media-studio-state.${job.state}`, { text: t(STATES[job.state] || job.state) }),
    el("span.media-studio-elapsed", { text: elapsed(job) }),
    job.temporary ? el("span.media-studio-badge", { text: t("Temporary") }) : null,
    active ? el("button.button.media-studio-stop", { type: "button", text: t("Stop"), onclick: () => ctx.stop(job.id) }) : null]);
  const parts = [head];
  if (active && status) parts.push(el("p.media-studio-status", { text: status }));
  if (job.state === "failed" && job.error) parts.push(el("p.media-studio-job-error", { text: job.error }));
  if (job.drafts?.length) parts.push(draftsTable(job.drafts));
  else if (job.state === "done" && job.text) {
    parts.push(el("details.media-studio-text", { open: job.text.length < 1500 }, [
      el("summary", { text: t("Result") }), el("pre", { text: job.text })]));
  }
  if (job.files?.length) parts.push(el("div.media-studio-files", {}, job.files.map((file) => fileView(file, ctx.client))));
  return el(`article.media-studio-job.${job.state}`, { "data-job": job.id }, parts);
}

/** translation_mt status (its JSON text) as one line: each engine, installed or not, and its language pairs. */
export function enginesLine(text) {
  let status;
  try { status = JSON.parse(text); } catch { return ""; }
  const names = { argos: "Argos Translate", opus_mt: "OPUS-MT" };
  return Object.entries(status || {}).map(([engine, info]) => {
    const pairs = (info?.directions || []).join(", ");
    return info?.installed ? `${names[engine] || engine}: ${pairs || t("no language pair installed")}`
      : `${names[engine] || engine}: ${t("not installed")}`;
  }).join(" · ");
}
