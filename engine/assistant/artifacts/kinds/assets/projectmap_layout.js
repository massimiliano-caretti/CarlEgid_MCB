// The project map's layout (kinds/projectmap.py, used by assets/projectmap.js): the shown nodes (files, and folders
// folded into one node) in columns by their imports. A node that nobody imports is in the first column, what it
// imports to its right (the longest chain decides the column); an import that closes a cycle is a "back" edge,
// drawn below. In a column the nodes are ordered by the average place of their neighbours (a few sweeps both ways,
// fewer crossings), and a very tall column is split in several side by side.
//   CarlEgidProjectLayout.layout(nodes, edges) -> {pos: {id: {x, y, w, h, col}}, back: {"a>b": true}, box: [x, y, w, h]}
//     nodes  [{id, w, h}] in their reading order (folder, then name)
//     edges  [{from, to}] (no self edges)
(function (root) {
  "use strict";
  var GAP_X = 96, GAP_Y = 14, SUB_GAP = 28, MAX_COLUMN = 26, SWEEPS = 4;

  function layout(nodes, edges) {
    var count = nodes.length, at = {}, out = [], into = [], back = {};
    nodes.forEach(function (node, index) { at[node.id] = index; out.push([]); into.push([]); });
    edges.forEach(function (edge) {
      var a = at[edge.from], b = at[edge.to];
      if (a === undefined || b === undefined || a === b) return;
      out[a].push(b);
    });
    // cycles: an edge to a node still on the depth-first path closes one (iterative, deep projects are fine)
    var state = new Array(count).fill(0);
    for (var start = 0; start < count; start++) {
      if (state[start]) continue;
      var stack = [[start, 0]];
      state[start] = 1;
      while (stack.length) {
        var top = stack[stack.length - 1], node = top[0];
        if (top[1] < out[node].length) {
          var next = out[node][top[1]++];
          if (state[next] === 1) back[nodes[node].id + ">" + nodes[next].id] = true;
          else if (!state[next]) { state[next] = 1; stack.push([next, 0]); }
        } else { state[node] = 2; stack.pop(); }
      }
    }
    var forward = out.map(function (list, a) {
      return list.filter(function (b) { return !back[nodes[a].id + ">" + nodes[b].id]; });
    });
    forward.forEach(function (list, a) { list.forEach(function (b) { into[b].push(a); }); });
    // the column: the longest chain of importers above it (Kahn's order)
    var rank = new Array(count).fill(0), waiting = into.map(function (list) { return list.length; });
    var queue = [], head = 0;
    for (var i = 0; i < count; i++) if (!waiting[i]) queue.push(i);
    while (head < queue.length) {
      var a = queue[head++];
      forward[a].forEach(function (b) {
        rank[b] = Math.max(rank[b], rank[a] + 1);
        if (!--waiting[b]) queue.push(b);
      });
    }
    var columns = [];
    for (i = 0; i < count; i++) (columns[rank[i]] = columns[rank[i]] || []).push(i);
    columns = columns.filter(Boolean);
    var place = new Array(count).fill(0);
    function number() {
      columns.forEach(function (list) { list.forEach(function (node, index) { place[node] = index / Math.max(1, list.length - 1); }); });
    }
    function sweep(list, neighbours) {
      var keyed = list.map(function (node, index) {
        var near = neighbours[node];
        var key = near.length ? near.reduce(function (sum, other) { return sum + place[other]; }, 0) / near.length : -1;
        return { node: node, key: key < 0 ? index / Math.max(1, list.length - 1) : key, index: index };
      });
      keyed.sort(function (p, q) { return p.key - q.key || p.index - q.index; });
      return keyed.map(function (item) { return item.node; });
    }
    number();
    for (var round = 0; round < SWEEPS; round++) {
      var down = round % 2 === 0;
      var order = down ? columns.map(function (_, k) { return k; }) : columns.map(function (_, k) { return columns.length - 1 - k; });
      order.forEach(function (k) { columns[k] = sweep(columns[k], down ? into : forward); });
      number();
    }
    // coordinates: a tall column in several sub-columns, each column as wide as its widest node
    var pos = {}, x = 0, top = Infinity, bottom = -Infinity;
    columns.forEach(function (list, col) {
      var parts = Math.ceil(list.length / MAX_COLUMN), per = Math.ceil(list.length / parts);
      for (var part = 0; part < parts; part++) {
        var slice = list.slice(part * per, (part + 1) * per);
        var width = Math.max.apply(null, slice.map(function (node) { return nodes[node].w; }));
        var height = slice.reduce(function (sum, node) { return sum + nodes[node].h + GAP_Y; }, -GAP_Y);
        var y = -height / 2;
        slice.forEach(function (node) {
          var item = nodes[node];
          pos[item.id] = { x: x, y: y, w: item.w, h: item.h, col: col };
          top = Math.min(top, y); bottom = Math.max(bottom, y + item.h);
          y += item.h + GAP_Y;
        });
        x += width + (part < parts - 1 ? SUB_GAP : GAP_X);
      }
    });
    if (!count) return { pos: pos, back: back, box: [0, 0, 1, 1] };
    var margin = 40, extra = Object.keys(back).length ? 70 : 0;
    return { pos: pos, back: back, box: [-margin, top - margin, x - GAP_X + 2 * margin, bottom - top + 2 * margin + extra] };
  }

  root.CarlEgidProjectLayout = { layout: layout };
})(window);
