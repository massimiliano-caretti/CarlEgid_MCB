// The quiz's matching and ordering questions (kinds/quiz.py adds this script, before assets/quiz.js, only to a quiz
// that has one). A matching: drag an answer onto an item, or choose it in the item's list (an answer goes to one item
// only). An ordering: drag the items (the grip on touch), or their buttons, or Alt + Up / Down on a focused item.
// quiz.js calls these through window.CarlEgidQuizParts.match / .order with its own api (state, paint, label, ...).
// It never builds markup from text: text goes in with textContent.
(function () {
  "use strict";
  function all(step, selector) { return Array.prototype.slice.call(step.querySelectorAll(selector)); }
  function picks(step) { return all(step, ".qz-pick"); }
  function items(step) { return all(step, ".qz-item"); }
  function arrangement(step) { return items(step).map(function (item) { return Number(item.dataset.i); }); }
  function placeItems(step, list) {
    var box = step.querySelector(".qz-items"), byIndex = {};
    items(step).forEach(function (item) { byIndex[item.dataset.i] = item; });
    list.forEach(function (i) { if (byIndex[i]) box.appendChild(byIndex[i]); });
  }
  function matched(step) { return picks(step).map(function (select) { return select.value === "" ? -1 : Number(select.value); }); }

  // ----- dragging (a mouse anywhere on the item or the answer, a finger on the grip or the answer) ---------------
  function drag(start, onMove, onDrop) {
    return function (event) {
      if (event.button > 0) return;
      var node = start(event);
      if (!node) return;
      event.preventDefault();
      var ghost = null, x0 = event.clientX, y0 = event.clientY, moved = false;
      function move(e) {
        if (!moved && Math.abs(e.clientX - x0) + Math.abs(e.clientY - y0) < 6) return;
        if (!moved) {
          moved = true;
          ghost = node.cloneNode(true);
          ghost.classList.add("qz-ghost");
          ghost.setAttribute("aria-hidden", "true");
          ghost.style.width = node.getBoundingClientRect().width + "px";
          document.body.appendChild(ghost);
          node.classList.add("qz-dragging");
        }
        ghost.style.left = (e.clientX + 8) + "px";
        ghost.style.top = (e.clientY + 8) + "px";
        if (onMove) onMove(node, e);
      }
      function up(e) {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        document.removeEventListener("pointercancel", up);
        if (ghost) ghost.remove();
        node.classList.remove("qz-dragging");
        if (moved && e.type === "pointerup") onDrop(node, e);
      }
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
      document.addEventListener("pointercancel", up);
    };
  }

  // ----- a matching ---------------------------------------------------------------------------------------------
  function tiles(step, mix) {
    var bank = step.querySelector(".qz-bank");
    if (!bank) return;
    var first = picks(step)[0];
    bank.textContent = "";
    mix.forEach(function (at) {
      var option = Array.prototype.filter.call(first.options, function (o) { return o.value === String(at); })[0];
      var tile = document.createElement("span");
      tile.className = "qz-tile";
      tile.dataset.v = String(at);
      tile.textContent = option ? option.textContent : "";
      bank.appendChild(tile);
    });
  }
  function setPair(step, index, row, value, api) {    // an answer goes to one item only: it leaves the one it was on
    var list = picks(step);
    if (value !== "") list.forEach(function (select, i) { if (i !== row && select.value === value) select.value = ""; });
    list[row].value = value;
    api.state.marks[index] = { pairs: matched(step) };
    api.paint(step, index);
    api.label();
  }
  var match = {
    setup: function (step, index, api) {
      picks(step).forEach(function (select, row) {
        select.addEventListener("change", function () { setPair(step, index, row, select.value, api); });
      });
      var bank = step.querySelector(".qz-bank");
      if (!bank) return;
      bank.addEventListener("pointerdown", drag(function (event) {
        var tile = event.target.closest && event.target.closest(".qz-tile");
        return tile && !api.answered(index) ? tile : null;
      }, null, function (tile, event) {
        var under = document.elementFromPoint(event.clientX, event.clientY);
        var pair = under && under.closest && under.closest(".qz-pair");
        if (pair && step.contains(pair)) setPair(step, index, Number(pair.dataset.i), tile.dataset.v, api);
      }));
    },
    arrange: function (step, index, api) {
      var mix = api.shuffled(picks(step).length, index);
      if (api.inPlace(mix)) mix.push(mix.shift());   // never the items' own order: that would give it away
      picks(step).forEach(function (select) {
        var options = Array.prototype.slice.call(select.options, 1);
        mix.forEach(function (at) { select.appendChild(options.filter(function (o) { return Number(o.value) === at; })[0]); });
      });
      tiles(step, mix);
    },
    chosen: function (step) { var m = matched(step); return m.indexOf(-1) < 0 ? m : []; },
    result: function (step, picked) { return { pairs: picked, ok: picked.every(function (v, i) { return v === i; }) }; },
    kept: function (step) { return { pairs: matched(step) }; },
    first: function (step) { return picks(step)[0]; },
    paint: function (step, mark, checked) {
      var given = mark && mark.pairs ? mark.pairs : [];
      var used = {};
      picks(step).forEach(function (select, row) {
        var value = given[row] === undefined || given[row] < 0 ? "" : String(given[row]);
        select.value = value;
        select.disabled = checked;
        if (value !== "") used[value] = true;
        var pair = select.parentNode;
        pair.classList.toggle("qz-right", checked && value === String(row));
        pair.classList.toggle("qz-wrong", checked && value !== String(row));
      });
      all(step, ".qz-tile").forEach(function (tile) {
        tile.classList.toggle("qz-used", !!used[tile.dataset.v]);
        tile.classList.toggle("qz-off", checked);
      });
    }
  };

  // ----- an ordering --------------------------------------------------------------------------------------------
  function moveItem(step, index, item, by, api) {
    if (api.answered(index)) return;
    var list = arrangement(step), at = list.indexOf(Number(item.dataset.i)), to = at + by;
    if (at < 0 || to < 0 || to >= list.length) return;
    list.splice(to, 0, list.splice(at, 1)[0]);
    placeItems(step, list);
    api.state.marks[index] = { order: list };
    api.paint(step, index);
    api.label();
  }
  var order = {
    setup: function (step, index, api) {
      step.querySelector(".qz-items").addEventListener("pointerdown", drag(function (event) {
        var item = event.target.closest && event.target.closest(".qz-item");
        if (!item || api.answered(index) || event.target.closest(".qz-move")) return null;
        return event.pointerType === "mouse" || event.target.closest(".qz-grip") ? item : null;
      }, function (item, event) {
        var list = items(step), at = list.indexOf(item);
        list.forEach(function (other, i) {
          if (other === item) return;
          var rect = other.getBoundingClientRect(), middle = rect.top + rect.height / 2;
          if ((i < at && event.clientY < middle) || (i > at && event.clientY > middle)) at = i;
        });
        var by = at - list.indexOf(item);
        if (by) moveItem(step, index, item, by, api);
      }, function (item) { item.focus({ preventScroll: true }); }));
      items(step).forEach(function (item) {
        item.querySelectorAll(".qz-move").forEach(function (button) {
          button.addEventListener("click", function () {
            moveItem(step, index, item, Number(button.dataset.by), api);
            (button.disabled ? item : button).focus({ preventScroll: true });
          });
        });
        item.addEventListener("keydown", function (event) {
          if (!event.altKey || (event.key !== "ArrowUp" && event.key !== "ArrowDown")) return;
          event.preventDefault();
          event.stopPropagation();
          moveItem(step, index, item, event.key === "ArrowUp" ? -1 : 1, api);
          item.focus({ preventScroll: true });
        });
      });
    },
    arrange: function (step, index, api) {
      var mark = api.state.marks[index];
      if (mark && mark.order) return;
      var mixed = api.shuffled(items(step).length, index);
      if (api.inPlace(mixed)) mixed.push(mixed.shift());
      placeItems(step, mixed);
    },
    chosen: arrangement,
    result: function (step, picked) { return { order: picked, ok: picked.every(function (v, i) { return v === i; }) }; },
    kept: function (step) { return { order: arrangement(step) }; },
    first: function (step) { return items(step)[0]; },
    paint: function (step, mark, checked) {
      if (mark && mark.order) placeItems(step, mark.order);
      var list = items(step);
      list.forEach(function (item, at) {
        item.classList.toggle("qz-right", checked && Number(item.dataset.i) === at);
        item.classList.toggle("qz-wrong", checked && Number(item.dataset.i) !== at);
        item.setAttribute("aria-disabled", String(checked));
        item.querySelectorAll(".qz-move").forEach(function (b) {
          b.disabled = checked || (b.dataset.by === "-1" ? at === 0 : at === list.length - 1);
        });
      });
    }
  };

  window.CarlEgidQuizParts = { match: match, order: order };
})();
