/**
 * Small, safe Markdown renderer shared by the clients that draw an answer as an HTML string: the VS Code chat
 * (lib/render.js markdownLite) and the panel of the browser extension (markdown.js renderMarkdown). The web
 * interface renders with marked + DOMPurify (interface/js/utils/markdown.js: full GFM, formulas, sanitised DOM).
 *
 *   render(text, options)  the HTML of the Markdown text
 *   escapeHtml(value)      & < > " ' escaped
 *
 * Security: the text is escaped FIRST, so an answer can never inject HTML or scripts; links are made only for
 * http(s) addresses; code spans and link tags are set aside before the bold / italic markers are applied (a link
 * address with ** or __ is never cut by a tag, `__init__.py` stays literal) and a NUL in the answer cannot forge a
 * placeholder.
 *
 * Supported: code blocks, inline code, headings (two levels smaller: small panels), bold, italic, lists (a loose list
 * stays one list, an ordered list keeps its first number), quotes, horizontal rules, links, tables. The options
 * (defaults: the VS Code chat) let each client keep its own look:
 *   link(url)                  the opening <a ...> tag of a link (url already escaped)
 *   codeSpan(content)          the HTML of an inline code span (content already escaped)
 *   codeBlock(code, language)  the HTML of a fenced block (code NOT escaped)
 *   separator                  joins the block elements ("" or "\n")
 *   underscore                 __bold__ and _italic_ too (default false: only ** and *)
 *   italic                     "spaced": *x* needs a space or punctuation around it; "word": not inside a word
 *   tables                     | a | b | rows with a |---| separator become a table (false: kept as text)
 *   fences                     "extended": ``` or ~~~ of any length, language with # and .; "backticks": ``` only
 *   quoteGroups                consecutive > lines are one quote (false: one quote per line)
 *   underscoreRule             ___ is a horizontal rule too
 *   crLineEnds                 a lone \r ends a line too (false: only \r\n)
 *
 * The file is a UMD script: a <script> sets globalThis.CarlEgidMarkdown; node's require() returns it. The copies
 * (integrations/vscode-carlegid/lib/markdown_lite.js, the canonical one, and
 * integrations/browser-carlegid/markdown_lite.js) must stay byte-identical: a test checks it.
 */

