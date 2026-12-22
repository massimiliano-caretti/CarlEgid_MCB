// The whiteboard kind, writing on the board (board.js hands it its state): a sticky note's or a text's own editor
// over it, a rectangle's or an ellipse's label (Excalidraw's: centred on the shape, wrapped to the room inside it,
// as tall as its lines; the drawn label hidden meanwhile; emptied, the label goes; the shape grows to a label taller
// than it). Escape or Ctrl+Enter ends it, as a click elsewhere does. Texts go in as textContent only.
//   CarlEgidBoardWrite.attach(api) -> {editText(item, fresh), isShape(item), fitLabel(item)}
(function (root) {
  "use strict";
  var Draw = root.CarlEgidBoardDraw;

  function attach(api) {
    // `fresh`: the item was just placed and is not in the history yet: left empty it goes away without a trace (no undo
    // step, no unsaved change); written, the board as it was before it joins the undo list
    function editText(item, fresh) {
      if (isShape(item)) return editLabel(item);
      var r = api.svg.getBoundingClientRect(), view = api.view(), area = document.createElement("textarea"), pad = item.type === "note" ? 14 : 0;
      area.className = "board-editor" + (item.type === "note" ? " on-note" : "");
      area.value = item.text || "";
      area.style.left = (r.left + root.scrollX + view.x + (item.x + pad) * view.z) + "px";
      area.style.top = (r.top + root.scrollY + view.y + (item.y + (pad ? 10 : 0)) * view.z) + "px";
      area.style.width = Math.max(120, (item.w - 2 * pad) * view.z) + "px";
      area.style.height = Math.max(item.size * 1.6 * view.z, (item.h - (pad ? 20 : 0)) * view.z) + "px";
      area.style.fontSize = item.size * view.z + "px";
      area.style.color = item.type === "note" ? "#2a2520" : item.color;
      writing(item, area, fresh);
    }
    function editLabel(item) {
      var r = api.svg.getBoundingClientRect(), view = api.view(), area = document.createElement("textarea"), room = Draw.labelRoom(item);
      var size = +item.size || Draw.LABEL_SIZE, shown = api.node(item.id) && api.node(item.id).querySelector(".shape-label");
      area.className = "board-editor on-shape";
      area.value = item.text || "";
      area.style.left = (r.left + root.scrollX + view.x + (room.cx - room.w / 2) * view.z) + "px";
      area.style.width = room.w * view.z + "px";
      area.style.fontSize = size * view.z + "px";
      function centre() {
        area.style.height = "0px";
        var tall = Math.max(area.scrollHeight, size * 1.25 * view.z);
        area.style.height = tall + "px";
        area.style.top = (r.top + root.scrollY + view.y + room.cy * view.z - tall / 2) + "px";
      }
      if (shown) shown.style.visibility = "hidden";
      area.addEventListener("input", centre);
      writing(item, area, false, size);
      centre();
    }
    function isShape(item) { return item.type === "rect" || item.type === "ellipse"; }
    function fitLabel(item) {                         // a shape as tall as its label at least; its arrows follow
      if (!isShape(item) || !item.text || Draw.labelHeight(item) <= item.h) return;
      item.h = Draw.labelHeight(item);
      api.attachedTo([item.id]).forEach(function (a) { Draw.attach(a, api.find); });
    }
    function writing(item, area, fresh, size) {
      document.body.appendChild(area);
      area.focus();
      area.select();
      var board = api.board(), before = JSON.stringify(fresh ? board.items.filter(function (i) { return i !== item; }) : board.items);
      function done() {
        area.remove();
        var text = area.value.slice(0, 5000);
        if (isShape(item)) {
          if (text.trim()) { item.text = text; item.size = size; fitLabel(item); } else { delete item.text; delete item.size; }
        } else if (!text.trim() && (item.type === "text" || fresh)) {
          board.items = board.items.filter(function (i) { return i !== item; });
          api.prune();
        } else {
          item.text = text;
          if (item.type === "note") item.h = Math.max(item.h, Draw.noteHeight(item));    // a note grows to its text
        }
        if (JSON.stringify(board.items) !== before) {
          api.remember(before);
          api.changed();
        } else { api.render(); api.buttons(); }
      }
      area.addEventListener("blur", done);
      area.addEventListener("keydown", function (event) {
        if (event.key === "Escape" || (event.key === "Enter" && (event.ctrlKey || event.metaKey))) { event.preventDefault(); area.blur(); }
        event.stopPropagation();
      });
    }

    return { editText: editText, isShape: isShape, fitLabel: fitLabel };
  }

  root.CarlEgidBoardWrite = { attach: attach };
})(window);
