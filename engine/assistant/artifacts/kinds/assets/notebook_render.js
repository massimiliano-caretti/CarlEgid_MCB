// The notebook kind (CodiCEBook), drawing: code highlighted, Markdown with its mathematics, the stored outputs. Every
// text reaches the page as text (textContent) or through DOMPurify; a stored script is never run.
//
//   CodiCEBookRender.code(text, language)      a <code> of highlighted spans (CodiCEBookEditor.highlight when the
//                                              editor's bundle is there, else the small tokenizer below)
//   CodiCEBookRender.markdown(text, cell)      sanitised HTML of a Markdown cell: KaTeX for $..$, $$..$$, \(..\),
//                                              \[..\], the cell's attachments as pictures; a picture from the network
//                                              is not loaded (the page is offline) and its text is shown instead
//   CodiCEBookRender.outputs(cell)             the stored outputs as elements: streams and errors with their ANSI
//                                              colours, long text cut to its head and tail, pictures, HTML tables
//                                              (past MAX_ROWS rows the rest one click away); a part kept as an asset of
//                                              the CodiCEBook (metadata.codicebook.assets: a run's output over the
//                                              threshold) drawn from its address, or said, never left blank; an error
//                                              of a desktop window that cannot open (no display) gets one plain line
//                                              naming ipywidgets and matplotlib (NO_DISPLAY_HINT)
//   CodiCEBookRender.headings(element)         [{level, text, id}] of a rendered Markdown cell (the contents list)
(function (root) {
  "use strict";
  var kit = root.CarlEgidKit;
  var t = kit ? kit.t : function (text) { return text; };
  var MAX_LINES = 60, HEAD = 30, TAIL = 10, MAX_CHARS = 200000, MAX_ROWS = 200;
  var IMAGE = { "image/png": 1, "image/jpeg": 1, "image/gif": 1, "image/webp": 1 };

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  function joined(value) { return Array.isArray(value) ? value.join("") : String(value === undefined || value === null ? "" : value); }

  // ----- the small tokenizer (before the editor's bundle, or without it) ---------------------------------------
  var STRING = "[rRbBuUfF]{0,2}(?:\"\"\"[\\s\\S]*?\"\"\"|'''[\\s\\S]*?'''|\"(?:[^\"\\\\\\n]|\\\\.)*\"|'(?:[^'\\\\\\n]|\\\\.)*')";
  var NUMBER = "\\b(?:0[xob][\\da-fA-F_]+|\\d[\\d_]*(?:\\.\\d*)?(?:[eE][+-]?\\d+)?[jJ]?)\\b";
  var GRAMMARS = {
    python: { classes: ["m", "c", "s", "n", "k", "f", "f"], pattern: new RegExp(
      "(^[ \\t]*(?:%%?[\\w.]+|!|\\?)[^\\n]*|^[^\\n#]*\\?\\??[ \\t]*$)|(#[^\\n]*)|(" + STRING + ")|(" + NUMBER + ")|\\b(False|None|True|and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|match|case)\\b|(@[\\w.]+)|\\b(print|len|range|self|abs|dict|list|set|tuple|str|int|float|bool|open|sum|min|max|zip|enumerate|isinstance|super|sorted|map|filter)\\b", "gm") },
    julia: { classes: ["c", "c", "s", "n", "k", "f"], pattern: new RegExp(
      "(#=[\\s\\S]*?=#)|(#[^\\n]*)|(\"\"\"[\\s\\S]*?\"\"\"|\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)')|(" + NUMBER + ")|\\b(function|end|if|elseif|else|for|while|begin|let|module|using|import|export|return|struct|mutable|abstract|type|macro|quote|do|try|catch|finally|true|false|nothing|in|const|local|global|break|continue)\\b|(@\\w+)", "g") },
    r: { classes: ["c", "s", "n", "k", "f"], pattern: new RegExp(
      "(#[^\\n]*)|(\"(?:[^\"\\\\]|\\\\.)*\"|'(?:[^'\\\\]|\\\\.)*')|(" + NUMBER + "L?)|\\b(function|if|else|for|while|repeat|break|next|return|TRUE|FALSE|NULL|NA|Inf|NaN|in|library|require)\\b|(<<?-|->>?|%[\\w%]*%)", "g") }
  };
  GRAMMARS.ir = GRAMMARS.r;

  function tokens(text, language) {
    var grammar = GRAMMARS[language];
    var out = [], last = 0;
    if (!grammar || text.length > MAX_CHARS) return [["", text]];
    grammar.pattern.lastIndex = 0;
    for (var found = grammar.pattern.exec(text); found; found = grammar.pattern.exec(text)) {
      if (!found[0]) { grammar.pattern.lastIndex += 1; continue; }
      if (found.index > last) out.push(["", text.slice(last, found.index)]);
      var group = 0;
      for (var i = 1; i < found.length; i++) if (found[i] !== undefined) { group = i - 1; break; }
      out.push([grammar.classes[group] || "", found[0]]);
      last = found.index + found[0].length;
    }
    if (last < text.length) out.push(["", text.slice(last)]);
    return out;
  }

  function code(text, language) {
    var editor = root.CodiCEBookEditor;
    if (editor && typeof editor.highlight === "function") {
      var made = editor.highlight(text, language);
      if (made) return made;
    }
    var holder = el("code");
    tokens(String(text), String(language || "").toLowerCase()).forEach(function (token) {
      holder.appendChild(token[0] ? el("span", "tk-" + token[0], token[1]) : document.createTextNode(token[1]));
    });
    return holder;
  }

  // ----- ANSI colours (streams, tracebacks) --------------------------------------------------------------------
  var ANSI = /\x1b\[([\d;]*)m|\x1b\[[\d;?]*[A-Za-z]|\r(?!\n)/g;
  function ansi(text) {
    var holder = document.createDocumentFragment(), state = { fg: "", bg: "", bold: false, style: "" };
    var last = 0, found, source = String(text);
    function flush(part) {
      if (!part) return;
      if (!state.fg && !state.bg && !state.bold && !state.style) { holder.appendChild(document.createTextNode(part)); return; }
      var span = el("span", [state.fg, state.bg, state.bold ? "ansi-bold" : ""].filter(Boolean).join(" "), part);
      if (state.style) span.setAttribute("style", state.style);
      holder.appendChild(span);
    }
    ANSI.lastIndex = 0;
    while ((found = ANSI.exec(source))) {
      flush(source.slice(last, found.index));
      last = found.index + found[0].length;
      if (found[1] === undefined) continue;
      var codes = found[1] ? found[1].split(";").map(Number) : [0];
      for (var i = 0; i < codes.length; i++) {
        var c = codes[i];
        if (c === 0) state = { fg: "", bg: "", bold: false, style: "" };
        else if (c === 1) state.bold = true;
        else if (c === 22) state.bold = false;
        else if ((c >= 30 && c <= 37) || (c >= 90 && c <= 97)) state.fg = "ansi-fg-" + c;
        else if ((c >= 40 && c <= 47) || (c >= 100 && c <= 107)) state.bg = "ansi-bg-" + c;
        else if (c === 39) state.fg = "";
        else if (c === 49) state.bg = "";
        else if ((c === 38 || c === 48) && codes[i + 1] === 2 && i + 4 < codes.length) {
          state.style = (c === 38 ? "color" : "background") + ":rgb(" + codes.slice(i + 2, i + 5).join(",") + ")";
          i += 4;
        } else if ((c === 38 || c === 48) && codes[i + 1] === 5) { state.fg = c === 38 ? "ansi-fg-" + (30 + (codes[i + 2] % 8)) : state.fg; i += 2; }
      }
    }
    flush(source.slice(last));
    return holder;
  }

  // a long text keeps its head and tail; the middle is one click away and the cut is said, never silent
  function textBlock(text, cls) {
    var pre = el("pre", cls);
    var lines = String(text).split("\n");
    if (lines.length <= MAX_LINES) { pre.appendChild(ansi(text)); return pre; }
    pre.appendChild(ansi(lines.slice(0, HEAD).join("\n") + "\n"));
    var more = el("button", "nb-more", t("Show {count} more lines", { count: lines.length - HEAD - TAIL }));
    more.type = "button";
    more.addEventListener("click", function () {
      var middle = ansi(lines.slice(HEAD, lines.length - TAIL).join("\n") + "\n");
      pre.replaceChild(middle, more);
    });
    pre.appendChild(more);
    pre.appendChild(ansi(lines.slice(lines.length - TAIL).join("\n")));
    return pre;
  }

  // ----- sanitising -------------------------------------------------------------------------------------------
  var hooked = false;
  function purify(html) {
    var dom = root.DOMPurify;
    if (!dom) { var box = el("div"); box.textContent = html; return box.innerHTML; }
    if (!hooked) {
      hooked = true;
      dom.addHook("afterSanitizeAttributes", function (node) {
        if (node.tagName === "A" && node.getAttribute("href")) { node.setAttribute("target", "_blank"); node.setAttribute("rel", "noopener noreferrer"); }
        if (node.tagName === "IMG" && !/^(data:image\/|blob:)/i.test(node.getAttribute("src") || "")) {
          node.setAttribute("data-offline", node.getAttribute("src") || "");
          node.removeAttribute("src");
        }
      });
    }
    return dom.sanitize(html, { FORBID_TAGS: ["style", "form", "input", "button", "textarea", "select"], FORBID_ATTR: ["style"] });
  }
  // a picture the page cannot load (no network): its words instead of a broken image
  function offlineImages(scope) {
    Array.prototype.forEach.call(scope.querySelectorAll("img[data-offline]"), function (img) {
      var note = el("span", "nb-offline", (img.getAttribute("alt") || "") + " ⟨" + img.getAttribute("data-offline").slice(0, 120) + "⟩");
      img.replaceWith(note);
    });
  }

  // ----- Markdown and mathematics -----------------------------------------------------------------------------
  var MATH = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?)\}([\s\S]+?)\\end\{\3\}|\\\(([\s\S]+?)\\\)|\$((?:[^$\\\n]|\\.)+?)\$/g;
  var CODE = /(^|\n)(```|~~~)[\s\S]*?(\n\2|$)|`+[^`\n]*`+/g;

  function katexHtml(tex, display) {
    var katex = root.katex;
    if (!katex) return null;
    try {
      return katex.renderToString(tex, { displayMode: display, throwOnError: false, strict: "ignore", trust: false,
                                         output: document.documentElement.hasAttribute("data-standalone") ? "mathml" : "htmlAndMathml" });
    } catch (error) { return null; }
  }

  // the formulas put back after sanitising, only where text was (an attribute gets the formula's own TeX as text)
  var MARK = /CEMATH(\d+)X/g;
  function texOf(item) { return item ? (item[1] ? "$$" : "$") + item[0] + (item[1] ? "$$" : "$") : ""; }
  function placeMaths(box, maths) {
    if (!maths.length) return;
    Array.prototype.forEach.call(box.querySelectorAll("*"), function (node) {
      Array.prototype.forEach.call(node.attributes, function (attribute) {
        if (MARK.test(attribute.value)) node.setAttribute(attribute.name, attribute.value.replace(MARK, function (all, n) { return texOf(maths[+n]); }));
        MARK.lastIndex = 0;
      });
    });
    var walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), texts = [];
    for (var node = walker.nextNode(); node; node = walker.nextNode()) if (node.nodeValue.indexOf("CEMATH") >= 0) texts.push(node);
    texts.forEach(function (text) {
      var parts = text.nodeValue.split(/CEMATH(\d+)X/), out = document.createDocumentFragment();
      parts.forEach(function (part, index) {
        if (index % 2 === 0) { if (part) out.appendChild(document.createTextNode(part)); return; }
        var item = maths[+part], drawn = item ? katexHtml(item[0], item[1]) : null;
        var holder = el(item && item[1] ? "div" : "span", item && item[1] ? "nb-math-block" : "nb-math");
        if (drawn) { var shape = document.createElement("template"); shape.innerHTML = drawn; holder.appendChild(shape.content); }
        else holder.textContent = texOf(item);
        out.appendChild(holder);
      });
      text.parentNode.replaceChild(out, text);
    });
  }

  function markdown(text, cell) {
    var keep = [], maths = [];
    var source = String(text).replace(CODE, function (all) { keep.push(all); return "CEKEEP" + (keep.length - 1) + "X"; });
    source = source.replace(MATH, function (all, a, b, env, envBody, c, d) {
      var display = a !== undefined || b !== undefined || env !== undefined;
      var tex = a !== undefined ? a : b !== undefined ? b : env !== undefined ? "\\begin{" + env + "}" + envBody + "\\end{" + env + "}" : c !== undefined ? c : d;
      maths.push([tex, display]);
      return "CEMATH" + (maths.length - 1) + "X";
    });
    source = source.replace(/CEKEEP(\d+)X/g, function (all, n) { return keep[+n]; });
    var attachments = cell && cell.attachments;
    if (attachments) {
      source = source.replace(/\(attachment:([^)\s]+)\)/g, function (all, name) {
        var file = attachments[decodeURIComponent(name)] || attachments[name];
        var mime = file && Object.keys(file).filter(function (key) { return IMAGE[key] || key === "image/svg+xml"; })[0];
        return mime ? "(data:" + mime + ";base64," + joined(file[mime]).replace(/\s/g, "") + ")" : all;
      });
    }
    var html = root.marked ? root.marked.parse(source, { gfm: true, breaks: false }) : "<p>" + source.replace(/[&<>]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]; }) + "</p>";
    var box = el("div", "nb-md");
    box.innerHTML = purify(html);
    placeMaths(box, maths);
    offlineImages(box);
    var used = {};
    Array.prototype.forEach.call(box.querySelectorAll("h1, h2, h3, h4"), function (heading) {
      var base = (heading.textContent || "").trim().toLowerCase().replace(/[^\wÀ-￿]+/g, "-").replace(/^-|-$/g, "") || "section";
      var id = base, n = 1;
      while (used[id] || document.getElementById("h-" + id)) { n += 1; id = base + "-" + n; }
      used[id] = true;
      heading.id = "h-" + id;
    });
    return box;
  }

  function headings(element) {
    return Array.prototype.map.call(element.querySelectorAll("h1, h2, h3"), function (heading) {
      return { level: +heading.tagName.charAt(1), text: (heading.textContent || "").trim(), id: heading.id };
    });
  }

  // ----- outputs ----------------------------------------------------------------------------------------------
  function note(text) { return el("p", "nb-note", text); }

  function picture(mime, value, metadata) {
    var img = el("img", "nb-picture");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    if (mime === "image/svg+xml") img.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(joined(value));
    else img.src = "data:" + mime + ";base64," + joined(value).replace(/\s/g, "");
    var size = metadata && metadata[mime];
    if (size && size.width) img.width = size.width;
    if (size && size.height) img.height = size.height;
    return img;
  }

  function size(bytes) { return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB"; }

  function inFolder(holder, bytes, file) {
    holder.appendChild(note(t("Too large to show ({size}): kept in the notebook's folder as {file}", { size: size(bytes || 0), file: file || "" })));
  }

  // the parts of a run's output kept beside the notebook (kernel.py large_outputs), and one too large to send
  function keptAside(holder, metadata) {
    var own = metadata.codicebook || {}, assets = own.assets || {};
    Object.keys(assets).forEach(function (mime) {
      var asset = assets[mime] || {};
      if (asset.url && IMAGE[mime] || asset.url && mime === "image/svg+xml") {
        var img = el("img", "nb-picture");
        img.loading = "lazy";
        img.alt = "";
        img.src = root.CarlEgidAssets.shown(asset.url);
        holder.appendChild(img);
      }
      if (asset.file) { inFolder(holder, asset.bytes, asset.file); return; }       // HTML, SVG: not a file of the asset store
      holder.appendChild(note(asset.error ? t("Not kept ({mime}, {size}): {reason}", { mime: mime, size: size(asset.bytes || 0), reason: asset.error })
        : t("{mime}, {size}: kept as a file of this CodiCEBook, not in the notebook", { mime: mime, size: size(asset.bytes || 0) })));
    });
    if (own.too_large) inFolder(holder, own.too_large, own.file);
    return Object.keys(assets).length > 0 || !!own.too_large;
  }

  function foldRows(box) {
    Array.prototype.forEach.call(box.querySelectorAll("table"), function (table) {
      var rows = table.tBodies.length ? table.tBodies[0].rows : null;
      if (!rows || rows.length <= MAX_ROWS) return;
      var hidden = Array.prototype.slice.call(rows, MAX_ROWS);
      hidden.forEach(function (row) { row.hidden = true; });
      var more = el("button", "nb-more", t("Show {count} more rows", { count: hidden.length }));
      more.type = "button";
      more.addEventListener("click", function () { hidden.forEach(function (row) { row.hidden = false; }); more.remove(); });
      table.parentNode.insertBefore(more, table.nextSibling);
    });
  }

  function richOutput(output) {
    var data = output.data || {}, metadata = output.metadata || {}, holder = el("div", "nb-rich");
    if (keptAside(holder, metadata)) {
      if (data["text/plain"] !== undefined) holder.appendChild(textBlock(joined(data["text/plain"]), "nb-text"));
      return holder;
    }
    var mimes = Object.keys(data);
    var image = mimes.filter(function (mime) { return IMAGE[mime]; })[0] || (data["image/svg+xml"] ? "image/svg+xml" : "");
    var widgets = root.CodiCEBookWidgets;          // notebook_widgets.js: the page's own controls (interface.notebook_widgets)
    if (data["application/vnd.jupyter.widget-view+json"]) {
      var drawn = widgets ? widgets.view(data["application/vnd.jupyter.widget-view+json"], data) : null;
      if (drawn) { holder.appendChild(drawn); return holder; }
      holder.appendChild(note(t("Not shown: it needs a running kernel")));
      if (data["text/plain"]) holder.appendChild(textBlock(joined(data["text/plain"]), "nb-text"));
      return holder;
    }
    var html = data["text/html"] !== undefined ? joined(data["text/html"]) : null;
    var framed = html !== null && widgets && /<script\b/i.test(html) ? widgets.html(html) : null;    // R's htmlwidgets
    if (framed) { holder.appendChild(framed); return holder; }
    if (html !== null && /<script\b/i.test(html) && (image || data["text/plain"] !== undefined)) html = null;
    if (html !== null) {
      var box = el("div", "nb-html");
      box.innerHTML = purify(html);
      offlineImages(box);
      foldRows(box);
      holder.appendChild(box);
      if (/<script\b/i.test(joined(data["text/html"]))) holder.appendChild(note(t("Scripts in this output are not run")));
      return holder;
    }
    if (image) { holder.appendChild(picture(image, data[image], metadata)); return holder; }
    if (data["text/markdown"] !== undefined) { holder.appendChild(markdown(joined(data["text/markdown"]), null)); return holder; }
    if (data["text/latex"] !== undefined) {
      var tex = joined(data["text/latex"]).trim().replace(/^\$\$?|\$\$?$/g, "");
      var drawn = katexHtml(tex, true);
      var math = el("div", "nb-math-block");
      if (drawn) math.innerHTML = drawn; else math.textContent = joined(data["text/latex"]);
      holder.appendChild(math);
      return holder;
    }
    if (data["application/json"] !== undefined) { holder.appendChild(textBlock(JSON.stringify(data["application/json"], null, 2), "nb-text")); return holder; }
    if (data["text/plain"] !== undefined) { holder.appendChild(textBlock(joined(data["text/plain"]), "nb-text")); return holder; }
    if (data["application/javascript"] !== undefined) { holder.appendChild(note(t("Scripts in this output are not run"))); return holder; }
    holder.appendChild(note(mimes.join(", ")));
    return holder;
  }

  // A desktop window cannot open in a cell's kernel (a sandbox with no display): tkinter's TclError, Qt's platform
  // plugin, pygame's video device, matplotlib's GUI backend or "non-interactive" warning get one plain line under them
  var NO_DISPLAY = /couldn't connect to display|no display name and no \$DISPLAY|could not connect to display|cannot open display|could not load the qt platform plugin|qt\.qpa\.(?:xcb|plugin)|no available video device|video system not initiali[sz]ed|non-interactive, and thus cannot be shown|interactive framework, as 'headless' is currently running|gtk couldn't be initiali[sz]ed/i;
  var NO_DISPLAY_HINT = "A notebook has no desktop window: use ipywidgets for buttons and controls, and matplotlib for charts (plt.show()).";
  function noDisplay(text) {
    return NO_DISPLAY.test(String(text || "").replace(/\u001b\[[0-9;]*m/g, "")) ? el("p", "nb-note nb-hint", t(NO_DISPLAY_HINT)) : null;
  }

  function outputs(cell) {
    var list = [];
    (cell.outputs || []).forEach(function (output) {
      var kind = output.output_type, item = el("div", "nb-output"), hint = null;
      item.setAttribute("data-type", kind || "");
      if (kind === "stream") {
        item.appendChild(textBlock(joined(output.text), output.name === "stderr" ? "nb-text nb-stderr" : "nb-text"));
        if (output.name === "stderr") hint = noDisplay(joined(output.text));
      } else if (kind === "error") {
        var trace = (output.traceback || []).join("\n") || (output.ename + ": " + output.evalue);
        item.appendChild(textBlock(trace, "nb-text nb-error"));
        hint = noDisplay(output.ename + ": " + output.evalue + "\n" + trace);
      } else if (kind === "execute_result" || kind === "display_data") item.appendChild(richOutput(output));
      else item.appendChild(note(String(kind || "")));
      if (hint) item.appendChild(hint);
      list.push(item);
    });
    return list;
  }

  root.CodiCEBookRender = { code: code, tokens: tokens, ansi: ansi, markdown: markdown, outputs: outputs, headings: headings,
                            el: el, joined: joined, textBlock: textBlock, size: size, sanitize: purify };
})(window);
