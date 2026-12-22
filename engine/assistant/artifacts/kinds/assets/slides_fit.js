// The slides kind, text that fits its slide (as "shrink text on overflow" does in a slide editor): a slide whose
// text is taller than the slide gets a smaller type, --sl-fit on its <section> (0.5-1; the slide's font size is
// multiplied by it), so no line is ever cut at the slide's edge. Everything on a slide is sized in container units,
// so the factor holds at any size: it is measured once on a copy at a fixed width (a hidden slide too: the deck of
// a page, a slide not yet shown) and carried by every copy of the section (thumbnails, the presentation, the
// presenter's window, print, the exports' pictures). A slide is measured again when it is added to the page, when
// its text is edited and before printing.
//   CarlEgidSlideFit.fit(section)   the factor measured and set (1: the property removed); returns it
//   CarlEgidSlideFit.all()          every slide of the page
(function (root) {
  "use strict";
  if (typeof document === "undefined") return;
  var WIDTH = 960, LOWEST = 0.5, STEPS = 7;
  var box = null, known = new Map();

  function measureBox(near) {
    if (!box) {
      box = document.createElement("div");
      box.setAttribute("aria-hidden", "true");
      box.style.cssText = "position:absolute;left:-20000px;top:0;width:" + WIDTH + "px;visibility:hidden;pointer-events:none;";
    }
    var host = (near && near.closest && near.closest(".sl-root")) || document.body;
    if (box.parentNode !== host) host.appendChild(box);
    return box;
  }
  // how much taller the text is than the room it has (<= 1: it fits)
  function overflow(copy) {
    var inner = copy.querySelector(".slide-inner");
    if (!inner) return 1;
    var style = getComputedStyle(inner);
    var room = inner.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    var top = Infinity, bottom = -Infinity;
    Array.prototype.forEach.call(inner.children, function (child) {
      var r = child.getBoundingClientRect();
      if (!r.height || !child.offsetHeight) return;
      var m = getComputedStyle(child), zoom = r.height / child.offsetHeight;    // a text box's own size is a zoom
      top = Math.min(top, r.top - parseFloat(m.marginTop || 0) * zoom);
      // a region squeezed by the grid lets its text run out of it: its scroll height is the text's
      bottom = Math.max(bottom, r.top + Math.max(child.offsetHeight, child.scrollHeight) * zoom
                                + parseFloat(m.marginBottom || 0) * zoom);
    });
    return room > 0 && bottom > top ? (bottom - top) / room : 1;
  }
  function key(section) {
    var inner = section.querySelector(".slide-inner"), theme = section.closest(".sl-root");
    return [section.getAttribute("data-layout"), section.getAttribute("data-size"), section.getAttribute("data-bg") || "",
            theme ? theme.className + "|" + theme.getAttribute("style") : "", document.body.className,
            inner ? inner.innerHTML : ""].join("\u0001");
  }
  function set(section, best) {
    if (best >= 1) section.style.removeProperty("--sl-fit");
    else if (section.style.getPropertyValue("--sl-fit") !== String(best)) section.style.setProperty("--sl-fit", String(best));
    return best;
  }
  function fit(section) {
    if (!section || !section.classList || !section.classList.contains("slide") || section.closest("[data-sl-measure]")) return 1;
    var id = key(section);
    if (known.has(id)) return set(section, known.get(id));
    var copy = section.cloneNode(true);
    copy.setAttribute("data-sl-measure", "");
    copy.removeAttribute("id");
    copy.style.width = WIDTH + "px";
    copy.style.display = "block";
    copy.style.setProperty("--sl-fit", "1");
    var place = measureBox(section);
    place.textContent = "";
    place.appendChild(copy);
    var best = 1;
    if (overflow(copy) > 1.005) {
      var low = LOWEST, high = 1;
      best = LOWEST;
      for (var i = 0; i < STEPS; i++) {
        var mid = (low + high) / 2;
        copy.style.setProperty("--sl-fit", String(mid));
        if (overflow(copy) <= 1) { best = mid; low = mid; } else high = mid;
      }
      best = Math.floor(best * 100) / 100;
    }
    place.textContent = "";
    if (known.size > 400) known.clear();
    known.set(id, best);
    return set(section, best);
  }
  function all() { known.clear(); Array.prototype.forEach.call(document.querySelectorAll(".slide"), fit); }

  var pending = [], queued = false;
  function later(section) {
    if (pending.indexOf(section) < 0) pending.push(section);
    if (queued) return;
    queued = true;
    (root.requestAnimationFrame || setTimeout)(function () {
      queued = false;
      var list = pending;
      pending = [];
      list.forEach(function (one) { if (one.isConnected) fit(one); });
    });
  }
  function added(node) {
    if (node.nodeType !== 1 || node.hasAttribute("data-sl-measure") || (box && box.contains(node))) return;
    if (node.classList.contains("slide")) later(node);
    else if (node.querySelectorAll) Array.prototype.forEach.call(node.querySelectorAll(".slide"), later);
  }
  function start() {
    all();
    new MutationObserver(function (records) {
      records.forEach(function (record) { Array.prototype.forEach.call(record.addedNodes, added); });
    }).observe(document.body, { childList: true, subtree: true });
    document.addEventListener("input", function (event) {
      var section = event.target && event.target.closest && event.target.closest(".slide");
      if (section) later(section);
    });
    root.addEventListener("beforeprint", all);
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(all);
  }
  root.CarlEgidSlideFit = { fit: fit, all: all };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})(typeof window !== "undefined" ? window : globalThis);
