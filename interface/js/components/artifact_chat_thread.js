// @ts-check
/**
 * The message list of the chat inside an artifact (artifact_chat_pane.js): the artifact's own conversation drawn from
 * its saved messages, and the answer being streamed.
 *
 *   createThread(container)   {renderHistory(messages), addUser(text, files), startAnswer() -> answer, empty(), clear()}
 *   answer                    {handle(event) -> what it saw, finish(), showError(text)}: the stream events of one turn
 *                             (token, message_start / end, tool_call, tool_result, attachment, status, error);
 *                             handle() returns {published: version} when artifact_publish (or CarlEgid's own change
 *                             from the answer, an artifact attachment) made a new version, so the pane moves the view
 *
 * Text is rendered as Markdown (utils/markdown.js: sanitised), at most once per animation frame while it streams. A
 * published version shows as a small "Version 3" line in the answer, also in the saved history.
 */

import { mark, t, tEngine } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";

const TOOL_LABELS = { artifact_publish: mark("Writing the new version…"), artifact_read: mark("Reading the current version…") };

/** The version an artifact_publish result names, or null. @param {any} output */
export function publishedVersion(output) {
  let value = output;
  if (typeof output === "string") {
    const text = output.trim();
    try { value = JSON.parse(text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1)); } catch (_) { value = null; }
    if (!value) {
      const found = text.match(/version\s+(\d+)/i);
      return found ? Number(found[1]) : null;
    }
  }
  const version = Number(value?.version ?? value?.artifact?.current_version ?? value?.current_version);
  return Number.isFinite(version) && version > 0 ? version : null;
}

/** @type {((text: string) => HTMLElement) | null} */
let renderMarkdown = null;
/** The Markdown renderer, loaded with the first message (utils/markdown.js needs the page's marked library). */
export function loadMarkdown() {
  return import("../utils/markdown.js").then((m) => { renderMarkdown = m.renderMarkdown; }).catch(() => {});
}

function markdownNode(text) {
  try { return renderMarkdown ? renderMarkdown(text) : el("div.markdown", { text }); } catch (_) { return el("div.markdown", { text }); }
}

function versionLine(version) {
  return el("div.artifact-chat-version", {}, [icon(LUCIDE.history), el("span", { text: t("Version {version}", { version }) })]);
}

