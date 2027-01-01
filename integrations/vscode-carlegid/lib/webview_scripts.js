/**
 * The scripts of the chat webview (src/chat_panel.js), in their loading order: each one uses the globals the earlier
 * ones define. The chat script itself is split into ordered parts sharing one global scope (CHAT_SCRIPTS: media/
 * chat_base.js ... media/chat.js, the last one); the tests run their concatenation.
 *
 * Pure module (tested with `node --test`).
 */

"use strict";

const WEBVIEW_SCRIPTS = [
  ["lib", "markdown_lite.js"], ["lib", "question_cards.js"], ["lib", "agent_lists.js"], ["lib", "tour_view.js"],
  ["lib", "delivery_lines.js"], ["lib", "render.js"],
  ["lib", "mentions.js"], ["lib", "tool_rows.js"], ["lib", "tool_step_text.js"],
  ["lib", "code_render.js"], ["lib", "day_divider.js"],
  ["media", "highlight.min.js"], ["media", "icons.js"],
  ["media", "chat_base.js"], ["media", "chat_composer.js"], ["media", "chat_popups.js"], ["media", "chat_status.js"],
  ["media", "chat_turns.js"], ["media", "chat_steps.js"], ["media", "chat_cards.js"], ["media", "chat_web.js"], ["media", "chat.js"],
];
const CHAT_SCRIPTS = WEBVIEW_SCRIPTS.filter(([folder, name]) => folder === "media" && name.startsWith("chat"))
  .map(([, name]) => name);

module.exports = { WEBVIEW_SCRIPTS, CHAT_SCRIPTS };
