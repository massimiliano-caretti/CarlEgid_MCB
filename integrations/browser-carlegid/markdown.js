/**
 * Small, safe Markdown renderer for the answers (classic script: globalThis.renderMarkdown).
 * The renderer is markdown_lite.js (globalThis.CarlEgidMarkdown, loaded before this script; the same file as the
 * VS Code chat's lib/markdown_lite.js): the text is escaped first, so the answer can never inject HTML or scripts
 * into the panel; links are kept only for http(s) addresses.
 * The panel's own look: code blocks, inline code, headings, bold and italic (also __ and _), lists, one quote per
 * line, links, tables as text, blocks on their own line.
 */

(function () {
  const PANEL_OPTIONS = {
    separator: "\n",
    underscore: true,
    italic: "word",
    tables: false,
    fences: "backticks",
    quoteGroups: false,
    underscoreRule: false,
    crLineEnds: false,
  };

  function renderMarkdown(source) {
    return globalThis.CarlEgidMarkdown.render(source, PANEL_OPTIONS);
  }

  globalThis.renderMarkdown = renderMarkdown;
})();
