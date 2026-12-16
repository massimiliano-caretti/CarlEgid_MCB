// The document kind, what comes in from outside (needs doc_editor.js):
//   rich paste   pasted HTML (a web page, Google Docs, Word) keeps its headings, lists, bold / italic / underline /
//                strike, links, code, quotes and tables, text and highlight colours and a paragraph's alignment
//                (doc_markup.js: only what the document keeps; black text and white fill are no colour);
//                everything else goes: scripts, styles, classes, event attributes, forms, frames. A picture from elsewhere is never fetched: it comes in as a link to it.
//                Shift+Ctrl+V pastes plain text.
//   images       the Image popover's "Upload from computer", a pasted picture, a picture dropped on the page: kept in
//                the AppliCE's files (carlegid.files.add), else in the document itself (scaled down, as slides do);
//                a click on an image while editing changes its description (alt text) or removes it.
(function (root) {
  "use strict";
  var E = root.CarlEgidDocEditor;
  if (!E) return;
  var t = E.t, doc = E.doc, esc = E.escapeHtml, plain = false;
  var MAX_SIDE = 1600, MAX_BYTES = 2 * 1024 * 1024, IMAGE = /^image\/(png|jpeg|gif|webp)$/;
  var KEEP = { P: 1, BR: 1, H1: 1, H2: 1, H3: 1, H4: 1, H5: 1, H6: 1, UL: 1, OL: 1, LI: 1, STRONG: 1, B: 1, EM: 1, I: 1,
               U: 1, S: 1, DEL: 1, STRIKE: 1, CODE: 1, PRE: 1, BLOCKQUOTE: 1, A: 1, TABLE: 1, THEAD: 1, TBODY: 1,
               TR: 1, TH: 1, TD: 1, HR: 1, MARK: 1, IMG: 1, SUP: 1, SUB: 1 };
  var DROP = { SCRIPT: 1, STYLE: 1, TEMPLATE: 1, NOSCRIPT: 1, IFRAME: 1, OBJECT: 1, EMBED: 1, FORM: 1, INPUT: 1,
               BUTTON: 1, SELECT: 1, TEXTAREA: 1, SVG: 1, CANVAS: 1, VIDEO: 1, AUDIO: 1, HEAD: 1, TITLE: 1, META: 1, LINK: 1 };
  var BLOCKY = /^(P|DIV|H[1-6]|UL|OL|LI|PRE|BLOCKQUOTE|TABLE|TR|TD|TH|HR|SECTION|ARTICLE)$/;

  function safeHref(href) { return /^(https?:|mailto:|tel:|#)/i.test(href || "") ? href : ""; }
  // the inline marks a style says (Google Docs writes <span style="font-weight:700"> rather than <b>)
  function styled(el, inner) {
    var style = (el.getAttribute("style") || "").toLowerCase(), out = inner;
    if (/font-weight:\s*(bold|[6-9]00)/.test(style)) out = "<strong>" + out + "</strong>";
    if (/font-style:\s*italic/.test(style)) out = "<em>" + out + "</em>";
    if (/text-decoration[^;]*underline/.test(style)) out = "<u>" + out + "</u>";
    if (/text-decoration[^;]*line-through/.test(style)) out = "<s>" + out + "</s>";
    var M = root.CarlEgidDocMarkup, colours = M ? M.style(style).split("; ").filter(function (one) {
      return one && one !== "color: #000000" && one !== "background-color: #ffffff";
    }).join("; ") : "";
    return colours && out ? '<span style="' + colours + '">' + out + "</span>" : out;
  }
  function clean(node) {
    var out = "";
    Array.prototype.forEach.call(node.childNodes, function (n) {
      if (n.nodeType === 3) { out += esc(n.nodeValue.replace(/[\r\n]+/g, " ")); return; }
      if (n.nodeType !== 1) return;
      var tag = n.nodeName.toUpperCase();
      if (DROP[tag]) return;
      var inner = clean(n);
      if (tag === "B" && /font-weight:\s*(normal|400)/i.test(n.getAttribute("style") || "")) { out += inner; return; }   // Google Docs' wrapper
      if (tag === "A") { var href = safeHref(n.getAttribute("href")); out += href && inner ? '<a href="' + esc(href) + '">' + inner + "</a>" : inner; return; }
      if (tag === "IMG") {
        var src = n.getAttribute("src") || "", alt = n.getAttribute("alt") || "";
        if (/^data:image\/(png|jpeg|gif|webp);base64,/i.test(src) && src.length < MAX_BYTES * 1.4) out += '<img src="' + esc(src) + '" alt="' + esc(alt) + '">';
        else if (/^https?:/i.test(src)) out += '<a href="' + esc(src) + '">' + esc(alt || t("Image")) + "</a>";     // never fetched
        return;
      }
      if (tag === "DIV" || tag === "SECTION" || tag === "ARTICLE") {
        out += Array.prototype.some.call(n.childNodes, function (c) { return c.nodeType === 1 && BLOCKY.test(c.nodeName.toUpperCase()); }) ? inner : "<p>" + inner + "</p>";
        return;
      }
      if (!KEEP[tag]) { out += styled(n, inner); return; }
      if (tag === "BR" || tag === "HR") { out += "<" + tag.toLowerCase() + ">"; return; }
      var attrs = "";
      if (tag === "OL" && /^\d+$/.test(n.getAttribute("start") || "")) attrs = ' start="' + n.getAttribute("start") + '"';
      var M = root.CarlEgidDocMarkup, aligned = M && (tag === "P" || /^H[1-6]$/.test(tag)) ? M.alignOf(n.getAttribute("style"), n.getAttribute("align")) : "";
      if (aligned) attrs = ' style="text-align:' + aligned + '"';
      var how = (n.getAttribute("style") || "") + ";" + (n.getAttribute("align") || "");
      if ((tag === "TD" || tag === "TH") && /(text-align:\s*|^;|;)(center|right)/i.test(how)) attrs = ' style="text-align:' + (/center/i.test(how) ? "center" : "right") + '"';
      var name = tag.toLowerCase();
      out += "<" + name + attrs + ">" + (tag === "P" || /^H/.test(tag) || tag === "LI" ? styled(n, inner) : inner) + "</" + name + ">";
    });
    return out;
  }
  function sanitize(html) {
    var parsed = new DOMParser().parseFromString(html, "text/html");       // inert: nothing runs, nothing is fetched
    return clean(parsed.body).replace(/<p>\s*<\/p>/g, "");
  }
  root.CarlEgidDocPaste = { sanitize: sanitize };

  // ----- images ------------------------------------------------------------------------------------------------
  function inDocument(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onerror = function () { reject(new Error(t("Not an image"))); };
      reader.onload = function () {
        var image = new Image();
        image.onerror = function () { reject(new Error(t("Not an image"))); };
        image.onload = function () {
          var scale = Math.min(1, MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight)), paint = document.createElement("canvas");
          paint.width = Math.max(1, Math.round(image.naturalWidth * scale));
          paint.height = Math.max(1, Math.round(image.naturalHeight * scale));
          paint.getContext("2d").drawImage(image, 0, 0, paint.width, paint.height);
          var url = paint.toDataURL(file.type === "image/png" ? "image/png" : "image/jpeg", 0.86);
          if (url.length * 0.75 > MAX_BYTES) url = paint.toDataURL("image/jpeg", 0.75);
          if (url.length * 0.75 > MAX_BYTES) reject(new Error(t("The image is too large (at most {size} MB)", { size: 2 })));
          else resolve(url);
        };
        image.src = reader.result;
      };
      reader.readAsDataURL(file);
    });
  }
  function upload(file) {
    if (!IMAGE.test(file.type || "")) return Promise.reject(new Error(t("Not an image")));
    var g = root.carlegid, added = g && g.files && typeof g.files.add === "function" ? Promise.resolve(g.files.add(file)) : Promise.reject(new Error("no files"));
    return added.then(function (made) {
      if (made && made.url) return made.url;
      throw new Error("no url");
    }).catch(function () { return inDocument(file); });
  }
  function say(text) { var status = document.querySelector(".office-status"); if (status) status.textContent = text; }
  function altOf(file) { return (file.name || "").replace(/\.\w+$/, "").replace(/[-_]+/g, " ").trim(); }
  function insertImages(files, alt) {
    var list = Array.prototype.filter.call(files, function (f) { return IMAGE.test(f.type || ""); });
    if (!list.length) return false;
    E.rememberRange();
    say(t("Adding the image…"));
    list.reduce(function (chain, file) {
      return chain.then(function () { return upload(file); }).then(function (src) {
        E.insert('<img src="' + esc(src) + '" alt="' + esc(alt !== undefined ? alt : altOf(file)) + '">');
        say("");
      });
    }, Promise.resolve()).catch(function (error) { say(error.message); });
    return true;
  }
  root.CarlEgidDocPaste.insertImages = insertImages;

  // the Image popover gets "Upload from computer" (doc_editor.js builds the popover; this adds the button)
  var observer = new MutationObserver(function () {
    var pop = document.querySelector(".doc-pop");
    if (!pop || !pop.classList.contains("image-pop") || pop.querySelector(".doc-upload")) return;
    var input = document.createElement("input"), pick = document.createElement("button");
    input.type = "file";
    input.accept = "image/png,image/jpeg,image/gif,image/webp";
    input.hidden = true;
    input.className = "doc-upload-input";
    pick.type = "button";
    pick.className = "doc-upload";
    pick.textContent = t("Upload from computer");
    pick.addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var alt = pop.querySelectorAll("label input")[1];
      if (input.files && input.files.length) { E.closePop(); insertImages(input.files, alt && alt.value ? alt.value : undefined); }
    });
    pop.insertBefore(pick, pop.querySelector("label"));
    pop.appendChild(input);
  });
  observer.observe(document.body, { childList: true });

  function altPop(img) {
    E.popover(img, function (p) {
      var alt = E.field(p, t("Description"), img.getAttribute("alt") || ""), row = document.createElement("div");
      row.className = "row";
      p.appendChild(row);
      function apply() {
        E.closePop();
        var copy = img.cloneNode(false);
        copy.setAttribute("alt", alt.value.trim());
        E.replace(img, copy.outerHTML);
      }
      E.action(row, t("Apply"), true, apply);
      E.action(row, t("Remove image"), false, function () { E.closePop(); E.replace(img, ""); });
      E.action(row, t("Cancel"), false, E.closePop);
      alt.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); apply(); } if (e.key === "Escape") E.closePop(); });
    });
  }
  doc.addEventListener("click", function (event) {
    if (E.editing() && event.target.nodeName === "IMG" && doc.contains(event.target)) { event.preventDefault(); altPop(event.target); }
  });

  // ----- paste and drop ----------------------------------------------------------------------------------------
  doc.addEventListener("keydown", function (event) {
    plain = (event.ctrlKey || event.metaKey) && event.shiftKey && (event.key === "v" || event.key === "V");
  });
  doc.addEventListener("paste", function (event) {
    if (!E.editing()) return;
    event.preventDefault();
    var data = event.clipboardData, asText = plain;
    plain = false;
    if (data.files && data.files.length && insertImages(data.files)) return;
    var html = asText ? "" : data.getData("text/html"), text = data.getData("text/plain");
    function paste() {
      var cell = E.cellOf(root.getSelection().anchorNode), cleaned = html ? sanitize(html) : "";
      // in a table cell only the text goes in (a Markdown cell holds one line)
      if (cleaned && !cell) document.execCommand("insertHTML", false, cleaned);
      else document.execCommand("insertText", false, text);
      E.changed();
    }
    // the colours a paste keeps need the sanitizer (the on-demand file, asked at Edit): a paste in the first moment
    // waits for it
    if (html && !root.CarlEgidDocMarkup) E.tools().then(paste, paste); else paste();
  });
  doc.addEventListener("dragover", function (event) { if (E.editing()) event.preventDefault(); });
  doc.addEventListener("drop", function (event) {
    if (!E.editing()) return;
    event.preventDefault();
    var files = event.dataTransfer && event.dataTransfer.files;
    if (!files || !files.length) return;
    var at = document.caretRangeFromPoint ? document.caretRangeFromPoint(event.clientX, event.clientY) : null;
    if (at && doc.contains(at.startContainer)) { var s = root.getSelection(); s.removeAllRanges(); s.addRange(at); }
    insertImages(files);
  });
})(window);
