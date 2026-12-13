/**
 * Right side panel (the window is split: chat on the left, contents on the right).
 * It hosts tabs of two kinds:
 *   - code:    highlighted, editable, can be copied and downloaded (like the canvas of ChatGPT)
 *   - preview: videos, web pages, listings, images, files shown by CarlEgid, a local dev server (local_preview.js)
 *   - terminal: the chat's shared terminal (terminal_panel.js, "/terminal")
 */

import { t } from "../i18n/index.js";
import { clear, copyToClipboard, downloadBlob, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { highlightCode } from "../utils/vendor_loader.js";
import { previewDocument } from "../utils/preview_csp.js";
import { appState } from "../state/app_state.js";
import { codeRefOpener, setCodeRefHandler } from "../utils/code_refs.js";
import { CanvasDocumentView } from "./canvas_document.js";
import { canvasRetired, openRetiredDocument } from "./canvas_retired.js";
import { DIAGRAM_LANGUAGES, DiagramView, renderDiagramText } from "./diagram_view.js";
import { MedImageView } from "./medimage_view.js";
import { Model3DViewer } from "./model3d_viewer.js";
import { previewExternalUrl, renderPreview } from "./preview_renderer.js";
import { LocalPreview, previewRefusal } from "./local_preview.js";
import { TerminalPanel } from "./terminal_panel.js";
import { showToast } from "./toast.js";

const EXTENSIONS = {
  python: "py", py: "py", javascript: "js", js: "js", typescript: "ts", ts: "ts", html: "html", css: "css",
  json: "json", bash: "sh", sh: "sh", shell: "sh", r: "R", matlab: "m", latex: "tex", tex: "tex", sql: "sql",
  java: "java", c: "c", cpp: "cpp", rust: "rs", go: "go", yaml: "yaml", yml: "yml", markdown: "md", md: "md",
  mermaid: "mmd", dot: "dot", graphviz: "dot", plantuml: "puml", puml: "puml",
};
const MIN_WIDTH_PX = 320;
// Languages whose result the canvas can show (like the "artifacts" of Claude)
const RENDERABLE_LANGUAGES = new Set(["html", "svg", "xml"]);

export class CodeCanvas {
  constructor(client, onImageClick) {
    this.client = client;
    this.onImageClick = onImageClick;
    this.root = document.getElementById("canvas");
    this.tabs = [];
    this.activeIndex = -1;
    this.editing = false;
    setCodeRefHandler(codeRefOpener({ client, canvas: this, toast: showToast }));   // `src/app.py:42` in the answers
    document.addEventListener?.("carlegid:open-terminal", () => this.openTerminal());
  }

  /** The chat's shared terminal (one tab per chat; its stream closes with the tab). */
  openTerminal() {
    const conversationId = appState.get("currentConversationId");
    if (!conversationId) return showToast(t("Start a chat first: the terminal belongs to a chat"));
    let index = this.tabs.findIndex((tab) => tab.type === "terminal");
    if (index < 0) {
      const panel = new TerminalPanel({ client: this.client, conversationId, onPreview: (url) => this.openLocalPreview(url) });
      this.tabs.push({ type: "terminal", title: t("Terminal"), panel });
      index = this.tabs.length - 1;
      panel.start();
    }
    this.activeIndex = index;
    this.root.hidden = false;
    this.render();
  }

  /** A local dev server in the preview pane (localhost only, never CarlEgid's own ports). */
  openLocalPreview(url) {
    const own = [location.port, ...[this.client.baseUrl, this.client.directUrl].map((base) => {
      try { return new URL(base, location.href).port; } catch (_) { return ""; }
    })].filter(Boolean);
    const refusal = previewRefusal(url, own);
    if (refusal) return showToast(refusal, { error: true });
    const onAnnotate = (text) => document.dispatchEvent(new CustomEvent("carlegid:append-text", { detail: { text } }));
    this.openPreview({ id: `local:${url}`, preview_kind: "local_web", source_url: url, title: url, onAnnotate });
  }

  /** Whether this tab's HTML preview may use the network: its own switch, else interface.html_preview_network. */
  previewNetwork(tab) {
    if (typeof tab.allowNetwork === "boolean") return tab.allowNetwork;
    return appState.get("config")?.html_preview_network === true;
  }

  /**
   * Opens (or reactivates) a tab with the given code. Options of an excerpt of a project file (utils/code_refs.js):
   * title ("app.py:42"), firstLine (number of its first line), totalLines, focus [first, last] lines to highlight.
   */
  open(code, language = "", { title = "", firstLine = 1, totalLines = 0, focus = null } = {}) {
    let index = this.tabs.findIndex((tab) => tab.type === "code" && tab.code === code && (!title || tab.title === title));
    if (index < 0) {
      this.tabs.push({ type: "code", code, language, title: title || guessTitle(code, language, this.tabs.length + 1),
        firstLine, totalLines, focus });
      index = this.tabs.length - 1;
    }
    this.activeIndex = index;
    this.editing = false;
    this.root.hidden = false;
    this.render();
  }

  /** Opens (or reactivates) a preview tab shown by CarlEgid. */
  openPreview(preview) {
    // Videos, music, podcasts: the media player next to the chat plays them (components/media_player.js)
    if (this.mediaPlayer && this.mediaPlayer.playPreview(preview)) return;
    // The old canvas off: a canvas document opens as the document artifact it was copied into (canvas_retired.js)
    if (canvasRetired(preview)) { openRetiredDocument(this.client, preview, () => this.openPreview({ ...preview, legacy: true })); return; }
    // A canvas document keeps a single tab: when CarlEgid edits it again the open editor is refreshed
    const sameDocument = (tab) => preview.preview_kind === "document" && tab.preview.document_id === preview.document_id;
    let index = this.tabs.findIndex((tab) => tab.type === "preview" && (tab.preview.id === preview.id || sameDocument(tab)));
    if (index < 0) {
      this.tabs.push({ type: "preview", preview, title: preview.title || t("Preview") });
      index = this.tabs.length - 1;
    } else if (this.tabs[index].documentView) {
      this.tabs[index].documentView.refresh();
    }
    this.activeIndex = index;
    this.root.hidden = false;
    this.render();
  }

  /** Shows directly the result of HTML/SVG code ("Preview" button). */
  openHtmlPreview(code, language) {
    this.open(code, language);
    this.active.showResult = true;
    this.render();
  }

  /** Change of chat: the tabs of the previous chat are no longer needed. */
  reset() {
    this.tabs.forEach((tab) => { tab.modelView?.dispose(); tab.panel?.dispose(); });
    this.tabs = [];
    this.activeIndex = -1;
    this.close();
  }

  closeTab(index) {
    this.tabs[index]?.modelView?.dispose();
    this.tabs[index]?.panel?.dispose();
    this.tabs.splice(index, 1);
    if (!this.tabs.length) return this.reset();
    if (index < this.activeIndex) this.activeIndex -= 1;     // a tab on the left went away: the same tab stays on screen
    this.activeIndex = Math.min(this.activeIndex, this.tabs.length - 1);
    this.render();
  }

  close() {
    this.root.hidden = true;
    this.root.querySelectorAll("iframe, video, audio").forEach((media) => media.remove());   // stops the playback
  }

  get active() {
    return this.tabs[this.activeIndex];
  }

  renderTabs() {
    if (this.tabs.length < 2) return null;
    // Two sibling buttons in one pill (a button inside a button is not reachable by keyboard)
    return el("div.canvas-tabs", {}, this.tabs.map((tab, i) => el(`div.canvas-tab${i === this.activeIndex ? ".active" : ""}`, {}, [
      el("button.canvas-tab-select", {
        "aria-pressed": String(i === this.activeIndex),
        onclick: () => { this.activeIndex = i; this.editing = false; this.render(); },
      }, [`${tab.type === "preview" ? "▸ " : tab.type === "terminal" ? "$ " : ""}${tab.title}`]),
      el("button.canvas-tab-close", {
        title: t("Close tab"), "aria-label": t("Close tab"), text: "×",
        onclick: () => this.closeTab(i),
      }),
    ])));
  }

  renderPreviewTab(tab) {
    const external = previewExternalUrl(tab.preview, this.client);
    const header = el("div.canvas-header", {}, [
      el("span.canvas-title", { text: tab.title }),
      external ? el("a.canvas-action", { href: external, target: "_blank", rel: "noopener" }, [icon(ICONS.canvas), t("Open in the browser")]) : null,
      el("button.icon-button", { onclick: () => this.close(), title: t("Close the panel") }, [icon(ICONS.close)]),
    ]);
    let content;
    if (tab.preview.preview_kind === "document") {
      // The editor object lives with the tab: switching tabs must not lose unsaved text
      tab.documentView = tab.documentView || new CanvasDocumentView(tab.preview, this.client);
      content = tab.documentView.root;
    } else if (tab.preview.preview_kind === "model3d") {
      // The 3D viewer lives with the tab too: its WebGL context and camera survive a switch of tab
      tab.modelView = tab.modelView || new Model3DViewer(tab.preview, this.client);
      content = tab.modelView.root;
    } else if (tab.preview.preview_kind === "diagram") {
      // The diagram view keeps its zoom with the tab
      tab.diagramView = tab.diagramView || new DiagramView(tab.preview, this.client);
      content = tab.diagramView.root;
    } else if (tab.preview.preview_kind === "local_web") {
      // The dev server's page and its pins live with the tab
      tab.localView = tab.localView || new LocalPreview(tab.preview.source_url, { onAnnotate: tab.preview.onAnnotate });
      content = tab.localView.attach();
    } else if (tab.preview.preview_kind === "medimage") {
      // The slice viewer keeps its plane, slice and window with the tab
      tab.medimageView = tab.medimageView || new MedImageView(tab.preview, this.client);
      content = tab.medimageView.root;
    } else {
      content = renderPreview(tab.preview, this.client, this.onImageClick);
    }
    const body = el("div.canvas-preview", {}, [content]);
    return [header, this.renderTabs(), body];
  }

  render() {
    const tab = this.active;
    if (!tab) return this.close();
    clear(this.root);
    const resizer = el("div.canvas-resizer");
    this.enableResize(resizer);
    if (tab.type === "preview") {
      this.root.append(resizer, ...this.renderPreviewTab(tab).filter(Boolean));
      return;
    }
    if (tab.type === "terminal") {
      const header = el("div.canvas-header", {}, [el("span.canvas-title", { text: tab.title }),
        el("button.icon-button", { onclick: () => this.close(), title: t("Close the panel") }, [icon(ICONS.close)])]);
      this.root.append(...[resizer, header, this.renderTabs(), tab.panel.root].filter(Boolean));
      return;
    }

    const copyButton = el("button.canvas-action", { title: t("Copy all the code") }, [icon(ICONS.copy), t("Copy")]);
    copyButton.addEventListener("click", async () => {
      await copyToClipboard(this.currentCode());
      showToast(t("Code copied to the clipboard"));
    });
    const header = el("div.canvas-header", {}, [
      el("span.canvas-title", { text: tab.title }),
      el("span.canvas-language", { text: tab.language || t("text") }),
      isRenderable(tab.language)
        ? el("button.canvas-action", {
          onclick: () => { tab.showResult = !tab.showResult; this.editing = false; this.render(); }, title: t("Switch between code and result"),
        }, [icon(tab.showResult ? ICONS.edit : ICONS.play), tab.showResult ? t("Code") : t("Preview")])
        : null,
      isRenderable(tab.language) && tab.showResult && !this.editing && !DIAGRAM_LANGUAGES[(tab.language || "").toLowerCase()]
        ? el("button.canvas-action", {
          onclick: () => { tab.allowNetwork = !this.previewNetwork(tab); this.render(); },
          "aria-pressed": String(this.previewNetwork(tab)),
          title: this.previewNetwork(tab)
            ? t("The preview may load and send data on the network: click to block it")
            : t("The preview has no network access: click to allow it (scripts, fonts and images from the web)"),
        }, [this.previewNetwork(tab) ? t("Network on") : t("Network off")])
        : null,
      el("button.canvas-action", { onclick: () => this.toggleEdit(), title: t("Edit the code") },
        [icon(ICONS.edit), this.editing ? t("Done") : t("Edit")]),
      el("button.canvas-action", { onclick: () => this.download(), title: t("Download as a file") }, [icon(ICONS.download)]),
      copyButton,
      el("button.icon-button", { onclick: () => this.close(), title: t("Close the canvas") }, [icon(ICONS.close)]),
    ]);

    const tabs = this.renderTabs();

    const editor = el("div.canvas-editor");
    if (tab.showResult && !this.editing && DIAGRAM_LANGUAGES[(tab.language || "").toLowerCase()]) {
      // Mermaid / Graphviz / PlantUML block: drawn by the engine (CarlEgid's layout), shown as a sanitised SVG
      editor.append(renderDiagramText(this.client, tab.code, tab.language));
    } else if (tab.showResult && !this.editing) {
      // Sandbox without allow-same-origin: the code runs in an isolated origin, without access to the app or the engine;
      // without the network too unless allowed (interface.html_preview_network, or this preview's switch)
      editor.append(el("iframe.canvas-result", {
        sandbox: "allow-scripts allow-forms allow-modals", srcdoc: previewDocument(tab.code, this.previewNetwork(tab)), title: t("Preview"),
      }));
    } else if (this.editing) {
      this.textarea = el("textarea", { value: tab.code, spellcheck: false });
      this.textarea.addEventListener("input", () => { tab.code = this.textarea.value; this.updateFooter(); });
      this.textarea.addEventListener("keydown", (event) => {
        if (event.key === "Tab") {
          event.preventDefault();
          this.textarea.setRangeText("    ", this.textarea.selectionStart, this.textarea.selectionEnd, "end");
          tab.code = this.textarea.value;
        }
      });
      editor.append(this.textarea);
    } else {
      const code = el("code");
      code.textContent = tab.code;
      highlightCode(code, tab.language);       // now, or when highlight.js has been loaded
      editor.append(el("pre", {}, [focusMark(tab), code]));
    }
    this.footer = el("div.canvas-footer");
    this.root.append(...[resizer, header, tabs, editor, this.footer].filter(Boolean));
    this.updateFooter();
    if (this.editing) this.textarea.focus();
    else editor.querySelector(".canvas-line-mark")?.scrollIntoView?.({ block: "center" });
  }

  currentCode() {
    return this.active && this.active.type === "code" ? this.active.code : "";
  }

  updateFooter() {
    const code = this.currentCode();
    const tab = this.active;
    const lines = code.split("\n").length - (code.endsWith("\n") ? 1 : 0);
    this.footer.replaceChildren(
      tab?.totalLines
        ? el("span", { text: t("Lines {start}-{end} of {total}", { start: tab.firstLine, end: tab.firstLine + lines - 1, total: tab.totalLines }) })
        : el("span", { text: t("{n} lines", { n: code.split("\n").length }) }),
      el("span", { text: t("{n} characters", { n: code.length }) }),
    );
  }

  toggleEdit() {
    this.editing = !this.editing;
    this.render();
  }

  download() {
    const tab = this.active;
    const extension = EXTENSIONS[(tab.language || "").toLowerCase()] || "txt";
    downloadBlob(new Blob([tab.code], { type: "text/plain;charset=utf-8" }), `${tab.title.replace(/[^\w.-]+/g, "_")}.${extension}`);
  }

  enableResize(handle) {
    handle.addEventListener("mousedown", (event) => {
      event.preventDefault();
      // The iframes would capture the mouse and the drag would stay stuck
      const frames = [...document.querySelectorAll("iframe")];
      frames.forEach((frame) => { frame.style.pointerEvents = "none"; });
      const onMove = (moveEvent) => {
        const width = Math.max(MIN_WIDTH_PX, window.innerWidth - moveEvent.clientX);
        this.root.style.width = `${Math.min(width, window.innerWidth * 0.8)}px`;
      };
      const onUp = () => {
        frames.forEach((frame) => { frame.style.pointerEvents = ""; });
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
      };
      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    });
  }
}

/** A code block whose result the canvas can show: HTML / SVG / XML, or a diagram syntax. */
function isRenderable(language) {
  const name = (language || "").toLowerCase();
  return RENDERABLE_LANGUAGES.has(name) || Boolean(DIAGRAM_LANGUAGES[name]);
}

/** The band behind the referenced lines of a project excerpt (null for other code). */
function focusMark(tab) {
  if (!tab.focus) return null;
  const [first, last] = tab.focus;
  const mark = el("div.canvas-line-mark", { "aria-hidden": "true" });
  mark.style.setProperty("--mark-from", String(Math.max(first - tab.firstLine, 0)));
  mark.style.setProperty("--mark-count", String(Math.max(last - first + 1, 1)));
  return mark;
}

/** Title of the tab: name of a function/class or of a file mentioned in the code, otherwise a generic one. */
function guessTitle(code, language, ordinal) {
  const match = code.match(/(?:def|class|function)\s+([A-Za-z_]\w*)/) || code.match(/#\s*([\w-]+\.\w+)/);
  return match ? match[1] : `${language || t("code")} ${ordinal}`;
}
