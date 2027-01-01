// The closed HTML subset of a document's Markdown and its strict allow-list sanitizer, the same code as
// kinds/doc_markup.py (a node test gives both the same inputs, hostile ones included, and compares the answers):
//   text colour  <span style="color: #c5221f">   highlight  <span style="background-color: #fef7c3">
//   alignment    <div align="center"> ... </div> (center, right, justify; left is written as nothing)
// A colour is a preset's name, #rgb, #rrggbb or rgb(r, g, b), written as lowercase #rrggbb; nothing else survives.
//   CarlEgidDocMarkup.color(value, highlight)  "#rrggbb" | null      .style(text)  canonical style | ""
//   .align(value)  "center" | "right" | "justify" | ""                  .tag(text)    canonical | "" | null
//   .clean(markdown)  allowed tags canonical, outside code              .variants(hex, highlight) [light, dark]
//   .alignOf(style, align)  a block element's alignment (md_convert.js)
//   .PRESETS {name: [text light, text dark, highlight light, highlight dark]}
// Works in a page and in node alike.
(function (root) {
  "use strict";
  var PRESETS = {
    grey: ["#5f6368", "#bdc1c6", "#e8eaed", "#4a4d52"],
    red: ["#c5221f", "#f28b82", "#fce8e6", "#6e2620"],
    orange: ["#b45309", "#fbbc6a", "#fdebd3", "#6b3d12"],
    yellow: ["#856404", "#fdd663", "#fef7c3", "#5c4f0e"],
    green: ["#137333", "#81c995", "#e6f4ea", "#1f5332"],
    teal: ["#00796b", "#6fd3c6", "#ddf3f0", "#16514a"],
    blue: ["#1a5fb4", "#8ab4f8", "#e3eefc", "#1f4470"],
    purple: ["#7b3fbf", "#c58af9", "#f1e7fd", "#4b3170"],
    pink: ["#b80672", "#f78fc6", "#fde7f3", "#6a1f4a"]
  };
  var ALIGNS = { center: 1, right: 1, justify: 1 };
  var LIGHT_BG = "#f9f9f7", DARK_BG = "#262624", LIGHT_INK = "#28251f", DARK_INK = "#ece8e0", MIN_CONTRAST = 4.5;
  var TEXT_DARK = {}, FILL_DARK = {};
  Object.keys(PRESETS).forEach(function (name) {
    var p = PRESETS[name];
    TEXT_DARK[p[0]] = p[1];
    FILL_DARK[p[2]] = p[3];
  });
  var WS = "[ \\t\\n\\r\\f]", NAME = "[^ \\t\\n\\r\\f=<>/\"'`]+", BARE = "[^ \\t\\n\\r\\f\"'=<>`]+";
  var HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/;
  var RGB = new RegExp("^rgb\\(" + WS + "*([0-9]{1,3})" + WS + "*," + WS + "*([0-9]{1,3})" + WS + "*," + WS +
                       "*([0-9]{1,3})" + WS + "*\\)$");
  var ATTRS = "(?:" + WS + "+" + NAME + "(?:" + WS + "*=" + WS + "*(?:\"[^\"<>]*\"|'[^'<>]*'|" + BARE + "))?)*";
  var TAG_SOURCE = "<(/?)([Ss][Pp][Aa][Nn]|[Dd][Ii][Vv]|[Pp])(" + ATTRS + ")" + WS + "*>";
  var TAG_ONE = new RegExp("^" + TAG_SOURCE + "$");
  var ATTR = new RegExp(WS + "+(" + NAME + ")(?:" + WS + "*=" + WS + "*(?:\"([^\"<>]*)\"|'([^'<>]*)'|(" + BARE + ")))?", "y");
  var FENCE = /^ {0,3}(`{3,}|~{3,})/;
  var INLINE_CODE = /(`+)(?:(?!\n[ \t]*\n)[\s\S])+?(?<!`)\1(?!`)/g;

  function strip(text) { return text.replace(/^[ \t\n\r\f]+|[ \t\n\r\f]+$/g, ""); }
  function hex2(n) { return (n < 16 ? "0" : "") + n.toString(16); }
  function partition(text) {
    var at = text.indexOf(":");
    return at < 0 ? [text, "", ""] : [text.slice(0, at), ":", text.slice(at + 1)];
  }

  function color(value, highlight) {
    var text = strip(String(value == null ? "" : value)).toLowerCase(), found;
    if (Object.prototype.hasOwnProperty.call(PRESETS, text)) return PRESETS[text][highlight ? 2 : 0];
    found = HEX.exec(text);
    if (found) return "#" + (found[1].length === 3 ? found[1].replace(/./g, "$&$&") : found[1]);
    found = RGB.exec(text);
    if (found && +found[1] <= 255 && +found[2] <= 255 && +found[3] <= 255) return "#" + hex2(+found[1]) + hex2(+found[2]) + hex2(+found[3]);
    return null;
  }
  function style(text) {
    var found = {};
    String(text == null ? "" : text).split(";").forEach(function (declaration) {
      var parts = partition(declaration), name = strip(parts[0]).toLowerCase();
      if (!parts[1] || (name !== "color" && name !== "background-color")) return;
      var parsed = color(parts[2], name === "background-color");
      if (parsed) found[name] = parsed;
    });
    return ["color", "background-color"].filter(function (name) { return found[name]; })
      .map(function (name) { return name + ": " + found[name]; }).join("; ");
  }
  function align(value) {
    var text = strip(String(value == null ? "" : value)).toLowerCase();
    return ALIGNS[text] === 1 && Object.prototype.hasOwnProperty.call(ALIGNS, text) ? text : "";
  }
  function attributes(text) {
    var found = {}, at = 0, match;
    ATTR.lastIndex = 0;
    while ((match = ATTR.exec(text))) {
      at = ATTR.lastIndex;
      var name = match[1].toLowerCase();
      if (!Object.prototype.hasOwnProperty.call(found, name)) {
        found[name] = match[2] !== undefined ? match[2] : match[3] !== undefined ? match[3] : match[4] !== undefined ? match[4] : "";
      }
    }
    return strip(text.slice(at)) === "" ? found : null;
  }
  function blockAlign(attrs) {
    if (Object.prototype.hasOwnProperty.call(attrs, "align")) return align(attrs.align);
    var chosen = "";
    (Object.prototype.hasOwnProperty.call(attrs, "style") ? attrs.style : "").split(";").forEach(function (declaration) {
      var parts = partition(declaration);
      if (parts[1] && strip(parts[0]).toLowerCase() === "text-align" && align(parts[2])) chosen = align(parts[2]);
    });
    return chosen;
  }
  function tag(text) {
    var found = TAG_ONE.exec(String(text == null ? "" : text));
    if (!found) return null;
    var closing = found[1], name = found[2].toLowerCase(), rest = found[3];
    if (closing) return strip(rest) ? null : (name === "span" ? "</span>" : "</div>");
    var attrs = attributes(rest);
    if (attrs === null) return null;
    var kept;
    if (name === "span") {
      kept = style(Object.prototype.hasOwnProperty.call(attrs, "style") ? attrs.style : "");
      return kept ? '<span style="' + kept + '">' : "";
    }
    kept = blockAlign(attrs);
    return kept ? '<div align="' + kept + '">' : "";
  }

  function codeSpans(text) {
    var spans = [], at = 0, fence = "", fenceStart = 0;
    (text.match(/[^\n]*\n|[^\n]+$/g) || []).forEach(function (line) {
      var found = FENCE.exec(line);
      if (fence) {
        if (found && found[1].charAt(0) === fence.charAt(0) && found[1].length >= fence.length) {
          spans.push([fenceStart, at + line.length]);
          fence = "";
        }
      } else if (found) { fence = found[1]; fenceStart = at; }
      at += line.length;
    });
    if (fence) spans.push([fenceStart, text.length]);
    var inline = [], last = 0;
    spans.concat([[text.length, text.length]]).forEach(function (span) {
      var part = text.slice(last, span[0]), m;
      INLINE_CODE.lastIndex = 0;
      while ((m = INLINE_CODE.exec(part))) inline.push([last + m.index, last + m.index + m[0].length]);
      last = span[1];
    });
    return spans.concat(inline).sort(function (a, b) { return a[0] - b[0] || a[1] - b[1]; });
  }
  function escaped(text, at) {
    var slashes = 0;
    while (at - slashes - 1 >= 0 && text.charAt(at - slashes - 1) === "\\") slashes++;
    return slashes % 2 === 1;
  }
  function clean(markdown) {
    var text = String(markdown == null ? "" : markdown), code = codeSpans(text), pieces = [], stack = [], at = 0, skip = 0;
    var all = new RegExp(TAG_SOURCE, "g"), match;
    while ((match = all.exec(text))) {
      var start = match.index;
      while (skip < code.length && code[skip][1] <= start) skip++;
      if ((skip < code.length && code[skip][0] <= start) || escaped(text, start)) continue;
      var made = tag(match[0]);
      if (made === null) continue;
      pieces.push(text.slice(at, start));
      at = start + match[0].length;
      var family = match[2].toLowerCase() === "span" ? "span" : "div";
      if (!match[1]) {
        stack.push([family, pieces.length, match[0], made]);
        pieces.push(made);
        continue;
      }
      var opened = -1;
      for (var i = stack.length - 1; i >= 0; i--) if (stack[i][0] === family) { opened = i; break; }
      if (opened < 0) { pieces.push(match[0]); continue; }
      stack.slice(opened + 1).forEach(function (entry) { pieces[entry[1]] = entry[2]; });
      pieces.push(stack[opened][3] ? made : "");
      stack.length = opened;
    }
    stack.forEach(function (entry) { pieces[entry[1]] = entry[2]; });
    pieces.push(text.slice(at));
    return pieces.join("");
  }

  // ----- what the page shows -------------------------------------------------------------------------------------
  function channel(value) {
    value /= 255;
    return value <= 0.04045 ? value / 12.92 : Math.pow((value + 0.055) / 1.055, 2.4);
  }
  function parts(hex) { return [1, 3, 5].map(function (i) { return parseInt(hex.slice(i, i + 2), 16); }); }
  function luminance(hex) {
    var c = parts(hex);
    return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2]);
  }
  function contrast(one, two) {
    var a = luminance(one), b = luminance(two);
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  }
  function mix(hex, toward, step) {
    return "#" + parts(hex).map(function (part) { return hex2(Math.floor((part * (20 - step) + toward * step + 10) / 20)); }).join("");
  }
  function readable(hex, other, toward) {
    for (var step = 0; step <= 20; step++) {
      var mixed = mix(hex, toward, step);
      if (contrast(mixed, other) >= MIN_CONTRAST) return mixed;
    }
    return mix(hex, toward, 20);
  }
  function variants(hex, highlight) {
    if (highlight) return [readable(hex, LIGHT_INK, 255), FILL_DARK[hex] || readable(hex, DARK_INK, 0)];
    return [readable(hex, LIGHT_BG, 0), TEXT_DARK[hex] || readable(hex, DARK_BG, 255)];
  }

  // a block element's alignment, from its align attribute or its style's text-align (what a browser writes)
  function alignOf(styleText, alignAttr) {
    var attrs = {};
    if (alignAttr) attrs.align = alignAttr;
    attrs.style = styleText || "";
    return blockAlign(attrs);
  }

  var api = { PRESETS: PRESETS, color: color, style: style, align: align, tag: tag, clean: clean, variants: variants,
              contrast: contrast, alignOf: alignOf };
  root.CarlEgidDocMarkup = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
