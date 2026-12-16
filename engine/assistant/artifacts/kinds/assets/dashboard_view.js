// The dashboard kind, the view around the charts (after dashboard.js):
//  - tooltips that work with a mouse, a finger and the keyboard: a mark's text (its <title>, moved into data-tip so
//    the browser does not show a second one) in a floating label; a tap shows it until the next tap; a chart takes
//    the focus (Tab) and the arrows go from mark to mark, Escape hides the label, Enter or Space filters the other
//    charts by the mark's category (dashboard.js, cross-filtering); the label is read aloud (polite);
//  - the grid without holes: dense packing (dashboard.css) and the last card of the last row stretched over the
//    columns left empty.
(function () {
  "use strict";
  var main = document.querySelector("main.dashboard");
  if (!main) return;
  var tip = document.createElement("div"), current = null, pinned = false;
  tip.className = "dash-tip";
  tip.setAttribute("role", "status");
  tip.setAttribute("aria-live", "polite");
  tip.hidden = true;
  document.body.appendChild(tip);

  function marks(svg) {
    Array.prototype.forEach.call(svg.querySelectorAll("title"), function (title) {
      var mark = title.parentNode;
      if (mark === svg) return;
      mark.setAttribute("data-tip", title.textContent);
      title.remove();
    });
    return Array.prototype.slice.call(svg.querySelectorAll("[data-tip]"));
  }
  function place(x, y) {
    var room = document.documentElement.clientWidth, w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.max(6, Math.min(room - w - 6, x - w / 2)) + "px";
    tip.style.top = (y - h - 12 < 6 ? y + 16 : y - h - 12) + "px";
  }
  function show(mark, x, y) {
    if (current && current !== mark) current.classList.remove("is-tip");
    current = mark;
    mark.classList.add("is-tip");
    tip.textContent = mark.getAttribute("data-tip");
    tip.hidden = false;
    if (x === undefined) { var r = mark.getBoundingClientRect(); x = r.left + r.width / 2; y = r.top; }
    place(x, y);
  }
  function hide() {
    if (current) current.classList.remove("is-tip");
    current = null;
    pinned = false;
    tip.hidden = true;
  }
  function markAt(target) {
    var svg = target.closest && target.closest(".chart-svg");
    if (!svg) return null;
    marks(svg);
    return target.closest("[data-tip]");
  }
  main.addEventListener("pointermove", function (event) {
    if (event.pointerType !== "mouse" || pinned) return;
    var mark = markAt(event.target);
    if (mark) show(mark, event.clientX, event.clientY); else if (current) hide();
  });
  main.addEventListener("pointerleave", function () { if (!pinned) hide(); });
  var finger = false;
  document.addEventListener("carlegid-dashboard-picked", function (event) {      // a click filtered: the chart was
    var mark = event.detail && event.detail.mark;                               // drawn again, its label follows
    if (!mark) { hide(); return; }
    marks(mark.ownerSVGElement);
    show(mark);
    pinned = finger;
  });
  document.addEventListener("pointerdown", function (event) {
    finger = event.pointerType !== "mouse";
    var mark = markAt(event.target);
    if (mark && event.pointerType !== "mouse") { pinned = true; show(mark, event.clientX, event.clientY); }
    else if (pinned && !mark) hide();
  });
  main.addEventListener("keydown", function (event) {
    var svg = event.target.classList && event.target.classList.contains("chart-svg") ? event.target : null;
    if (!svg) return;
    var all = marks(svg), at = all.indexOf(current), step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step && all.length) {
      event.preventDefault();
      show(all[at < 0 ? (step > 0 ? 0 : all.length - 1) : (at + step + all.length) % all.length]);
    } else if (event.key === "Home" && all.length) { event.preventDefault(); show(all[0]); }
    else if (event.key === "End" && all.length) { event.preventDefault(); show(all[all.length - 1]); }
    else if (event.key === "Escape" && current) { event.preventDefault(); hide(); }
    else if ((event.key === "Enter" || event.key === " ") && current && current.hasAttribute("data-x") && board()) {
      event.preventDefault();                                // the cross-filter of the mark shown (dashboard.js)
      var again = board().pick(current);
      hide();
      if (again) { marks(again.ownerSVGElement); show(again); }
    }
  });
  function board() { return window.CarlEgidDashboard && window.CarlEgidDashboard.pick ? window.CarlEgidDashboard : null; }
  main.addEventListener("focusout", function (event) {
    if (event.target.classList && event.target.classList.contains("chart-svg") && current && event.target.contains(current)) hide();
  });
  window.addEventListener("scroll", function () { if (current && !pinned) hide(); }, { passive: true });

  // ----- the grid without holes -------------------------------------------------------------------------------
  var grid = main.querySelector(".grid");
  function fill() {
    if (!grid) return;
    var cards = Array.prototype.filter.call(grid.children, function (node) { return node.classList.contains("card"); });
    cards.forEach(function (card) { card.style.gridColumn = ""; });
    var columns = getComputedStyle(grid).gridTemplateColumns.split(" ").filter(Boolean).length;
    if (columns < 2 || !cards.length) return;
    var bottom = Math.max.apply(null, cards.map(function (card) { return card.offsetTop; }));
    var last = cards.filter(function (card) { return card.offsetTop === bottom; });
    var used = last.reduce(function (sum, card) { return sum + (card.classList.contains("wide") ? columns : 1); }, 0);
    var tail = last.reduce(function (right, card) { return card.offsetLeft > right.offsetLeft ? card : right; }, last[0]);
    if (used < columns && !tail.classList.contains("wide")) tail.style.gridColumn = "span " + (columns - used + 1);
  }
  fill();
  if (typeof ResizeObserver === "function" && grid) {
    var width = grid.clientWidth;
    new ResizeObserver(function () { if (grid.clientWidth !== width) { width = grid.clientWidth; fill(); } }).observe(grid);
  }
})();
