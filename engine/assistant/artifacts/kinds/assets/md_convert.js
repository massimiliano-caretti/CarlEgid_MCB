// The document kind, HTML back to Markdown (the editor's Save): CarlEgidMarkdown.fromNode(element) -> text in the
// Markdown the document kind renders (markdown.py): headings, paragraphs, hard breaks, **bold**, *italic*,
// ++underline++, ~~strike~~, ==mark==, `code`, links, images, math (its data-tex), lists (nested, numbered, tasks),
// quotes, fenced code, pipe tables with alignment, rules, footnotes ([^1] and "[^1]: note" lines), the table of
// contents ([TOC]), page breaks (\pagebreak) and a highlight's background colour (==mark==). With doc_markup.js loaded
// first (the document kind) also text and highlight colours (<span style="color: #..">, a colour read from the style
// or a <font color>, the Highlight button's own #fde68a staying ==mark==) and a paragraph's or heading's alignment
// (consecutive blocks aligned alike in one <div align="center"> ... </div>), in doc_markup's canonical form only; a
// typed "<span", "<div" or "<p" is escaped. Works on any DOM-like tree (nodeType, nodeName,
// childNodes, getAttribute, textContent), so it runs in a page and in node's tests alike. Unknown elements give
// their content; scripts, styles and buttons give nothing. Characters are escaped only where the renderer would read
// them as Markdown: a footnote mark [^1] or raw HTML (<details>) stays as written, image and link titles are kept, a
// list or code block Chrome nests inside a paragraph is read as the block it is, and the editor's caret helpers
// (zero-width spaces) never reach the file.
(function (root) {
  "use strict";
  var BLOCKS = { P: 1, DIV: 1, H1: 1, H2: 1, H3: 1, H4: 1, H5: 1, H6: 1, UL: 1, OL: 1, LI: 1, BLOCKQUOTE: 1, PRE: 1,
                 TABLE: 1, HR: 1, SECTION: 1, ARTICLE: 1, MAIN: 1, HEADER: 1, FOOTER: 1, FIGURE: 1, ASIDE: 1, NAV: 1 };
  var SKIP = { SCRIPT: 1, STYLE: 1, BUTTON: 1, TEMPLATE: 1, SELECT: 1, TEXTAREA: 1, NOSCRIPT: 1 };
  var MARKS = { STRONG: "**", B: "**", EM: "*", I: "*", DEL: "~~", S: "~~", STRIKE: "~~", INS: "++", U: "++", MARK: "==" };
  var MARK_FILL = "#fde68a";           // the Highlight button's colour while editing (doc_insert.js): saved as ==mark==
  var ALIGNED = /^\u0002(center|right|justify)\u0002/;
  function markup() { return root.CarlEgidDocMarkup || null; }

  function name(node) { return String(node.nodeName || "").toUpperCase(); }
  function attr(node, key) { return node.getAttribute ? node.getAttribute(key) || "" : ""; }
  function has(node, key) {
    if (node.hasAttribute) return node.hasAttribute(key);
    var value = node.getAttribute ? node.getAttribute(key) : null;
    return value !== null && value !== undefined;
  }
  function kids(node) { return Array.prototype.slice.call(node.childNodes || []); }
  function isBlock(node) {
    if (node.nodeType !== 1) return false;
    var tag = name(node);
    if (tag === "MATH") return attr(node, "display") === "block";
    if (/\bmath-block\b/.test(attr(node, "class"))) return true;
    return !!BLOCKS[tag];
  }
  var CARET = /[\u200b\ufeff]/g;
  // "[" and "<" only where a link, an image or an autolink would start; "](" is broken by escaping its "("
  function escapeText(text) {
    return text.replace(/([\\`*_$|])/g, "\\$1").replace(/\]\(/g, "]\\(").replace(/<(?=(?:https?:\/\/|mailto:))/gi, "\\<")
      .replace(/<(?=\/?(?:span|div|p)(?![\w-]))/gi, "\\<")
      .replace(/(~~|==|\+\+)/g, function (m) { return "\\" + m.charAt(0) + m.charAt(1); });
  }
  // a line the renderer would read as a heading, a list item, a quote, a rule, a fence or display math
  function escapeStart(line) {
    if (/^\s*([-*_])(?:\s*\1){2,}\s*$/.test(line) || /^\s*(```|~~~|\$\$)/.test(line)) return line.replace(/^(\s*)/, "$1\\");
    return line.replace(/^(\s*)(#{1,6}|[>+*-]|\d+[.)])(?=\s|$)/, function (all, space, mark) {
      return space + (/\d/.test(mark) ? mark.slice(0, -1) + "\\" + mark.slice(-1) : "\\" + mark);      // 1\. not \1.
    });
  }
  function title(node) {
    var text = attr(node, "title").replace(/"/g, "'");
    return text ? ' "' + text + '"' : "";
  }
  function address(href) { return href.replace(/[()\s]/g, function (c) { return encodeURIComponent(c); }); }

  // ----- inline ------------------------------------------------------------------------------------------------
  function inline(node) {
    var out = "";
    kids(node).forEach(function (child) { out += inlineNode(child); });
    return out;
  }
  function wrap(text, mark) {
    var match = /^(\s*)([\s\S]*?)(\s*)$/.exec(text);
    return match[2] ? match[1] + mark + match[2] + mark + match[3] : text;
  }
  function inlineNode(node) {
    if (node.nodeType === 3) return escapeText(String(node.nodeValue || node.textContent || "").replace(CARET, "").replace(/[\s\u00a0]+/g, " "));
    if (node.nodeType !== 1) return "";
    var tag = name(node);
    if (SKIP[tag]) return "";
    if (tag === "BR") return "\\\n";
    if (tag === "INPUT") return "";
    if (attr(node, "data-tex")) {
      var tex = attr(node, "data-tex");
      return isBlock(node) ? "\n$$\n" + tex + "\n$$\n" : "$" + tex + "$";
    }
    if (tag === "CODE") {
      var code = String(node.textContent || "").replace(CARET, "").replace(/\n/g, " "), ticks = "`";
      while (code.indexOf(ticks) >= 0) ticks += "`";
      return code ? ticks + (code.charAt(0) === "`" ? " " : "") + code + (code.slice(-1) === "`" ? " " : "") + ticks : "";
    }
    if (tag === "SUP" && attr(node, "data-fn")) return "[^" + attr(node, "data-fn") + "]";
    if (tag === "A" && /\bfn-back\b/.test(attr(node, "class"))) return "";
    if (tag === "A") {
      var label = inline(node).trim(), href = attr(node, "href");
      if (!href) return label;
      return "[" + (label || href) + "](" + address(href) + title(node) + ")";
    }
    if (tag === "IMG") {
      var src = attr(node, "src");
      if (root.CarlEgidAssets) src = root.CarlEgidAssets.stored(src);      // never the key the page opens it with
      return src ? "![" + attr(node, "alt").replace(/[[\]]/g, "") + "](" + address(src) + title(node) + ")" : "";
    }
    var mark = MARKS[tag], style = attr(node, "style"), M = markup(), colours = "";
    var text = inline(node);
    if (!mark && /font-weight:\s*(bold|[6-9]00)/.test(style)) mark = "**";
    if (!mark && /font-style:\s*italic/.test(style)) mark = "*";
    if (!mark && /text-decoration[^;]*line-through/.test(style)) mark = "~~";
    if (!mark && /text-decoration[^;]*underline/.test(style)) mark = "++";
    if (M) {
      var font = tag === "FONT" && M.color(attr(node, "color")), fill = M.style(style).match(/background-color: (#[0-9a-f]{6})/);
      if (fill && fill[1] === MARK_FILL) { if (!mark) mark = "=="; style = style.replace(/background-color\s*:[^;]*/gi, ""); }
      colours = M.style((font ? "color: " + font + ";" : "") + style);
    } else if (!mark && /background(-color)?:\s*(?!transparent|initial|inherit|none|rgba\(0, 0, 0, 0\))[#\w]/.test(style)) mark = "==";
    text = mark ? wrap(text, mark) : text;
    return colours ? spanned(text, colours) : text;
  }
  function spanned(text, colours) {
    var match = /^(\s*)([\s\S]*?)(\s*)$/.exec(text);
    return match[2] ? match[1] + '<span style="' + colours + '">' + match[2] + "</span>" + match[3] : text;
  }

  // ----- blocks ------------------------------------------------------------------------------------------------
  // the children of a container as Markdown blocks; inline runs between blocks become paragraphs
  function blocks(node, out) {
    var run = [];
    function flush() {
      if (!run.length) return;
      var text = run.map(inlineNode).join("");
      paragraph(text, out);
      run = [];
    }
    kids(node).forEach(function (child) {
      if (child.nodeType === 1 && SKIP[name(child)]) return;
      if (isBlock(child)) { flush(); block(child, out); } else run.push(child);
    });
    flush();
    return out;
  }
  function paragraph(text, out) {
    var lines = text.replace(/[ \t]+\n/g, "\n").split("\n").map(function (line) { return escapeStart(line.trim()); });
    var body = lines.join("\n").replace(/^(\\\n)+|(\\\n?)+$/g, "").trim();
    if (body === "[TOC]" || /^\[\^[^\]\s]+\]:/.test(body)) body = "\\" + body;      // typed, not the contents / a note
    if (body) out.push(body);
  }
  // the footnotes' own lines, "[^id]: text", in the order the section lists them
  function notes(node) {
    var lines = [];
    (function walk(n) {
      kids(n).forEach(function (c) {
        if (c.nodeType !== 1) return;
        if (name(c) === "LI" && attr(c, "data-fn")) lines.push("[^" + attr(c, "data-fn") + "]: " + inline(c).replace(/\\\n|\n/g, " ").trim());
        else walk(c);
      });
    })(node);
    return lines.join("\n");
  }
  // the blocks as Markdown, a run of blocks aligned alike inside one <div align> (keep false: lists drop it)
  function joinBlocks(list, keep) {
    var lines = [], run = null;
    function close() { if (run) { lines.push('<div align="' + run.align + '">\n\n' + run.items.join("\n\n") + "\n\n</div>"); run = null; } }
    list.forEach(function (item) {
      var found = ALIGNED.exec(item), text = found ? item.slice(found[0].length) : item;
      if (!found || !keep) { close(); lines.push(text); return; }
      if (run && run.align !== found[1]) close();
      if (!run) run = { align: found[1], items: [] };
      run.items.push(text);
    });
    close();
    return lines;
  }
  function aligned(node, out, from) {
    var M = markup(), how = M ? M.alignOf(attr(node, "style"), attr(node, "align")) : "";
    if (!how) return;
    for (var i = from; i < out.length; i++) if (!ALIGNED.test(out[i])) out[i] = "\u0002" + how + "\u0002" + out[i];
  }
  function block(node, out) {
    var tag = name(node), from = out.length;
    if (/^H[1-6]$/.test(tag)) {
      var text = inline(node).replace(/\\\n/g, " ").replace(/\s+/g, " ").trim();
      if (text) out.push(new Array(+tag.charAt(1) + 1).join("#") + " " + text);
      aligned(node, out, from);
      return;
    }
    if (tag === "HR") { out.push("---"); return; }
    if (has(node, "data-toc")) { out.push("[TOC]"); return; }
    if (has(node, "data-pagebreak")) { out.push("\\pagebreak"); return; }
    if (has(node, "data-footnotes")) { out.push(notes(node)); return; }
    if (tag === "PRE") {
      var codeNode = kids(node).filter(function (c) { return name(c) === "CODE"; })[0], cls = codeNode ? attr(codeNode, "class") : "";
      var lang = (/language-([\w+#.-]+)/.exec(cls) || [])[1] || "", body = preText(node).replace(CARET, "").replace(/\n$/, "");
      var fence = "```";
      while (body.indexOf(fence) >= 0) fence += "`";
      out.push(fence + lang + "\n" + body + "\n" + fence);
      return;
    }
    if (tag === "BLOCKQUOTE") {
      var inner = joinBlocks(blocks(node, []), true).join("\n\n");
      if (inner) out.push(inner.split("\n").map(function (line) { return line ? "> " + line : ">"; }).join("\n"));
      return;
    }
    if (tag === "UL" || tag === "OL") { out.push(list(node, 0)); return; }
    if (tag === "TABLE") { var made = table(node); if (made) out.push(made); return; }
    if (tag === "MATH" || attr(node, "data-tex")) { out.push("$$\n" + attr(node, "data-tex") + "\n$$"); return; }
    if (tag === "P") { if (kids(node).some(isBlock)) blocks(node, out); else paragraph(inline(node), out); aligned(node, out, from); return; }
    if (tag === "LI") { out.push(list({ childNodes: [node], nodeName: "UL", nodeType: 1, getAttribute: function () { return ""; } }, 0)); return; }
    blocks(node, out);
    if (tag === "DIV") aligned(node, out, from);        // the browser's <div style="text-align: center"> around lines
  }
  // the text of a code block as typed: a <br> (Enter in the editor) or a nested line block is a new line
  function preText(node) {
    var text = "", all = kids(node).filter(function (c) { return !(c.nodeType === 3 && !c.nodeValue); });
    if (all.length && name(all[all.length - 1]) === "BR") all.pop();     // the editor's placeholder after the last line
    all.forEach(function (c) {
      if (c.nodeType === 3) text += String(c.nodeValue || c.textContent || "");
      else if (c.nodeType !== 1) return;
      else if (name(c) === "BR") text += "\n";
      else if (isBlock(c)) text += (text && text.slice(-1) !== "\n" ? "\n" : "") + preText(c) + "\n";
      else text += preText(c);
    });
    return text;
  }
  function checkbox(li) {
    var found = null;
    (function walk(node) {
      kids(node).some(function (c) {
        if (found !== null || (c.nodeType === 1 && (name(c) === "UL" || name(c) === "OL"))) return found !== null;
        if (c.nodeType === 1 && name(c) === "INPUT" && attr(c, "type") === "checkbox") {
          found = c.checked !== undefined ? !!c.checked : c.getAttribute("checked") !== null && c.getAttribute("checked") !== undefined && attr(c, "checked") !== "false";
          return true;
        }
        if (c.nodeType === 1) walk(c);
        return found !== null;
      });
    })(li);
    if (found === null && /\bchecklist\b/.test(attr(li.parentNode || {}, "class") || "")) found = attr(li, "data-checked") === "true";
    return found;
  }
  function list(node, depth) {
    var ordered = name(node) === "OL", start = parseInt(attr(node, "start"), 10) || 1, lines = [], number = start;
    kids(node).forEach(function (li) {
      if (li.nodeType !== 1 || name(li) !== "LI") return;
      var marker = ordered ? number++ + ". " : "- ", task = checkbox(li), pad = new Array(depth + 1).join(ordered ? "   " : "  ");
      if (task !== null) marker += task ? "[x] " : "[ ] ";
      var own = [], nested = [];
      kids(li).forEach(function (c) { if (c.nodeType === 1 && (name(c) === "UL" || name(c) === "OL")) nested.push(c); else own.push(c); });
      var holder = { childNodes: own, nodeType: 1, nodeName: "DIV", getAttribute: function () { return ""; } };
      var text = joinBlocks(blocks(holder, []), false).join("\n").split("\n").map(function (line, i) { return i ? pad + "  " + line : line; }).join("\n");
      lines.push(pad + marker + text);
      nested.forEach(function (sub) { lines.push(list(sub, depth + 1)); });
    });
    return lines.join("\n");
  }
  function cell(node) { return inline(node).replace(/\\\n|\n/g, " ").replace(/\s+/g, " ").trim() || " "; }
  function table(node) {
    var rows = [];
    (function walk(n) {
      kids(n).forEach(function (c) {
        if (c.nodeType !== 1) return;
        if (name(c) === "TR") rows.push(c); else if (name(c) !== "TABLE") walk(c);
      });
    })(node);
    if (!rows.length) return "";
    var cells = rows.map(function (r) { return kids(r).filter(function (c) { return name(c) === "TD" || name(c) === "TH"; }); });
    var width = Math.max.apply(null, cells.map(function (r) { return r.length; }));
    if (!width) return "";
    var head = cells[0], aligns = [];
    for (var i = 0; i < width; i++) {
      var style = head[i] ? attr(head[i], "style") + ";" + attr(head[i], "align") : "", a = (/text-align:\s*(\w+)|^;(\w+)/.exec(style) || []);
      var al = a[1] || a[2] || "";
      aligns.push(al === "center" ? ":-:" : al === "right" ? "--:" : "---");
    }
    function line(r) {
      var parts = [];
      for (var j = 0; j < width; j++) parts.push(r[j] ? cell(r[j]) : " ");
      return "| " + parts.join(" | ") + " |";
    }
    return [line(head), "| " + aligns.join(" | ") + " |"].concat(cells.slice(1).map(line)).join("\n");
  }

  function fromNode(node) {
    return joinBlocks(blocks(node, []), true).join("\n\n").replace(/\n{3,}/g, "\n\n").trim() + "\n";
  }

  root.CarlEgidMarkdown = { fromNode: fromNode, escapeText: escapeText };
  if (typeof module === "object" && module.exports) module.exports = root.CarlEgidMarkdown;
})(typeof window !== "undefined" ? window : globalThis);