(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidMarkdown = api;
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DEFAULTS = {
    link: (url) => `<a href="${url}" target="_blank" rel="noopener noreferrer">`,
    codeSpan: (content) => `<code>${content}</code>`,
    codeBlock: (code) => `<pre><code>${escapeHtml(code)}</code></pre>`,
    separator: "",
    underscore: false,
    italic: "spaced",
    tables: true,
    fences: "extended",
    quoteGroups: true,
    underscoreRule: true,
    crLineEnds: true,
  };

  const ITALIC = {
    spaced: /(^|[\s(])\*([^*\n]+)\*(?=[\s).,;:!?]|$)/g,
    word: /(^|[^*\w])\*([^*\n]+)\*(?!\w)/g,
  };
  const BULLET = /^\s*[-*+]\s+(.*)$/;
  const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
  const BULLET_START = /^\s*[-*+]\s+/;
  const NUMBERED_START = /^\s*\d+[.)]\s+/;
  const TABLE_ROW = /^\s*\|.*\|\s*$/;
  const TABLE_SEPARATOR = /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/;

  function escapeHtml(value) {
    return String(value === null || value === undefined ? "" : value)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function inline(text, o) {
    // Code spans and link tags are set aside first: `**` / `*` inside them are text, never formatting
    const kept = [];
    const keep = (html) => {
      kept.push(html);
      return `\u0000${kept.length - 1}\u0000`;
    };
    let html = escapeHtml(String(text).replace(/\u0000/g, ""))
      .replace(/`([^`\n]+)`/g, (_, code) => keep(o.codeSpan(code)))
      .replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, label, url) => `${keep(o.link(url))}${label}${keep("</a>")}`)
      .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    if (o.underscore) html = html.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
    html = html.replace(ITALIC[o.italic] || ITALIC.spaced, "$1<em>$2</em>");
    if (o.underscore) html = html.replace(/(^|[^_\w])_([^_\n]+)_(?!\w)/g, "$1<em>$2</em>");
    return html.replace(/\u0000(\d+)\u0000/g, (_, index) => kept[Number(index)]);
  }

  function tableCells(line) {
    return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
  }

  /** {language} of a fence opening line, or null; closes(line) tells the closing line of that fence. */
  function openFence(line, o) {
    if (o.fences === "backticks") {
      const match = line.match(/^\s*```\s*([\w+-]*)\s*$/);
      return match && { language: match[1], closes: (next) => /^\s*```\s*$/.test(next) };
    }
    const match = line.match(/^\s*(```+|~~~+)\s*([\w+#.-]*)\s*$/);
    return match && { language: match[2], closes: (next) => next.trim().startsWith(match[1]) };
  }

  function render(text, options) {
    const o = { ...DEFAULTS, ...(options || {}) };
    const rule = o.underscoreRule ? /^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/ : /^\s*(?:-{3,}|\*{3,})\s*$/;
    const lines = String(text || "").replace(o.crLineEnds ? /\r\n?/g : /\r\n/g, "\n").split("\n");
    const html = [];
    const span = (value) => inline(value, o);
    let paragraph = [];
    let list = null;                 // "ul" | "ol"
    let quote = [];
    const closeParagraph = () => {
      if (paragraph.length) html.push(`<p>${paragraph.map(span).join("<br>")}</p>`);
      paragraph = [];
    };
    const closeList = () => {
      if (list) html.push(`</${list}>`);
      list = null;
    };
    const closeQuote = () => {
      if (quote.length) html.push(`<blockquote>${quote.map(span).join("<br>")}</blockquote>`);
      quote = [];
    };
    const closeAll = () => { closeParagraph(); closeList(); closeQuote(); };
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index];
      const fence = openFence(line, o);
      if (fence) {
        closeAll();
        const code = [];
        index += 1;
        while (index < lines.length && !fence.closes(lines[index])) { code.push(lines[index]); index += 1; }
        html.push(o.codeBlock(code.join("\n"), fence.language));
        continue;
      }
      // Table: a row of cells followed by the |---|---| separator
      if (o.tables && TABLE_ROW.test(line) && index + 1 < lines.length && TABLE_SEPARATOR.test(lines[index + 1])) {
        closeAll();
        const head = tableCells(line);
        const rows = [];
        index += 2;
        while (index < lines.length && TABLE_ROW.test(lines[index])) { rows.push(tableCells(lines[index])); index += 1; }
        index -= 1;
        html.push(`<table><thead><tr>${head.map((cell) => `<th>${span(cell)}</th>`).join("")}</tr></thead><tbody>`
          + rows.map((row) => `<tr>${head.map((_, i) => `<td>${span(row[i] || "")}</td>`).join("")}</tr>`).join("")
          + "</tbody></table>");
        continue;
      }
      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      const bullet = line.match(BULLET);
      const numbered = line.match(NUMBERED);
      const quoted = line.match(/^\s*>\s?(.*)$/);
      if (rule.test(line)) {
        closeAll();
        html.push("<hr>");
      } else if (heading) {
        closeAll();
        const level = Math.min(6, heading[1].length + 2);          // small headings in a small panel
        html.push(`<h${level}>${span(heading[2])}</h${level}>`);
      } else if (quoted) {
        closeParagraph();
        closeList();
        if (o.quoteGroups) quote.push(quoted[1]);
        else html.push(`<blockquote>${span(quoted[1])}</blockquote>`);
      } else if (bullet || numbered) {
        closeParagraph();
        closeQuote();
        const kind = bullet ? "ul" : "ol";
        if (list !== kind) {
          closeList();
          // an ordered list keeps its first number ("3." after a code block does not restart at 1)
          const start = numbered ? parseInt(line.trim(), 10) : 1;
          html.push(`<${kind}${start !== 1 ? ` start="${start}"` : ""}>`);
          list = kind;
        }
        html.push(`<li>${span((bullet || numbered)[1])}</li>`);
      } else if (!line.trim()) {
        // a loose list (blank lines between items) stays one list: close it only if the next text is not an item
        let next = index + 1;
        while (next < lines.length && !lines[next].trim()) next += 1;
        const nextKind = next < lines.length && (BULLET_START.test(lines[next]) ? "ul" : NUMBERED_START.test(lines[next]) ? "ol" : "");
        if (list && nextKind === list && !rule.test(lines[next])) { closeParagraph(); closeQuote(); } else closeAll();
      } else {
        closeList();
        closeQuote();
        paragraph.push(line);
      }
    }
    closeAll();
    return html.join(o.separator);
  }

  return { render, escapeHtml, DEFAULTS };
}));
