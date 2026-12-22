// The whiteboard kind, arranging the selection as in Excalidraw (board.js hands it its state; the Arrange panel, made
// here next to whiteboard.py's toolbar button, and keys):
//   align        left / centre / right / top / middle / bottom of the selection's box (Ctrl+Shift+arrows: left,
//                right, top, bottom); a group moves as one
//   distribute   horizontally / vertically: equal gaps between the units (three or more), the outer two stay
//   group        Ctrl+G: the selection becomes one group ("group" on each item: a click on one selects all of it, a
//                drag moves it as one); Ctrl+Shift+G ungroups
//   order        bring forward / send backward one step (Ctrl+] / Ctrl+[), to the front / the back (Ctrl+Shift+] / [)
// Each is one undo step; arrows attached to what moved follow it. The pure parts (node tests):
//   CarlEgidBoardArrange.units(items) / align(items, side) / distribute(items, axis) / forward(items, ids, step)
(function (root) {
  "use strict";
  var Draw = root.CarlEgidBoardDraw;
  var SIDES = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "top", ArrowDown: "bottom" };

  function boxOf(item) { return Draw.boxOf(item); }
  // the selection as units: a group's items together (in the order first met), every other item alone
  function units(items) {
    var out = [], byGroup = {};
    items.forEach(function (item) {
      if (item.group && byGroup[item.group]) { byGroup[item.group].items.push(item); return; }
      var unit = { items: [item] };
      if (item.group) byGroup[item.group] = unit;
      out.push(unit);
    });
    out.forEach(function (unit) { unit.box = Draw.union(unit.items.map(boxOf)); });
    return out;
  }
  function shift(item, dx, dy) {
    var r = function (v) { return Math.round(v * 10) / 10; };
    if (item.points) item.points = item.points.map(function (p) { return [r(p[0] + dx), r(p[1] + dy)]; });
    else { item.x = r(item.x + dx); item.y = r(item.y + dy); }
  }
  function moveUnit(unit, dx, dy) { if (dx || dy) unit.items.forEach(function (item) { shift(item, dx, dy); }); }
  // true when anything moved
  function align(items, side) {
    var list = units(items);
    if (list.length < 2) return false;
    var all = Draw.union(list.map(function (u) { return u.box; })), moved = false;
    list.forEach(function (unit) {
      var b = unit.box, dx = 0, dy = 0;
      if (side === "left") dx = all.x - b.x;
      else if (side === "right") dx = all.x + all.w - b.x - b.w;
      else if (side === "center") dx = all.x + all.w / 2 - b.x - b.w / 2;
      else if (side === "top") dy = all.y - b.y;
      else if (side === "bottom") dy = all.y + all.h - b.y - b.h;
      else if (side === "middle") dy = all.y + all.h / 2 - b.y - b.h / 2;
      moved = moved || Math.abs(dx) + Math.abs(dy) > 0.05;
      moveUnit(unit, dx, dy);
    });
    return moved;
  }
  function distribute(items, axis) {
    var list = units(items);
    if (list.length < 3) return false;
    var x = axis === "horizontal", start = x ? "x" : "y", size = x ? "w" : "h";
    list.sort(function (a, b) { return a.box[start] - b.box[start]; });
    var first = list[0].box, last = list[list.length - 1].box;
    var used = list.reduce(function (sum, unit) { return sum + unit.box[size]; }, 0);
    var gap = (last[start] + last[size] - first[start] - used) / (list.length - 1), at = first[start], moved = false;
    list.forEach(function (unit) {
      var by = at - unit.box[start];
      moved = moved || Math.abs(by) > 0.05;
      moveUnit(unit, x ? by : 0, x ? 0 : by);
      at += unit.box[size] + gap;
    });
    return moved;
  }
  // the list with the chosen ids one step up (step 1) or down (-1), or to the top / the bottom (Infinity / -Infinity)
  function forward(items, ids, step) {
    var set = {}, list = items.slice();
    ids.forEach(function (id) { set[id] = true; });
    if (Math.abs(step) === Infinity) {
      var picked = list.filter(function (i) { return set[i.id]; }), rest = list.filter(function (i) { return !set[i.id]; });
      return step > 0 ? rest.concat(picked) : picked.concat(rest);
    }
    if (step > 0) {
      for (var i = list.length - 2; i >= 0; i--) if (set[list[i].id] && !set[list[i + 1].id]) list.splice(i, 2, list[i + 1], list[i]);
    } else {
      for (var j = 1; j < list.length; j++) if (set[list[j].id] && !set[list[j - 1].id]) list.splice(j - 1, 2, list[j], list[j - 1]);
    }
    return list;
  }

  // the Arrange panel, made here (the page carries only its toolbar button): [heading, [[act, label, icon path,
  // keys]]]; the labels are the kind's (whiteboard.py LABELS), translated by api.t
  var PANEL = [
    ["Align", [["left", "Align left", "M4 3v18M8 7h10v4H8zM8 14h6v4H8z"],
               ["center", "Align centre", "M12 3v18M6 7h12v4H6zM9 14h6v4H9z"],
               ["right", "Align right", "M20 3v18M6 7h10v4H6zM10 14h6v4h-6z"],
               ["top", "Align top", "M3 4h18M7 8h4v10H7zM14 8h4v6h-4z"],
               ["middle", "Align middle", "M3 12h18M7 6h4v12H7zM14 9h4v6h-4z"],
               ["bottom", "Align bottom", "M3 20h18M7 6h4v10H7zM14 10h4v6h-4z"]]],
    ["Distribute", [["horizontal", "Distribute horizontally", "M4 4v16M20 4v16M10 8h4v8h-4z"],
                    ["vertical", "Distribute vertically", "M4 4h16M4 20h16M8 10h8v4H8z"]]],
    ["Group", [["group", "Group", "M4 4h4M16 4h4v4M20 16v4h-4M8 20H4v-4M4 8V4M8 8h5v5H8zM11 11h5v5h-5z", "Ctrl+G"],
               ["ungroup", "Ungroup", "M8 8h5v5H8zM11 11h5v5h-5zM4 4l3 3M20 20l-3-3", "Ctrl+Shift+G"]]],
    ["Order", [["forward", "Bring forward", "M9 9h11v11H9zM4 15V4h11M14.5 17v-5M12 14.5l2.5-2.5 2.5 2.5", "Ctrl+]"],
               ["backward", "Send backward", "M9 9h11v11H9zM4 15V4h11M14.5 12v5M12 14.5l2.5 2.5 2.5-2.5", "Ctrl+["],
               ["front", "Bring to front", "M8 8h12v12H8zM4 16V4h12", "Ctrl+Shift+]"],
               ["back", "Send to back", "M4 4h11v11H4zM9 20h11V9M7 7h5v5H7z", "Ctrl+Shift+["]]]
  ];
  function made(t) {
    var panel = document.createElement("div");
    panel.className = "board-pop board-arrange";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", t("Arrange"));
    panel.hidden = true;
    PANEL.forEach(function (section) {
      var heading = document.createElement("p"), row = document.createElement("div");
      heading.textContent = t(section[0]);
      row.className = "arrange-row";
      section[1].forEach(function (entry) {
        var button = document.createElement("button"), label = t(entry[1]);
        button.type = "button";
        button.setAttribute("data-arrange", entry[0]);
        button.setAttribute("aria-label", label);
        button.title = entry[3] ? label + " (" + entry[3] + ")" : label;
        button.innerHTML = '<svg class="ic" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"'
          + ' stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'
          + entry[2] + '"/></svg>';
        row.appendChild(button);
      });
      panel.appendChild(heading);
      panel.appendChild(row);
    });
    return panel;
  }

  function attach(api) {
    var opener = document.querySelector('[data-act="arrange"]'), panel = opener ? made(api.t) : null;
    if (panel) opener.closest(".board-bar").insertAdjacentElement("afterend", panel);
    var counter = 0;
    function picked() { return api.selected().map(api.find).filter(Boolean); }
    // one undo step for a change that does something; `moved`: arrows attached to them follow
    function change(apply, moved) {
      var items = picked();
      if (!items.length) return false;
      var before = JSON.stringify(api.board().items);
      apply(items);
      if (moved) api.settle(items.map(function (i) { return i.id; }));
      if (JSON.stringify(api.board().items) === before) return false;
      api.commit(before);
      api.changed();
      api.select(api.selected());
      return true;
    }
    function group() {
      var items = picked();
      if (items.length < 2) return;
      counter += 1;
      var id = "g" + counter + "-" + Date.now().toString(36);
      change(function (list) { list.forEach(function (item) { item.group = id; }); });
      api.say(api.t("Grouped"));
    }
    function ungroup() {
      if (change(function (list) { list.forEach(function (item) { delete item.group; }); })) api.say(api.t("Ungrouped"));
    }
    function order(step) {
      change(function () { var board = api.board(); board.items = forward(board.items, api.selected(), step); });
    }
    var ACTIONS = {
      left: function () { change(function (l) { align(l, "left"); }, true); },
      center: function () { change(function (l) { align(l, "center"); }, true); },
      right: function () { change(function (l) { align(l, "right"); }, true); },
      top: function () { change(function (l) { align(l, "top"); }, true); },
      middle: function () { change(function (l) { align(l, "middle"); }, true); },
      bottom: function () { change(function (l) { align(l, "bottom"); }, true); },
      horizontal: function () { change(function (l) { distribute(l, "horizontal"); }, true); },
      vertical: function () { change(function (l) { distribute(l, "vertical"); }, true); },
      group: group, ungroup: ungroup,
      forward: function () { order(1); }, backward: function () { order(-1); },
      front: function () { order(Infinity); }, back: function () { order(-Infinity); }
    };
    function update() {
      var items = picked(), count = units(items).length;
      if (opener) opener.disabled = !items.length;
      if (!panel) return;
      panel.querySelectorAll("[data-arrange]").forEach(function (button) {
        var act = button.getAttribute("data-arrange");
        button.disabled = act === "horizontal" || act === "vertical" ? count < 3
          : act === "group" ? count < 2 : act === "ungroup" ? !items.some(function (i) { return i.group; })
          : ["forward", "backward", "front", "back"].indexOf(act) >= 0 ? !items.length : count < 2;
      });
      if (!items.length && !panel.hidden) close();
    }
    function open() {
      api.closeOthers();
      var r = opener.getBoundingClientRect();
      panel.hidden = false;
      panel.style.top = (r.bottom + 6 + root.scrollY) + "px";
      panel.style.left = Math.max(8, Math.min(r.left, document.documentElement.clientWidth - panel.offsetWidth - 8)) + "px";
      opener.setAttribute("aria-expanded", "true");
      update();
      var first = panel.querySelector("button:not([disabled])");
      if (first) first.focus();
    }
    function close() {
      if (!panel || panel.hidden) return;
      panel.hidden = true;
      if (opener) opener.setAttribute("aria-expanded", "false");
    }
    if (opener) opener.addEventListener("click", function () { if (panel.hidden) open(); else close(); });
    if (panel) {
      panel.addEventListener("click", function (event) {
        var button = event.target.closest("[data-arrange]");
        if (button && !button.disabled) { ACTIONS[button.getAttribute("data-arrange")](); update(); }
      });
      document.addEventListener("pointerdown", function (event) {
        if (event.target.closest && !event.target.closest(".board-arrange, [data-act=arrange]")) close();
      });
    }
    function keydown(event) {
      var ctrl = event.ctrlKey || event.metaKey;
      if (event.key === "Escape" && panel && !panel.hidden) { close(); if (opener) opener.focus(); return true; }
      if (!ctrl || event.altKey) return false;
      var act = event.code === "KeyG" ? (event.shiftKey ? "ungroup" : "group")
        : event.code === "BracketRight" ? (event.shiftKey ? "front" : "forward")
        : event.code === "BracketLeft" ? (event.shiftKey ? "back" : "backward")
        : event.shiftKey && SIDES[event.key] ? SIDES[event.key] : "";
      if (!act) return false;
      event.preventDefault();
      ACTIONS[act]();
      update();
      return true;
    }
    // the ids a click on `id` selects: its whole group
    function members(id) {
      var item = api.find(id);
      if (!item || !item.group) return [id];
      return api.board().items.filter(function (i) { return i.group === item.group; }).map(function (i) { return i.id; });
    }
    function withGroups(ids) {
      var out = ids.slice();
      ids.forEach(function (id) { members(id).forEach(function (other) { if (out.indexOf(other) < 0) out.push(other); }); });
      return out;
    }
    return { update: update, close: close, keydown: keydown, members: members, withGroups: withGroups,
             run: function (act) { ACTIONS[act](); } };
  }

  var exported = { attach: attach, units: units, align: align, distribute: distribute, forward: forward };
  root.CarlEgidBoardArrange = exported;
  if (typeof module === "object" && module.exports) module.exports = exported;
})(typeof window !== "undefined" ? window : globalThis);
