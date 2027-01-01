/**
 * The app events the chat panel only forwards to its webview, unchanged (src/chat_panel.js): the user's message, the
 * engine's version (known late, after the panel opened, or changed by an update: the header shows it) and the options.
 */

"use strict";

/** The subscriptions that post those events to the webview; `post(message)` is the panel's. */
function forwarded(app, post) {
  return [
    app.on("user", (data) => post({ type: "user", ...data })),
    app.on("version", (data) => post({ type: "version", version: (data && data.version) || "" })),
    app.on("options", (options) => post({ type: "options", options })),
  ];
}

module.exports = { forwarded };
