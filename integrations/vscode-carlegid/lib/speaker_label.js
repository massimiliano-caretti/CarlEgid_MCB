/**
 * The speaker label before every message of a chat ("First.Last:", CarlEgid's "CarlEgid.SYSTEM:"), drawn by the
 * VS Code chat panel (media/chat_turns.js) from the chat's interlocutor (the owner, 2026-11-21): never written into
 * the message text, never sent to the model, never copied with a message. The engine no longer names an
 * interlocutor, so only an older or imported chat that has one is labelled; the web chat draws no label at all
 * (UI-26, the Entity: its copy of this file was deleted on 2026-12-15).
 *
 *   chatLabels(conversation)        {assistant, user} from the conversation's "interlocutor": {id, label} and
 *                                   "user_label" fields; null when the engine sends no interlocutor (chat spaces
 *                                   off, an older engine): then no label is drawn, as before
 *   assistantLabel(labels, speaker) the label of an answer: the group chat's speaker card (its "label", else its
 *                                   "name") or the chat's interlocutor; "" when there are no labels
 *   labelText(label)                "First.Last:" ("" for no label)
 *
 * Pure module (no DOM). The file is a UMD script: a <script> (VS Code webview) sets globalThis.CarlEgidSpeakerLabel;
 * node's require() also returns it.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidSpeakerLabel = api;    // also under node: an ES module importing this file sees it as CommonJS
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  /** The trimmed text of a label field, "" for anything else. */
  function clean(value) {
    return typeof value === "string" ? value.trim() : "";
  }

  function chatLabels(conversation) {
    const assistant = clean(conversation && conversation.interlocutor && conversation.interlocutor.label);
    if (!assistant) return null;
    return { assistant, user: clean(conversation.user_label) };
  }

  function assistantLabel(labels, speaker) {
    if (!labels) return "";
    return (speaker && (clean(speaker.label) || clean(speaker.name))) || labels.assistant;
  }

  function labelText(label) {
    const text = clean(label);
    return text ? `${text}:` : "";
  }

  return { chatLabels, assistantLabel, labelText };
}));