/** @param {HTMLElement} container */
export function createThread(container) {
  const scroll = () => { container.scrollTop = container.scrollHeight; };

  const userBubble = (text, files = []) => el("div.artifact-chat-message.user", {}, [
    el("div.artifact-chat-bubble", { text }),
    files.length ? el("div.artifact-chat-files", {}, files.map((file) => el("span.artifact-chat-file", {}, [
      icon(LUCIDE.paperclip), el("span", { text: file.filename || file.name || t("File") })]))) : null,
  ]);

  const assistantBubble = () => {
    const body = el("div.artifact-chat-text");
    const activity = el("div.artifact-chat-activity", { hidden: true, role: "status" });
    const extra = el("div.artifact-chat-extra");
    const node = el("div.artifact-chat-message.assistant", {}, [body, activity, extra]);
    return { node, body, activity, extra };
  };

  const thread = {
    empty: () => !container.querySelector(".artifact-chat-message"),
    clear: () => container.replaceChildren(),

    /** The saved messages: user and assistant text, versions published (attachments of kind artifact). */
    async renderHistory(messages) {
      await loadMarkdown();
      const nodes = [];
      let published = [];          // versions the tool results of a turn made, shown under its next answer
      for (const message of messages || []) {
        if (message.hidden) continue;
        if (message.role === "tool") {
          const text = String(message.content || "");
          if (/^(Updated|Created) the artifact/.test(text)) published.push(publishedVersion(text));
          continue;
        }
        if (message.role !== "user" && message.role !== "assistant") continue;
        if (message.role === "user") {
          published = [];
          if (String(message.content || "").trim()) nodes.push(userBubble(String(message.content), (message.attachments || []).filter((a) => a?.kind !== "artifact")));
          continue;
        }
        const bubble = assistantBubble();
        if (String(message.content || "").trim()) bubble.body.append(markdownNode(String(message.content)));
        const attached = (message.attachments || []).filter((a) => a?.kind === "artifact").map((a) => Number(a.version));
        const versions = [...new Set([...published, ...attached])].filter((v) => v > 0);
        if (!bubble.body.children.length && !versions.length) continue;   // a turn's tool step: its versions wait
        published = [];
        bubble.extra.append(...versions.map(versionLine));
        nodes.push(bubble.node);
      }
      container.replaceChildren(...nodes);
      scroll();
    },

    addUser(text, files = []) {
      container.append(userBubble(text, files));
      scroll();
    },

    /** The answer of a turn being streamed. */
    startAnswer() {
      const ready = loadMarkdown();
      const bubble = assistantBubble();
      bubble.activity.hidden = false;
      bubble.activity.replaceChildren(el("span.artifact-chat-dots", { "aria-hidden": "true" }, [el("i"), el("i"), el("i")]),
        el("span", { text: t("Thinking…") }));
      container.append(bubble.node);
      scroll();
      let done = "";            // the text of the finished segments of this turn
      let live = "";            // the segment being written
      let frame = 0;
      const names = new Map();  // call_id -> tool name
      const versions = new Set();
      const draw = () => {
        frame = 0;
        const text = `${done}${live}`;
        bubble.body.replaceChildren(...(text.trim() ? [markdownNode(text)] : []));
        scroll();
      };
      const soon = () => { if (!frame) frame = (typeof requestAnimationFrame === "function" ? requestAnimationFrame : setTimeout)(draw); };
      const setActivity = (text) => {
        bubble.activity.hidden = !text;
        bubble.activity.replaceChildren(...(text ? [el("span.artifact-chat-dots", { "aria-hidden": "true" }, [el("i"), el("i"), el("i")]),
          el("span", { text })] : []));
      };
      const publishedOnce = (version) => {
        if (!version || versions.has(version)) return null;
        versions.add(version);
        bubble.extra.append(versionLine(version));
        return { published: version };
      };
      return {
        handle(event) {
          switch (event?.type) {
            case "message_start": if (live.trim()) { done += `${live}\n\n`; live = ""; } return null;
            case "token": setActivity(""); live += event.text || ""; soon(); return null;
            case "message_withdrawn": live = ""; soon(); return null;
            case "message_end": if (live.trim()) { done += `${live}\n\n`; live = ""; } soon(); return null;
            case "tool_call":
              names.set(event.call_id, event.name);
              setActivity(TOOL_LABELS[event.name] ? t(TOOL_LABELS[event.name]) : t("Tool: {name}", { name: event.name }));
              return null;
            case "tool_result": {
              setActivity("");
              const name = names.get(event.call_id) || event.name;
              return name === "artifact_publish" && event.ok ? publishedOnce(publishedVersion(event.output)) : null;
            }
            case "attachment":
              return event.file?.kind === "artifact" ? publishedOnce(Number(event.file.version) || null) : null;
            case "status": setActivity(tEngine(event.text, event.key, event.params)); return null;
            case "error": thread.error(bubble, tEngine(event.text, event.key, event.params)); return null;
            default: return null;
          }
        },
        async finish() {
          if (frame && typeof cancelAnimationFrame === "function") cancelAnimationFrame(frame);
          await ready;
          draw();
          setActivity("");
          if (!bubble.body.children.length && !versions.size && !bubble.node.querySelector(".error-box")) {
            bubble.body.append(el("p.muted", { text: t("No answer.") }));
          }
        },
        showError(text) { thread.error(bubble, text); },
      };
    },

    error(bubble, text) {
      bubble.extra.append(el("p.error-box", { text }));
      scroll();
    },
  };
  return thread;
}
