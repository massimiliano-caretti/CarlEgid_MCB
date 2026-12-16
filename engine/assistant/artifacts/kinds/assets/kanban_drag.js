// Dragging the board's cards with a mouse, a finger or a pen (kinds/kanban.py inlines it before kanban.js; the
// keyboard moves are in kanban.js). A mouse drags a card from anywhere on it, a finger or a pen from its grip (the
// rest of the card scrolls the page as usual). While a card moves, a copy follows the pointer, a line shows where it
// will land, and the board scrolls sideways near its edges. Escape or a cancelled pointer puts it back.
// CarlEgidBoardDrag.attach(board, {drop(id, columnIndex, index), busy()})   busy(): true while a card is edited
(function (root) {
  "use strict";
  var START = 6, EDGE = 48;

  function attach(board, options) {
    var pending = null, drag = null, dropped = false, marker = document.createElement("li");
    marker.className = "kb-drop";
    marker.setAttribute("aria-hidden", "true");

    function columns() { return Array.prototype.slice.call(board.querySelectorAll(".kb-col")); }

    function place(x, y) {
      var under = document.elementFromPoint(x, y);
      var column = under && under.closest ? under.closest(".kb-col") : null;
      if (!column || !board.contains(column)) return null;
      var list = column.querySelector(".kb-cards");
      var cards = Array.prototype.slice.call(list.querySelectorAll(".kb-card")).filter(function (node) {
        return node !== drag.card;
      });
      // the cards hidden by a filter or archived count in the column's order, not on screen: the card lands just
      // before the first shown card under the pointer
      var visible = cards.filter(function (node) { return !node.hidden; }), at = 0;
      visible.forEach(function (node) { var box = node.getBoundingClientRect(); if (box.top + box.height / 2 < y) at++; });
      var before = visible[at] || null, index = before ? cards.indexOf(before) : cards.length;
      return { column: columns().indexOf(column), list: list, index: index, before: before };
    }

    function begin(event) {
      var card = pending.card, box = card.getBoundingClientRect();
      drag = { card: card, id: card.getAttribute("data-id"), dx: pending.x - box.left, dy: pending.y - box.top,
               ghost: card.cloneNode(true), target: null, pointer: pending.pointer };
      drag.ghost.classList.add("kb-ghost");
      drag.ghost.removeAttribute("id");
      drag.ghost.removeAttribute("tabindex");
      drag.ghost.setAttribute("aria-hidden", "true");
      drag.ghost.style.width = box.width + "px";
      document.body.appendChild(drag.ghost);
      card.classList.add("kb-dragging");
      board.classList.add("kb-moving");
      pending = null;
      follow(event);
    }

    function follow(event) {
      drag.ghost.style.transform = "translate(" + (event.clientX - drag.dx) + "px," + (event.clientY - drag.dy) + "px) rotate(1.5deg)";
      var box = board.getBoundingClientRect();
      if (event.clientX < box.left + EDGE) board.scrollLeft -= 14;
      else if (event.clientX > box.right - EDGE) board.scrollLeft += 14;
      if (event.clientY < EDGE) root.scrollBy(0, -12);
      else if (event.clientY > root.innerHeight - EDGE) root.scrollBy(0, 12);
      var target = place(event.clientX, event.clientY);
      drag.target = target;
      if (!target) { if (marker.parentNode) marker.remove(); return; }
      target.list.insertBefore(marker, target.before);
    }

    function end(apply) {
      if (!drag) { pending = null; return; }
      var done = drag;
      drag = null;
      done.ghost.remove();
      if (marker.parentNode) marker.remove();
      done.card.classList.remove("kb-dragging");
      board.classList.remove("kb-moving");
      dropped = true;
      setTimeout(function () { dropped = false; }, 0);
      if (apply && done.target) options.drop(done.id, done.target.column, done.target.index);
    }

    board.addEventListener("pointerdown", function (event) {
      if (event.button !== 0 || drag || (options.busy && options.busy())) return;
      var card = event.target.closest && event.target.closest(".kb-card");
      if (!card || !board.contains(card)) return;
      var grip = event.target.closest(".kb-grip");
      if (!grip && (event.pointerType !== "mouse" || event.target.closest("button, textarea, input, a"))) return;
      pending = { card: card, x: event.clientX, y: event.clientY, pointer: event.pointerId };
      if (event.pointerType !== "mouse") event.preventDefault();
    });
    root.addEventListener("pointermove", function (event) {
      if (pending && event.pointerId === pending.pointer &&
          Math.abs(event.clientX - pending.x) + Math.abs(event.clientY - pending.y) > START) begin(event);
      else if (drag && event.pointerId === drag.pointer) { event.preventDefault(); follow(event); }
    }, { passive: false });
    root.addEventListener("pointerup", function (event) {
      if (drag && event.pointerId === drag.pointer) {
        var target = place(event.clientX, event.clientY);
        if (target) drag.target = target;
        end(true);
      } else pending = null;
    });
    root.addEventListener("pointercancel", function () { end(false); });
    root.addEventListener("keydown", function (event) { if (drag && event.key === "Escape") { event.preventDefault(); end(false); } }, true);
    // a click right after a drag must not open the card
    board.addEventListener("click", function (event) { if (dropped) { event.stopPropagation(); event.preventDefault(); } }, true);
    return { dragging: function () { return !!drag; } };
  }

  root.CarlEgidBoardDrag = { attach: attach };
})(window);
