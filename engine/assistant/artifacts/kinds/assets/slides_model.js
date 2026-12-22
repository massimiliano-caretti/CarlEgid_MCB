// The slides kind, the deck in the page: the model read from the editor's island, a slide's markup by its layout (the
// same as slides_layouts.py), layout changes that keep the text, and the outline written back as slides.md (the
// rules of slides_model.py: comment lines for layout, align, size, fit, theme, accent) or slides.json.
//
//   CarlEgidSlideModel.create(data)               the deck: {title, theme, accent, format, system, slides: [slide]}
//   CarlEgidSlideModel.blank(layout)              a new empty slide; .copy(slide) a duplicate
//   CarlEgidSlideModel.setLayout(slide, layout)   the text moved into the new layout's regions (none lost: kept aside)
//   CarlEgidSlideModel.element(doc, slide, index, options)   <section class="slide"> ({placeholder(name), editable})
//   CarlEgidSlideModel.toMarkdown(deck) / toJSON(deck)        the outline text (regions' Markdown in slide.md)
// A slide: {id, layout, align, size, fit ("contain" | "cover"), image, image_alt, md: {region: Markdown}, html: {region: safe HTML}, notes,
// notesHtml, stale: {region: true}, objects: [chart or shape (slides_objects.py), its html the engine's markup until
// it changes], transition, builds: [{region, effect, each?}] (slides_motion.py)}; html comes from the engine's render (or the user's own typing), md is written
// again only for the stale regions (md_convert.js), so an untouched region keeps its Markdown as it was.
// Pure apart from element(): runs in node for the tests.
(function (root) {
  "use strict";
  var LAYOUTS = {
    "title": ["title", "subtitle"], "content": ["title", "body"], "two-column": ["title", "left", "right"],
    "image-text": ["title", "body"], "section": ["title", "subtitle"], "quote": ["quote", "attribution"],
    "big-number": ["title", "number", "caption"]
  };
  var INLINE = { title: 1, attribution: 1, number: 1, caption: 1 };
  var CARRY = {          // where a region's text comes from when the new layout has it and the old one did not
    body: ["left", "quote", "subtitle", "caption", "right"], left: ["body", "quote", "subtitle"],
    right: [], quote: ["body", "left", "subtitle", "title"], subtitle: ["body", "caption", "left"],
    caption: ["subtitle", "body"], title: [], number: [], attribution: []
  };
  var BLOCKY = /^\s*(?:[-*+]\s|\d{1,9}[.)]\s|\||```|~~~|>|!\[)/;
  var HEADING = /^ {0,3}#{1,6}\s+(.*?)\s*#*\s*$/;
  var counter = 0;

  function id() { counter += 1; return "s" + counter + "-" + Math.random().toString(36).slice(2, 7); }
  function own(object, key) { return Object.prototype.hasOwnProperty.call(object, key); }
  function clone(value) { return JSON.parse(JSON.stringify(value)); }

  function slideFrom(item) {
    return {
      id: id(), layout: LAYOUTS[item.layout] ? item.layout : "content", align: item.align || "left",
      size: item.size | 0, fit: item.fit === "cover" ? "cover" : "contain", image: item.image || "", image_alt: item.image_alt || "", md: clone(item.md || {}),
      html: clone(item.html || {}), notes: item.notes || "", notesHtml: item.notesHtml || "", stale: {},
      background: HEX.test(item.background || "") ? item.background.toLowerCase() : "", styles: cleanStyles(item.styles),
      objects: clone(item.objects || []), transition: TRANSITIONS[item.transition] ? item.transition : "",
      builds: cleanBuilds(item.builds, item.layout)
    };
  }
  // ----- motion (slides_motion.py): a slide's transition, its text boxes coming in one click at a time ----------
  var TRANSITIONS = { fade: 1, slide: 1, zoom: 1 }, EFFECTS = { appear: 1, fade: 1, fly: 1 };
  function cleanBuilds(list, layout) {
    var seen = {}, regions = LAYOUTS[layout] || LAYOUTS.content;
    return (Array.isArray(list) ? list : []).filter(function (item) {
      if (!item || !EFFECTS[item.effect] || regions.indexOf(item.region) < 0 || seen[item.region]) return false;
      seen[item.region] = 1;
      return true;
    }).map(function (item) { return item.each ? { region: item.region, effect: item.effect, each: true } : { region: item.region, effect: item.effect }; });
  }
  function buildsText(builds) {
    return builds.map(function (item) { return item.region + " " + item.effect + (item.each ? " each" : ""); }).join(", ");
  }
  // a text box's own colour and size (slides_model.py clean_styles): {region: {color: "#hex", size: -2..3}}, only set ones
  var HEX = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
  function cleanStyles(value) {
    var out = {};
    Object.keys(value && typeof value === "object" ? value : {}).forEach(function (region) {
      var style = value[region] || {}, kept = {}, size = Math.max(-2, Math.min(3, Math.round(+style.size || 0)));
      if (HEX.test(style.color || "")) kept.color = style.color.toLowerCase();
      if (size) kept.size = size;
      if (kept.color || kept.size) out[region] = kept;
    });
    return out;
  }
  function stylesText(styles) {
    return Object.keys(styles).map(function (region) {
      var style = styles[region], text = region;
      if (style.color) text += " color=" + style.color;
      if (style.size) text += " size=" + style.size;
      return text;
    }).join(", ");
  }
  // #ffffff or a near black, whichever reads better on the colour (slides_layouts.py on_colour)
  function onColour(hex) {
    var text = hex.replace("#", "");
    if (text.length === 3) text = text.replace(/./g, function (c) { return c + c; });
    var lum = [0, 2, 4].map(function (at) {
      var c = parseInt(text.slice(at, at + 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    var l = 0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2];
    return (l + 0.05) / 0.05 > 1.05 / (l + 0.05) ? "#1a1714" : "#ffffff";
  }
  function create(data) {
    data = data || {};
    if (data.layouts) LAYOUTS = data.layouts;
    if (data.inline) { INLINE = {}; data.inline.forEach(function (name) { INLINE[name] = 1; }); }
    return { title: data.title || "", theme: data.theme || "warm", accent: data.accent || "", format: data.format || "md",
             system: data.system || "", slides: (data.slides || []).map(slideFrom) };
  }
  function blank(layout) { return slideFrom({ layout: layout || "content" }); }
  function copy(slide) { var made = clone(slide); made.id = id(); return made; }

  function filled(slide, name) { return !!((slide.md[name] || "").trim() || (slide.html[name] || "").trim()); }
  function setLayout(slide, layout) {
    if (!LAYOUTS[layout] || slide.layout === layout) return slide;
    var before = LAYOUTS[slide.layout] || [], after = LAYOUTS[layout];
    after.forEach(function (name) {
      if (filled(slide, name)) return;
      var from = (CARRY[name] || []).filter(function (other) {
        return before.indexOf(other) >= 0 && after.indexOf(other) < 0 && filled(slide, other);
      })[0];
      if (!from) return;
      slide.md[name] = slide.md[from] || "";
      slide.html[name] = slide.html[from] || "";
      if (slide.stale[from]) slide.stale[name] = true;
      delete slide.md[from]; delete slide.html[from]; delete slide.stale[from];
      (slide.builds || []).forEach(function (item) { if (item.region === from) item.region = name; });
    });
    slide.layout = layout;
    slide.builds = cleanBuilds(slide.builds, layout);
    return slide;
  }

  // ----- the outline written back (mirrors slides_model.py body_markdown / deck_markdown / deck_json) ----------
  function text(slide, name) { return String(slide.md[name] || "").trim(); }
  function bodyMarkdown(slide) {
    var get = function (name) { return text(slide, name); };
    var head = get("title") && slide.layout !== "quote" ? ["# " + get("title")] : [];
    var parts;
    if (slide.layout === "title" || slide.layout === "section") parts = head.concat([get("subtitle")]);
    else if (slide.layout === "two-column") parts = head.concat([get("left"), "<!-- column -->", get("right")]);
    else if (slide.layout === "image-text") {
      parts = head.concat(slide.image ? ["![" + (slide.image_alt || "") + "](" + slide.image + ")"] : []).concat([get("body")]);
    } else if (slide.layout === "quote") {
      var quoted = get("quote") ? get("quote").split("\n").map(function (line) { return line.trim() ? "> " + line : ">"; }).join("\n") : "";
      parts = [quoted, get("attribution") ? "— " + get("attribution") : ""];
    } else if (slide.layout === "big-number") parts = head.concat([get("number"), get("caption")]);
    else parts = head.concat([get("body")]);
    return parts.filter(function (part) { return part; }).join("\n\n").trim();
  }
  function titleAndRest(lines) {
    for (var at = 0; at < lines.length; at++) {
      if (!lines[at].trim()) continue;
      var match = HEADING.exec(lines[at]);
      return match ? [match[1], lines.slice(at + 1)] : ["", lines];
    }
    return ["", lines];
  }
  function autoLayout(index, title, rest, objects) {
    var lines = rest.split("\n").filter(function (line) { return line.trim(); });
    if (index === 0 && title && lines.length <= 3 && !lines.some(function (line) { return BLOCKY.test(line); })) return "title";
    if (index > 0 && title && !lines.length && !objects) return "section";
    return "content";
  }
  // ----- a slide's charts and shapes written back (slides_objects.py markdown / to_json) -------------------------
  var SERIES_LIGHT = ["#2f6db3", "#2e7d4f", "#a86b12", "#7b4fa8", "#0f766e"];      // slides_layouts.py
  var SERIES_DARK = ["#7fb2ec", "#7cc79a", "#e3b25c", "#b99be6", "#5cc8bd"];
  var LINES = { line: 1, arrow: 1 }, NUMBER = /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$/;
  function num(value) { var r = Math.floor(value * 10 + 0.5) / 10; return Number.isInteger(r) ? String(r) : r.toFixed(1); }
  function encode(text) { return text.replace(/%/g, "%25").replace(/"/g, "%22").replace(/>/g, "%3E").replace(/\n/g, "%0A"); }
  function cellOut(text) { return /[,"]/.test(text) || /^[|`~]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text; }
  function filledRow(row, at) { return at === 0 || row.some(function (cell) { return cell; }); }
  function objectsMarkdown(objects) {
    return objects.map(function (item) {
      var place = "x=" + num(item.x) + " y=" + num(item.y) + " w=" + num(item.w) + " h=" + num(item.h);
      if (item.chart) {
        var head = "```chart " + item.chart + " " + place + (item.stacked ? " stacked=" + item.stacked : "") +
          ["title", "x_title", "y_title"].map(function (key) { return item[key] ? " " + key + '="' + encode(item[key]) + '"' : ""; }).join("") +
          (EFFECTS[item.build] ? " build=" + item.build : "");
        return [head].concat(item.data.filter(filledRow).map(function (row) { return row.map(cellOut).join(", "); }), ["```"]).join("\n");
      }
      var paints = (LINES[item.shape] ? " stroke=" + item.stroke : " fill=" + item.fill + " stroke=" + item.stroke) + (item.rot ? " rot=" + num(item.rot) : "");
      var words = item.text && !LINES[item.shape] ? ' text="' + encode(item.text) + '"' : "";
      return "<!-- shape: " + item.shape + " " + place + paints + words + (EFFECTS[item.build] ? " build=" + item.build : "") + " -->";
    }).join("\n\n");
  }
  function objectsJSON(objects) {
    return objects.map(function (item) {
      var made = item.chart ? { chart: item.chart } : { shape: item.shape };
      ["x", "y", "w", "h"].forEach(function (key) { made[key] = item[key]; });
      if (item.chart) {
        ["title", "stacked", "x_title", "y_title", "build"].forEach(function (key) { if (item[key]) made[key] = item[key]; });
        made.data = item.data.filter(filledRow).map(function (row, at) {
          return at === 0 ? row.slice() : [row[0]].concat(row.slice(1).map(function (cell) { return NUMBER.test(cell.trim()) ? Number(cell) : cell; }));
        });
      } else {
        if (!LINES[item.shape]) made.fill = item.fill;
        made.stroke = item.stroke;
        if (item.rot) made.rot = item.rot;
        if (item.text && !LINES[item.shape]) made.text = item.text;
        if (EFFECTS[item.build]) made.build = item.build;
      }
      return made;
    });
  }
  function toMarkdown(deck) {
    return deck.slides.map(function (slide, index) {
      var body = bodyMarkdown(slide), split = titleAndRest(body.split("\n"));
      var objects = slide.objects || [];
      var settings = slide.layout === autoLayout(index, split[0], split[1].join("\n"), objects.length > 0) ? [] : ["layout: " + slide.layout];
      if (slide.align && slide.align !== "left") settings.push("align: " + slide.align);
      if (slide.size) settings.push("size: " + slide.size);
      if (slide.fit === "cover" && slide.image) settings.push("fit: cover");
      if (slide.background) settings.push("background: " + slide.background);
      if (slide.styles && Object.keys(slide.styles).length) settings.push("style: " + stylesText(slide.styles));
      if (slide.transition) settings.push("transition: " + slide.transition);
      if ((slide.builds || []).length) settings.push("build: " + buildsText(slide.builds));
      if (index === 0 && deck.theme && deck.theme !== "warm") settings.push("theme: " + deck.theme);
      if (index === 0 && deck.accent) settings.push("accent: " + deck.accent);
      var lines = [];
      if (body.indexOf("# ") === 0) {
        var cut = body.indexOf("\n");
        lines.push(cut < 0 ? body : body.slice(0, cut));
        body = cut < 0 ? "" : body.slice(cut + 1).trim();
      }
      if (settings.length) lines.push("<!-- " + settings.join("; ") + " -->");
      if (body) lines.push("", body);
      if (objects.length) lines.push("", objectsMarkdown(objects));
      if ((slide.notes || "").trim()) lines.push("", "Notes: " + slide.notes.trim());
      return lines.join("\n").trim();
    }).join("\n\n---\n\n") + "\n";
  }
  function toJSON(deck) {
    var out = { title: deck.title || "", theme: deck.theme || "warm" };
    if (deck.accent) out.accent = deck.accent;
    if (deck.system) out.system = deck.system;
    out.slides = deck.slides.map(function (slide) {
      var item = { layout: slide.layout };
      (LAYOUTS[slide.layout] || []).forEach(function (name) { if (text(slide, name)) item[name] = text(slide, name); });
      if (slide.layout === "image-text" && slide.image) { item.image = slide.image; item.image_alt = slide.image_alt || ""; }
      if ((slide.notes || "").trim()) item.notes = slide.notes.trim();
      if (slide.align && slide.align !== "left") item.align = slide.align;
      if (slide.size) item.size = slide.size;
      if (slide.fit === "cover" && slide.image) item.fit = "cover";
      if (slide.background) item.background = slide.background;
      if (slide.styles && Object.keys(slide.styles).length) item.styles = clone(slide.styles);
      if ((slide.objects || []).length) item.objects = objectsJSON(slide.objects);
      if (slide.transition) item.transition = slide.transition;
      if ((slide.builds || []).length) item.build = buildsText(slide.builds);
      return item;
    });
    return out;
  }

  // ----- a slide's markup (slides_layouts.py slide_html) ----------------------------------------------------------
  function element(doc, slide, index, options) {
    options = options || {};
    var section = doc.createElement("section");
    section.className = "slide";
    section.setAttribute("data-layout", slide.layout);
    section.setAttribute("data-align", slide.align || "left");
    section.setAttribute("data-size", String(slide.size | 0));
    section.setAttribute("data-fit", slide.fit === "cover" ? "cover" : "contain");
    if (TRANSITIONS[slide.transition]) section.setAttribute("data-transition", slide.transition);
    if (slide.background) {                         // slides_layouts.py background_attributes
      var ink = onColour(slide.background);
      section.setAttribute("data-bg", slide.background);
      section.setAttribute("style", "--sl-bg: " + slide.background + "; --sl-surface: " + slide.background + "; --sl-ink: " + ink +
                           "; --sl-ink-2: color-mix(in srgb, " + ink + " 78%, " + slide.background + ");" +
                           (ink === "#ffffff" ? SERIES_DARK : SERIES_LIGHT).map(function (tone, at) { return " --sl-c" + (at + 2) + ": " + tone + ";"; }).join(""));
    }
    section.setAttribute("aria-roledescription", "slide");
    var plainTitle = String(slide.md.title || "").replace(/[*_`~=+\\]/g, "").trim();
    section.setAttribute("aria-label", (index + 1) + ". " + (plainTitle || (options.slideLabel ? options.slideLabel(index + 1) : "Slide " + (index + 1))));
    var inner = doc.createElement("div");
    inner.className = "slide-inner";
    (LAYOUTS[slide.layout] || []).forEach(function (name) {
      var region = doc.createElement(name === "title" ? "h1" : "div");
      region.className = "sl-r sl-" + name;
      region.setAttribute("data-region", name);
      region.innerHTML = slide.html[name] || "";        // the engine's safe HTML, or what the user typed here
      var style = (slide.styles || {})[name];
      if (style && style.size) region.setAttribute("data-rsize", String(style.size));
      if (style && style.color) region.style.color = style.color;
      (slide.builds || []).forEach(function (item, at) {
        if (item.region !== name) return;
        region.setAttribute("data-build", item.effect);
        region.setAttribute("data-build-at", String(at + 1));
        if (item.each) region.setAttribute("data-build-each", "");
      });
      if (options.placeholder) region.setAttribute("data-ph", options.placeholder(name));
      if (options.editable) {
        region.setAttribute("contenteditable", "true");
        region.setAttribute("role", "textbox");
        if (!INLINE[name]) region.setAttribute("aria-multiline", "true");
        if (options.placeholder) region.setAttribute("aria-label", options.placeholder(name));
      }
      inner.appendChild(region);
    });
    if (slide.layout === "image-text") {
      var figure = doc.createElement("figure");
      figure.className = "sl-figure";
      figure.setAttribute("data-region", "image");
      if (slide.image) {
        var image = doc.createElement("img");
        image.setAttribute("src", slide.image);
        image.setAttribute("alt", slide.image_alt || "");
        figure.appendChild(image);
      } else if (options.placeholder) figure.setAttribute("data-ph", options.placeholder("image"));
      if (options.editable) { figure.setAttribute("tabindex", "0"); figure.setAttribute("role", "button"); }
      inner.appendChild(figure);
    }
    section.appendChild(inner);
    if ((slide.objects || []).length) {             // charts and shapes: the engine's markup kept, or drawn again by
      var layer = doc.createElement("div");         // assets/slides_objects.js (loaded with the editor's tools)
      var draw = root.CarlEgidSlideObjects;
      layer.className = "sl-objects";
      layer.innerHTML = slide.objects.map(function (item) { return item.html || (draw ? draw.html(item) : ""); }).join("");
      slide.objects.forEach(function (item, at) {
        var drawn = layer.children[at];
        if (drawn && EFFECTS[item.build]) drawn.setAttribute("data-build", item.build); else if (drawn) drawn.removeAttribute("data-build");
      });
      section.appendChild(layer);
    }
    var notes = doc.createElement("aside");
    notes.className = "notes";
    notes.innerHTML = slide.notesHtml || "";
    section.appendChild(notes);
    return section;
  }

  var api = { LAYOUTS: function () { return LAYOUTS; }, INLINE: function () { return INLINE; }, create: create,
              blank: blank, copy: copy, setLayout: setLayout, toMarkdown: toMarkdown, toJSON: toJSON,
              bodyMarkdown: bodyMarkdown, element: element, own: own, cleanStyles: cleanStyles, onColour: onColour,
              num: num, cleanBuilds: cleanBuilds, TRANSITIONS: TRANSITIONS, EFFECTS: EFFECTS };
  root.CarlEgidSlideModel = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis);
