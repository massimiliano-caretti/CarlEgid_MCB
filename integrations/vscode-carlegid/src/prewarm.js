/**
 * Pre-warm on panel open (PC-2.4, docs/research/2026-12-09-editor-first-token.md): when a chat panel opens, the
 * engine is asked to load the model of the next turn in advance (POST /api/editor/prewarm), so the first answer
 * does not wait for the load.
 *
 * The engine decides, never the panel: residency.prewarm_on_open is OFF by default (the GPU and Ollama are shared),
 * and when on it loads only while CarlEgid and the GPU are idle, only a model that fits beside the loaded ones (it
 * never evicts or unloads a model), and answers at once (the load runs in the background). An engine without the
 * route does not list "prewarm" among its capabilities: nothing is asked.
 */

"use strict";

/** The engine's answer ({state: off | loaded | loading | skipped, model, reason}), null when not asked or failed. */
async function prewarm(app, features) {
  if (!Array.isArray(features) || !features.includes("prewarm")) return null;
  const model = app.options().model;
  try {
    return await app.client.request("/api/editor/prewarm", { method: "POST",
      body: { conversation_id: app.conversationId || null, model: model && model !== "auto" ? model : null } });
  } catch (_) {
    return null;                                     // a help: the turn loads its model as before
  }
}

module.exports = { prewarm };
