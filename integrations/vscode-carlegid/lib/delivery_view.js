/**
 * PC-8.13: the delivery state in VS Code, the HTML of the Run page's delivery block and of the project view
 * (src/project_view.js), from the engine's one "delivery" state (engine/coding/verification/delivery_state.py) and
 * the lines the web interface and the terminal draw too (lib/delivery_lines.js, a byte-identical copy of
 * interface/js/utils/delivery_lines.js).
 *
 *   deliveryHtml(delivery, t)            the state, the files changed since, the checks to run again, a part
 *                                        applied, the restore point; "Run the checks again" when the turn has a
 *                                        recorded environment (data-action="recheck")
 *   projectHtml(view, files, t)          a project as on the web board: status, outcome, base, the checks, the
 *                                        delivery block, the files (open, diff) with one box per hunk, and Apply
 *                                        (all, or the ticked hunks), Run the checks again, Undo, the board
 *
 * Every value from the engine is escaped (lib/render.js). Buttons carry data-action attributes: the page script of
 * the panel posts them. Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const { deliveryLines } = require("./delivery_lines.js");
const { escapeHtml } = require("./render.js");

const identity = (text, params) => String(text).replace(/\{(\w+)\}/g,
  (match, name) => (params && name in params ? String(params[name]) : match));

const attr = (value) => escapeHtml(value).replace(/"/g, "&quot;");

function button(action, label, data = {}, kind = "") {
  const extra = Object.entries(data).map(([key, value]) => ` data-${key}="${attr(value)}"`).join("");
  return `<button type="button" class="btn ${kind}" data-action="${action}"${extra}>${escapeHtml(label)}</button>`;
}

function deliveryHtml(delivery, t = identity) {
  if (!delivery || typeof delivery !== "object") return "";
  const item = (text) => `<li><code>${escapeHtml(text)}</code></li>`;
  const items = (line) => (line.items ? `<ul class="delivery-rerun">${line.items.map(item).join("")}</ul>` : "");
  const rows = deliveryLines(delivery, t)
    .map((line) => `<p class="delivery-line ${attr(line.tone)}">${escapeHtml(line.text)}</p>${items(line)}`);
  const recheck = delivery.kind === "turn" && delivery.recheck && delivery.recheck.kind === "environment"
    ? button("recheck", t("Run the checks again"), { record: delivery.recheck.id }) : "";
  return `<div class="card delivery-state" data-state="${attr(delivery.state || "unknown")}">`
    + `<div class="card-header"><strong>${escapeHtml(t("Delivery"))}</strong></div>${rows.join("")}`
    + (recheck ? `<div class="card-actions">${recheck}</div>` : "") + "</div>";
}

const CHECKS = {
  verified: "Verified: the project's tests pass on exactly this combination",
  partial: "Partly verified: the only failures are ones the base has too",
  failed: "Not verified: a test fails on this combination that passes without it",
  running: "Checking: the project's tests run on exactly this combination",
  unverified: "Not verified: nothing proved this combination works",
};

function hunkLines(hunk) {
  const strip = (line) => String(line).replace(/\r?\n$/, "");
  return [...(hunk.removed || []).map((line) => `-${strip(line)}`),
    ...(hunk.added || []).map((line) => `+${strip(line)}`)].join("\n");
}

function projectHtml(view, files = [], t = identity) {
  const patch = view.integration || {};
  const checks = String((patch.checks || {}).state || "");
  const state = CHECKS[checks] ? checks : "unverified";
  const found = view.outcome || {};
  const outcome = found.level ? `<p class="outcome ${attr(found.level)}">`
    + `${escapeHtml(`${found.label || found.level}${found.why ? `: ${found.why}` : ""}`)}</p>` : "";
  const ready = patch.status === "ready";
  const fileRows = (files.length ? files : (patch.files || [])).map((file) => {
    const hunks = ready ? (file.hunks || []).map((hunk) => `<label class="hunk"><input type="checkbox" checked`
      + ` data-path="${attr(file.path)}" data-hunk="${attr(hunk.id)}"><pre>${escapeHtml(hunkLines(hunk))}</pre>`
      + "</label>").join("") : "";
    return `<li>${button("open-file", file.path, { path: file.path }, "link")}`
      + ` <span class="muted">${escapeHtml(file.status || "")}</span>`
      + ` ${button("open-diff", t("Diff"), { path: file.path })}${hunks}</li>`;
  }).join("");
  const actions = [
    ready && state === "verified" ? button("apply", t("Apply…"), {}, "primary") : "",
    ready && state !== "verified" ? button("apply", t("Apply unverified…"), {}, "danger") : "",
    ready ? button("apply-hunks", t("Apply the chosen hunks…")) : "",
    ready ? button("recheck", t("Run the checks again")) : "",
    patch.status === "applied" && patch.checkpoint ? button("undo", t("Undo…"), {}, "danger") : "",
    button("board", t("Open the agents board in the browser")), button("refresh", t("Refresh")),
  ].filter(Boolean).join("");
  return `<h2>${escapeHtml(view.title || "")}</h2>`
    + `<p class="muted">${escapeHtml(view.status || "")} · ${escapeHtml(view.folder || "")}</p>${outcome}`
    + (view.base ? `<p class="muted">${escapeHtml(t("Base: {base}", { base: view.base }))}</p>` : "")
    + (patch.status && patch.status !== "none" ? `<p class="checks ${attr(state)}">${escapeHtml(t(CHECKS[state]))}`
      + `${(patch.checks || {}).why ? ` (${escapeHtml(patch.checks.why)})` : ""}</p>` : "")
    + deliveryHtml(view.delivery, t)
    + (fileRows ? `<ul class="files">${fileRows}</ul>` : "")
    + `<div class="card-actions">${actions}</div>`;
}

module.exports = { deliveryHtml, projectHtml, hunkLines, CHECKS };
