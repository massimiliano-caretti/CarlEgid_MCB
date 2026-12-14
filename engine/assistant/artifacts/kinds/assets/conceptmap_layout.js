// The concept map's layout in the page: the twin of kinds/conceptmap_layout.py (same constants, same steps, same
// numbers; a test runs both). CarlEgidMapLayout.layout(root, mode, folded) -> {nodes, edges, box}; mode "radial" or
// "tree"; folded: {id: true} of the closed branches. Text is measured by the shared estimate (0.56 em a character,
// 1 em a wide one), so Python's first drawing and the page's agree.
(function (root) {
  "use strict";
  var FONT = 14, LINE = 19, MAX_W = 190, PAD_X = 14, PAD_Y = 9;
  var ROOT_FONT = 18, ROOT_LINE = 24, ROOT_MAX_W = 240, ROOT_PAD_X = 20, ROOT_PAD_Y = 14;
  var H_GAP = 64, V_GAP = 12, BRANCH_GAP = 26, MARGIN = 32, SEP = 16, MAX_PASSES = 40;

  function wide(char) {
    var code = char.codePointAt(0);
    return code >= 0x1100 && (code <= 0x115F || (code >= 0x2E80 && code <= 0xA4CF) || (code >= 0xAC00 && code <= 0xD7A3)
      || (code >= 0xF900 && code <= 0xFAFF) || (code >= 0xFF00 && code <= 0xFF60));
  }
  function width(text, font) {
    var total = 0;
    Array.from(text).forEach(function (char) { total += wide(char) ? font : font * 0.56; });
    return total;
  }
  function wrap(text, limit, font) {
    var lines = [], line = "";
    text.split(" ").forEach(function (word) {
      if (!word) return;
      var candidate = line ? line + " " + word : word;
      if (width(candidate, font) <= limit) { line = candidate; return; }
      if (line) { lines.push(line); line = ""; }
      var chars = Array.from(word);
      while (width(chars.join(""), font) > limit && chars.length > 1) {
        var cut = 1;
        while (cut < chars.length && width(chars.slice(0, cut + 1).join(""), font) <= limit) cut += 1;
        lines.push(chars.slice(0, cut).join(""));
        chars = chars.slice(cut);
      }
      line = chars.join("");
    });
    if (line) lines.push(line);
    return lines.length ? lines : [""];
  }
  function r1(value) { return Math.floor(value * 10 + 0.5) / 10; }
  function count(node) { return 1 + node.children.reduce(function (sum, child) { return sum + count(child); }, 0); }

  function measure(node, depth) {
    var top = depth === 0, font = top ? ROOT_FONT : FONT;
    var lines = wrap(node.text, top ? ROOT_MAX_W : MAX_W, font);
    var longest = Math.max.apply(null, lines.map(function (line) { return width(line, font); }));
    return { w: Math.max(48, longest + 2 * (top ? ROOT_PAD_X : PAD_X)),
             h: lines.length * (top ? ROOT_LINE : LINE) + 2 * (top ? ROOT_PAD_Y : PAD_Y), lines: lines, font: font };
  }

  function flatten(tree, folded) {
    var out = [];
    function walk(node, id, parent, depth, branch) {
      var m = measure(node, depth);
      var item = { id: id, parent: parent, depth: depth, branch: branch, kids: node.children.length, hidden: 0,
                   children: [], w: m.w, h: m.h, lines: m.lines, font: m.font };
      out.push(item);
      if (folded[id]) {
        item.hidden = node.children.reduce(function (sum, child) { return sum + count(child); }, 0);
        return item;
      }
      node.children.forEach(function (child, index) {
        item.children.push(walk(child, id + "." + index, id, depth + 1, depth === 0 ? index : branch));
      });
      return item;
    }
    walk(tree, "0", null, 0, -1);
    return out;
  }

  function tree(nodes) {
    var columns = {}, deepest = 0;
    nodes.forEach(function (item) {
      columns[item.depth] = Math.max(columns[item.depth] || 0, item.w);
      deepest = Math.max(deepest, item.depth);
    });
    var left = [0];
    for (var depth = 1; depth <= deepest; depth++) left.push(left[left.length - 1] + columns[depth - 1] + H_GAP);
    var extent = {};
    function gapOf(item) { return item.depth === 0 ? BRANCH_GAP : V_GAP; }
    function size(item) {
      var inner = item.children.reduce(function (sum, child) { return sum + size(child); }, 0)
        + gapOf(item) * Math.max(0, item.children.length - 1);
      extent[item.id] = Math.max(item.h, inner);
      return extent[item.id];
    }
    function place(item, top) {
      item.x = left[item.depth] + item.w / 2;
      item.y = top + extent[item.id] / 2;
      var inner = item.children.reduce(function (sum, child) { return sum + extent[child.id]; }, 0)
        + gapOf(item) * Math.max(0, item.children.length - 1);
      var cursor = top + (extent[item.id] - inner) / 2;
      item.children.forEach(function (child) { place(child, cursor); cursor += extent[child.id] + gapOf(item); });
    }
    size(nodes[0]);
    place(nodes[0], 0);
  }

  function leaves(item) {
    return item.children.length ? item.children.reduce(function (sum, child) { return sum + leaves(child); }, 0) : 1;
  }

  function ringNeed(ring, radius) {
    if (ring.length < 2) return radius;
    var ordered = ring.slice().sort(function (a, b) { return a.angle - b.angle; });
    var need = radius;
    ordered.forEach(function (item, index) {
      var other = ordered[(index + 1) % ordered.length];
      if (other === item) return;
      var dx = Math.abs(Math.cos(item.angle) - Math.cos(other.angle));
      var dy = Math.abs(Math.sin(item.angle) - Math.sin(other.angle));
      var byX = dx > 1e-9 ? ((item.w + other.w) / 2 + SEP) / dx : Infinity;
      var byY = dy > 1e-9 ? ((item.h + other.h) / 2 + SEP) / dy : Infinity;
      need = Math.max(need, Math.min(byX, byY));
    });
    return need;
  }

  function overlaps(nodes, gap) {
    var ordered = nodes.slice().sort(function (a, b) { return (a.x - a.w / 2) - (b.x - b.w / 2); });
    var found = [];
    ordered.forEach(function (item, index) {
      var right = item.x + item.w / 2 + gap;
      for (var j = index + 1; j < ordered.length; j++) {
        var other = ordered[j];
        if (other.x - other.w / 2 >= right) break;
        if (Math.abs(item.y - other.y) < (item.h + other.h) / 2 + gap) found.push([item, other]);
      }
    });
    return found;
  }

  function radial(nodes) {
    var top = nodes[0], total = leaves(top);
    function spread(item, start, span) {
      item.angle = start + span / 2;
      var cursor = start;
      item.children.forEach(function (child) {
        var share = span * leaves(child) / leaves(item);
        spread(child, cursor, share);
        cursor += share;
      });
    }
    var first = top.children.length ? top.children[0] : top;
    spread(top, -Math.PI / 2 - Math.PI * leaves(first) / total, 2 * Math.PI);
    var deepest = Math.max.apply(null, nodes.map(function (item) { return item.depth; }));
    var widest = [], tallest = [], radius = [0], depth;
    for (depth = 0; depth <= deepest; depth++) {
      var at = nodes.filter(function (item) { return item.depth === depth; });
      widest.push(Math.max.apply(null, at.map(function (item) { return item.w; })));
      tallest.push(Math.max.apply(null, at.map(function (item) { return item.h; })));
    }
    for (depth = 1; depth <= deepest; depth++) {
      var gap = Math.hypot((widest[depth - 1] + widest[depth]) / 2 + SEP, (tallest[depth - 1] + tallest[depth]) / 2 + SEP);
      var ring = nodes.filter(function (item) { return item.depth === depth; });   // eslint-disable-line no-loop-func
      radius.push(ringNeed(ring, radius[radius.length - 1] + gap));
    }
    function put() {
      nodes.forEach(function (item) {
        item.x = radius[item.depth] * Math.cos(item.angle);
        item.y = radius[item.depth] * Math.sin(item.angle);
      });
    }
    put();
    for (var pass = 0; pass < MAX_PASSES; pass++) {
      var clash = overlaps(nodes, SEP / 2);
      if (!clash.length) break;
      var worst = Math.max.apply(null, clash.map(function (pair) { return Math.max(pair[0].depth, pair[1].depth); }));
      var grow = radius[worst] * 0.08 + 8;
      for (var outer = worst; outer <= deepest; outer++) radius[outer] += grow;
      put();
    }
  }

  function fmt(value) { return value === 0 ? "0" : String(value); }

  function edge(parent, child, mode) {
    var points;
    if (mode === "tree") {
      var x1 = parent.x + parent.w / 2, y1 = parent.y, x2 = child.x - child.w / 2, y2 = child.y, mid = (x1 + x2) / 2;
      points = [x1, y1, mid, y1, mid, y2, x2, y2];
    } else {
      var rp = Math.hypot(parent.x, parent.y), rc = Math.hypot(child.x, child.y), middle = (rp + rc) / 2;
      var angleP = parent.depth ? parent.angle : child.angle;
      points = [parent.x, parent.y, middle * Math.cos(angleP), middle * Math.sin(angleP),
                middle * Math.cos(child.angle), middle * Math.sin(child.angle), child.x, child.y];
    }
    var p = points.map(function (value) { return fmt(r1(value)); });
    return "M" + p[0] + " " + p[1] + "C" + p[2] + " " + p[3] + " " + p[4] + " " + p[5] + " " + p[6] + " " + p[7];
  }

  function layout(rootNode, mode, folded) {
    var nodes = flatten(rootNode, folded || {});
    if (mode === "radial") radial(nodes); else tree(nodes);
    var byId = {};
    nodes.forEach(function (item) { byId[item.id] = item; });
    var edges = nodes.filter(function (item) { return item.parent !== null; }).map(function (item) {
      return { from: item.parent, to: item.id, branch: item.branch, depth: item.depth, d: edge(byId[item.parent], item, mode) };
    });
    var left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
    nodes.forEach(function (item) {
      left = Math.min(left, item.x - item.w / 2); top = Math.min(top, item.y - item.h / 2);
      right = Math.max(right, item.x + item.w / 2); bottom = Math.max(bottom, item.y + item.h / 2);
    });
    left -= MARGIN; top -= MARGIN; right += MARGIN; bottom += MARGIN;
    var placed = nodes.map(function (item) {
      return { id: item.id, parent: item.parent, depth: item.depth, branch: item.branch, kids: item.kids,
               hidden: item.hidden, w: r1(item.w), h: r1(item.h), lines: item.lines, font: item.font,
               x: r1(item.x), y: r1(item.y) };
    });
    return { nodes: placed, edges: edges, box: [r1(left), r1(top), r1(right - left), r1(bottom - top)] };
  }

  root.CarlEgidMapLayout = { layout: layout, wrap: wrap, width: width };
})(typeof window !== "undefined" ? window : this);
