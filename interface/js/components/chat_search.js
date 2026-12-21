/**
 * Search in the open chat: highlights the occurrences and lets the user jump
 * from one to the other (Enter = next, Shift+Enter = previous, Esc = close).
 */

import { t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { runNow } from "./near_view.js";

const SEARCH_ICON = '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>';

export class ChatSearch {
  constructor(column) {
    this.column = column;
    this.marks = [];
    this.index = -1;
    this.input = el("input", { type: "search", placeholder: t("Search in this chat"), "aria-label": t("Search in this chat") });
    this.counter = el("span.muted");
    this.bar = el("div.chat-search-bar", { hidden: true }, [
      icon(SEARCH_ICON), this.input, this.counter,
      el("button.icon-button", { title: t("Close"), onclick: () => this.close() }, [icon(ICONS.close)]),
    ]);
    document.querySelector(".main").append(this.bar);
    this.button = el("button.icon-button.chat-search-button", {
      title: t("Search in the chat (Ctrl+F)"), "aria-label": t("Search in the chat"), onclick: () => this.open(),
    }, [icon(SEARCH_ICON)]);
    document.getElementById("toolbar").before(this.button);
    this.input.addEventListener("input", () => this.search(this.input.value));
    this.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); this.move(event.shiftKey ? -1 : 1); }
      if (event.key === "Escape") this.close();
    });
  }

  open() {
    this.bar.hidden = false;
    this.input.focus();
    this.input.select();
  }

  close() {
    this.clearMarks();
    this.bar.hidden = true;
    this.input.value = "";
  }

  clearMarks() {
    for (const mark of this.marks) {
      if (mark.parentNode) mark.replaceWith(document.createTextNode(mark.textContent));
    }
    this.column.normalize();
    this.marks = [];
    this.index = -1;
    this.counter.textContent = "";
  }

  search(query) {
    this.clearMarks();
    const needle = query.trim().toLowerCase();
    if (needle.length < 2) return;
    // The code of an older turn not coloured yet: coloured first, or its colours would later replace the marks
    this.column.querySelectorAll("code[data-hl-later]").forEach((code) => runNow(code));
    const walker = document.createTreeWalker(this.column, NodeFilter.SHOW_TEXT, {
      acceptNode: (node) => (node.parentElement.closest("button, script, style, .chat-search-bar") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    const nodes = [];
    while (walker.nextNode()) if (walker.currentNode.nodeValue.toLowerCase().includes(needle)) nodes.push(walker.currentNode);
    for (const node of nodes) {
      let text = node.nodeValue;
      const fragment = document.createDocumentFragment();
      let position;
      while ((position = text.toLowerCase().indexOf(needle)) !== -1) {
        fragment.append(text.slice(0, position));
        const mark = el("mark.chat-search-hit", { text: text.slice(position, position + needle.length) });
        this.marks.push(mark);
        fragment.append(mark);
        text = text.slice(position + needle.length);
      }
      fragment.append(text);
      node.replaceWith(fragment);
    }
    this.counter.textContent = this.marks.length ? t("{n} results", { n: this.marks.length }) : t("no results");
    if (this.marks.length) this.move(1);
  }

  /**
   * Chat opened from the archive at a matching passage: the words are highlighted in the whole chat (Enter jumps
   * to the next one) and the first hit inside `target` (the matching message) is the current one. Without a hit
   * in it (match by meaning) the message itself is scrolled to and flashed.
   */
  focusMessage(target, term) {
    if (term && term.trim().length >= 2) {
      this.bar.hidden = false;
      this.input.value = term.trim();
      this.search(this.input.value);
      const inside = target ? this.marks.findIndex((mark) => target.contains(mark)) : -1;
      if (inside >= 0) {
        this.move(inside - this.index);
        return;
      }
      if (this.marks.length && !target) return;
    }
    if (!target) return;
    target.scrollIntoView({ block: "center" });
    target.classList.remove("archive-flash");
    void target.offsetWidth;                        // restart the animation
    target.classList.add("archive-flash");
    setTimeout(() => target.classList.remove("archive-flash"), 2600);
  }

  move(step) {
    if (!this.marks.length) return;
    this.marks[this.index]?.classList.remove("current");
    this.index = (this.index + step + this.marks.length) % this.marks.length;
    const mark = this.marks[this.index];
    mark.classList.add("current");
    mark.scrollIntoView({ block: "center" });
    this.counter.textContent = t("{current} of {total}", { current: this.index + 1, total: this.marks.length });
  }
}
