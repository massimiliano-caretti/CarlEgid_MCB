/**
 * PC-8.13: the lines every client shows for a delivery, from the engine's one "delivery" state
 * (engine/coding/verification/delivery_state.py: the "delivery" of the Run view of a coding turn and of a project's
 * view). The web interface (components/run_view.js, components/agents_map_patch.js), the VS Code extension (its Run
 * page and project view) and the terminal (carlegid_cli/delivery.py, the same lines in Python) draw the same lines
 * for the same JSON, so a session resumed in another client shows the same state and the same evidence.
 *
 *   deliveryLines(delivery, t, { state })   [{tone: "ok" | "warn" | "bad" | "muted", text, items?}]: whether the
 *                                           checks still hold (state: false leaves this line to the caller), why,
 *                                           the files changed since, the checks to run again, a part applied, the
 *                                           restore point that undoes the delivery
 *
 * Pure module (no DOM). The file is a UMD script: an ES module import (web interface) or a <script> / require()
 * (VS Code) sets globalThis.CarlEgidDeliveryLines. The copies (interface/js/utils/delivery_lines.js, the canonical
 * one, and integrations/vscode-carlegid/lib/delivery_lines.js) must stay byte-identical: a test checks it.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidDeliveryLines = api;
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const fill = (text, params) => String(text).replace(/\{(\w+)\}/g,
    (match, name) => (params && name in params ? String(params[name]) : match));

  const list = (value) => (Array.isArray(value) ? value.map(String).filter(Boolean) : []);

  /** The lines of a delivery ([] without one). */
  function deliveryLines(delivery, translate, options) {
    const t = typeof translate === "function" ? translate : fill;
    const withState = !options || options.state !== false;
    if (!delivery || typeof delivery !== "object") return [];
    const lines = [];
    const add = (tone, text, items) => lines.push(items ? { tone, text, items } : { tone, text });
    const state = String(delivery.state || "unknown");
    if (withState && state === "current") add("ok", t("The checks hold for the files as they are now"));
    else if (withState && state === "stale") {
      add("warn", t("The files changed after the checks: run them again before relying on them"));
    } else if (withState) add("muted", t("Whether the checks still hold cannot be told"));
    if (state === "stale" && delivery.why) add("muted", t("Why: {why}", { why: delivery.why }));
    const changed = list(delivery.changed);
    if (changed.length) add("muted", t("Changed since the checks: {files}", { files: changed.join(", ") }));
    const rerun = list(delivery.rerun);
    if (rerun.length) add("warn", t("Checks to run again"), rerun);
    const partial = delivery.partial || {};
    if (partial.hunks) {
      add("warn", t("Applied in part: {hunks} of {total} hunks (unverified)",
        { hunks: partial.hunks, total: partial.of || "?" }));
    }
    const checkpoint = delivery.undo && delivery.undo.checkpoint;
    if (checkpoint) add("muted", t("Undo puts the files back from restore point #{id}", { id: checkpoint }));
    return lines;
  }

  return { deliveryLines };
}));
