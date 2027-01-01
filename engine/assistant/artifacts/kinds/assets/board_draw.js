// The whiteboard kind, drawing and geometry (used by board.js and board_tools.js): an item as SVG nodes, its box,
// the union of boxes, and the ends of an arrow or a line attached to shapes ("from" / "to": the id of the shape an end
// is attached to; the end sits on the shape's outline, on the way to the other end, and follows the shape).
//
//   CarlEgidBoardDraw.el(name, attrs)     an SVG element
//   .draw(item)                           the item's <g data-id>
//   .boxOf(item) / .union(boxes)          {x, y, w, h}
//   .bindable(item)                       a shape an arrow can be attached to
//   .topAt(items, x, y, skip)             the topmost bindable item under (x, y) (not `skip`)
//   .attach(arrow, find)                  the arrow's attached ends placed again on their shapes (in place)
//   .noteLines(item) / .noteHeight(item)  a sticky note's text in lines of its width, the height they need
//   .labelLines(item) / .labelHeight(item) a rectangle's or an ellipse's label ("text") in lines of the room inside it
//                                         (an ellipse: its inscribed rectangle), the shape's height they need
//   .labelRoom(item)                      {cx, cy, w}: the label's centre and width
(function (root) {
  "use strict";
  var NS = "http://www.w3.org/2000/svg", INK = "#2a2520", GAP = 6, LABEL_PAD = 10, LABEL_SIZE = 20, INSCRIBED = Math.SQRT1_2;

  function el(name, attrs) {
    var node = document.createElementNS(NS, name);
    Object.keys(attrs).forEach(function (k) { node.setAttribute(k, String(attrs[k])); });
    return node;
  }
  function boxOf(item) {
    if (item.points) {
      var x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
      for (var i = 0; i < item.points.length; i++) {
        var p = item.points[i];
        if (p[0] < x1) x1 = p[0];
        if (p[0] > x2) x2 = p[0];
        if (p[1] < y1) y1 = p[1];
        if (p[1] > y2) y2 = p[1];
      }
      return { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
    }
    return { x: item.x, y: item.y, w: item.w, h: item.h };
  }
  function union(boxes) {
    var x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    boxes.forEach(function (b) { x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y); x2 = Math.max(x2, b.x + b.w); y2 = Math.max(y2, b.y + b.h); });
    return { x: x1, y: y1, w: x2 - x1, h: y2 - y1 };
  }

  // a note's text in lines that fit its width (an SVG text never wraps by itself): words carried whole, a word
  // longer than a line cut; the same rule as board_text.note_lines (the exports)
  function noteLines(item) { return wrapLines(item.text, (+item.w || 200) - 28, +item.size || 18); }
  function wrapLines(text, width, size) {
    var per = Math.max(4, Math.floor(width / (size * 0.56))), lines = [];
    String(text || "").split("\n").forEach(function (raw) {
      var line = "";
      raw.split(" ").forEach(function (word) {
        while (word.length > per) {
          if (line) { lines.push(line); line = ""; }
          lines.push(word.slice(0, per));
          word = word.slice(per);
        }
        if (line && line.length + 1 + word.length > per) { lines.push(line); line = word; }
        else line = line ? line + " " + word : word;
      });
      lines.push(line);
    });
    return lines;
  }
  function noteHeight(item) {
    var size = +item.size || 18;
    return Math.round((22 + size * (1.3 + 1.25 * (noteLines(item).length - 1))) * 10) / 10;
  }
  // a shape's label, centred in it as in Excalidraw: the same rule as board_text.label_lines (the exports); in the ink
  // (the theme's in the page), which reads on every fill and stroke colour in both themes
  function labelRoom(item) {
    var round = item.type === "ellipse" ? INSCRIBED : 1;
    return { cx: item.x + item.w / 2, cy: item.y + item.h / 2, w: Math.max(8, item.w * round - 2 * LABEL_PAD) };
  }
  function labelLines(item) { return wrapLines(item.text, labelRoom(item).w, +item.size || LABEL_SIZE); }
  function labelHeight(item) {
    var size = +item.size || LABEL_SIZE, tall = size * 1.25 * labelLines(item).length + 2 * LABEL_PAD;
    return Math.round((item.type === "ellipse" ? tall / INSCRIBED : tall) * 10) / 10;
  }
  function labelNode(item) {
    var size = +item.size || LABEL_SIZE, lines = labelLines(item), room = labelRoom(item);
    var first = room.cy - size * 1.25 * lines.length / 2 + size * 0.625 + size * 0.35;   // the first baseline
    var text = el("text", { x: room.cx, y: Math.round(first * 10) / 10, "font-size": size, fill: INK,
                            "text-anchor": "middle", "class": "board-text shape-label" });
    lines.forEach(function (line, i) {
      var span = el("tspan", { x: room.cx, dy: i ? "1.25em" : 0 });
      span.textContent = line || "\u200b";
      text.appendChild(span);
    });
    return text;
  }
  function textNode(item, x, y, colour, onNote) {
    var text = el("text", { x: x, y: y + item.size, "font-size": item.size, fill: colour, "class": "board-text" + (onNote ? " on-note" : "") });
    (onNote ? noteLines(item) : String(item.text || "").split("\n")).forEach(function (line, i) {
      var span = el("tspan", { x: x, dy: i ? "1.25em" : 0 });
      span.textContent = line || "​";
      text.appendChild(span);
    });
    return text;
  }
  function draw(item) {
    var g = el("g", { "data-id": item.id }), common = { stroke: item.color, "stroke-width": item.width, "stroke-linecap": "round", "stroke-linejoin": "round", fill: "none" };
    if (item.type === "pen") {
      var d = "M" + item.points.map(function (p) { return p[0] + " " + p[1]; }).join(" L");
      if (item.points.length === 1) d += " l0.01 0";
      g.appendChild(el("path", Object.assign({ d: d }, common)));
      g.appendChild(el("path", { d: d, "class": "hit", "stroke-width": Math.max(12, item.width + 8) }));
    } else if (item.type === "line" || item.type === "arrow") {
      var a = item.points[0], b = item.points[1];
      g.appendChild(el("line", Object.assign({ x1: a[0], y1: a[1], x2: b[0], y2: b[1] }, common)));
      if (item.type === "arrow") {
        var angle = Math.atan2(b[1] - a[1], b[0] - a[0]), head = Math.max(10, item.width * 4);
        var w1 = [b[0] - head * Math.cos(angle + 0.45), b[1] - head * Math.sin(angle + 0.45)];
        var w2 = [b[0] - head * Math.cos(angle - 0.45), b[1] - head * Math.sin(angle - 0.45)];
        g.appendChild(el("path", Object.assign({ d: "M" + w1.join(" ") + " L" + b.join(" ") + " L" + w2.join(" ") }, common)));
      }
      g.appendChild(el("line", { x1: a[0], y1: a[1], x2: b[0], y2: b[1], "class": "hit", "stroke-width": Math.max(14, item.width + 10) }));
    } else if (item.type === "rect" || item.type === "ellipse") {
      var shape = item.type === "rect"
        ? el("rect", Object.assign({ x: item.x, y: item.y, width: item.w, height: item.h, rx: 6 }, common, { fill: item.fill || "none" }))
        : el("ellipse", Object.assign({ cx: item.x + item.w / 2, cy: item.y + item.h / 2, rx: item.w / 2, ry: item.h / 2 }, common, { fill: item.fill || "none" }));
      if (!item.fill || item.fill === "none") shape.setAttribute("pointer-events", "visibleStroke");
      g.appendChild(shape);
      if (item.text) g.appendChild(labelNode(item));
    } else if (item.type === "note") {
      g.appendChild(el("rect", { x: item.x, y: item.y, width: item.w, height: item.h, rx: 4, fill: item.color, "class": "note-paper" }));
      g.appendChild(textNode(item, item.x + 14, item.y + 10, "#2a2520", true));
    } else if (item.type === "image") {
      g.appendChild(el("rect", { x: item.x, y: item.y, width: item.w, height: item.h, "class": "image-frame" }));
      var picture = el("image", { x: item.x, y: item.y, width: item.w, height: item.h, preserveAspectRatio: "none" });
      picture.setAttribute("href", window.CarlEgidAssets.shown(item.src));
      g.appendChild(picture);
    } else {
      g.appendChild(el("rect", { x: item.x, y: item.y, width: item.w, height: item.h, fill: "transparent", "class": "hit-box" }));
      g.appendChild(textNode(item, item.x, item.y, item.color));
    }
    return g;
  }

  // ----- attached arrows -------------------------------------------------------------------------------------------
  function bindable(item) {
    return Boolean(item) && ["rect", "ellipse", "note", "text", "image"].indexOf(item.type) >= 0;
  }
  function topAt(items, x, y, skip) {
    for (var i = items.length - 1; i >= 0; i--) {
      var it = items[i];
      if (it.id !== skip && bindable(it) && x >= it.x - GAP && x <= it.x + it.w + GAP && y >= it.y - GAP && y <= it.y + it.h + GAP) return it;
    }
    return null;
  }
  // the point where the way from the shape's centre toward (tx, ty) leaves its outline, GAP further out
  function edge(shape, tx, ty) {
    var cx = shape.x + shape.w / 2, cy = shape.y + shape.h / 2, dx = tx - cx, dy = ty - cy;
    var length = Math.hypot(dx, dy);
    if (length < 0.001) return [round(cx), round(shape.y - GAP)];
    var ux = dx / length, uy = dy / length, reach;
    if (shape.type === "ellipse") {
      var a = shape.w / 2, b = shape.h / 2;
      reach = 1 / Math.sqrt((ux * ux) / (a * a || 1) + (uy * uy) / (b * b || 1));
    } else {
      reach = Math.min(ux ? (shape.w / 2) / Math.abs(ux) : Infinity, uy ? (shape.h / 2) / Math.abs(uy) : Infinity);
    }
    reach = Math.min(reach + GAP, length);
    return [round(cx + ux * reach), round(cy + uy * reach)];
  }
  function centre(shape) { return [shape.x + shape.w / 2, shape.y + shape.h / 2]; }
  function attach(arrow, find) {
    if (!arrow.points || arrow.points.length !== 2) return;
    var from = arrow.from ? find(arrow.from) : null, to = arrow.to ? find(arrow.to) : null;
    if (arrow.from && !bindable(from)) { delete arrow.from; from = null; }
    if (arrow.to && !bindable(to)) { delete arrow.to; to = null; }
    if (!from && !to) return;
    var a = arrow.points[0], b = arrow.points[1];
    var aimA = to ? centre(to) : b, aimB = from ? centre(from) : a;
    if (from) arrow.points[0] = edge(from, aimA[0], aimA[1]);
    if (to) arrow.points[1] = edge(to, aimB[0], aimB[1]);
  }
  function round(v) { return Math.round(v * 10) / 10; }

  root.CarlEgidBoardDraw = { el: el, draw: draw, boxOf: boxOf, union: union, bindable: bindable, topAt: topAt, attach: attach,
                             noteLines: noteLines, noteHeight: noteHeight, labelLines: labelLines,
                             labelHeight: labelHeight, labelRoom: labelRoom, LABEL_SIZE: LABEL_SIZE };
})(window);
