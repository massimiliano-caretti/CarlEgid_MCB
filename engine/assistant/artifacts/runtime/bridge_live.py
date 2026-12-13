"""
The page side of live artifacts (docs/ARTIFACTS.md §7): what the runtime bridge (bridge.py) adds INSIDE its closure,
where the nonce is, for the kinds that need it.

  interface -> page   {carlegid: 1, nonce, event: "morph", html, scope, version, force}
           the new version's page (live_pages.py): the page changes itself in place with the shared morph routine
           (dom_morph.js, the same file as the interface's), keeping its scroll, its focus and what was typed; the
           changed elements glow briefly (not with prefers-reduced-motion). Refused while the document editor is
           editing, and while the user is typing in a field of the page (reason "editing": the interface shows a "New version"
           chip instead; force: true, its Update button, morphs anyway); on any other failure the interface reloads
  page -> interface   {carlegid: 1, nonce, id, method: "morphed", params: {version, ok, reason}}   a notice
  interface -> page   {carlegid: 1, nonce, event: "pick", on: true | false}
           the "Select an element" mode: hover outlines an element, a click (or Enter) picks it; the arrows move
           (up: the parent, down: the first child, left / right: the siblings), Escape cancels; a pick or Escape
           ends the mode. Nothing of the page runs meanwhile: the clicks are caught before the page's own handlers
  page -> interface   {..., method: "pick", params: {selector, id, tag, html, text} | {cancel: true}}   a notice:
           a stable locator (the element's unique id, else a path of :nth-of-type steps from the nearest ancestor with
           a unique id or from body) and an excerpt of its outer HTML and text

A message from the interface is taken only from the parent window (event.source) and with the page's nonce; the
notices carry the nonce and are checked by the interface like every other (artifact_bridge.js acceptable()). The page
gains no privilege: it only changes its own document, at its parent's request.

    source(kind)   the JavaScript for a kind ("" for a kind with neither: no weight added to its page)
"""

from __future__ import annotations

from pathlib import Path

MARK = "/*carlegid-live*/"
MORPH_KINDS = frozenset({"page", "document", "svg"})
PICK_KINDS = frozenset({"page", "react", "document", "svg", "dashboard", "design"})
MAX_LIVE_NOTICES = 200
MAX_HTML_EXCERPT = 1500
MAX_TEXT_EXCERPT = 300
MORPH_SOURCE = (Path(__file__).with_name("dom_morph.js")).read_text(encoding="utf-8")

LIVE_SOURCE = """  (function () {
    var LIVE_MORPH = %(morph)s, LIVE_PICK = %(pick)s, told = 0, MAX_TOLD = %(max_told)d;
    var Morph = LIVE_MORPH ? (function (globalThis) {
      %(morph_source)s
      return globalThis.CarlEgidMorph;
    })({}) : null;
    function tell(method, params) {
      if (!nonce || window.parent === window || told >= MAX_TOLD) return;
      told += 1;
      try { window.parent.postMessage({ carlegid: PROTOCOL, nonce: nonce, id: next++, method: method, params: params }, "*"); }
      catch (error) { /* the parent is gone */ }
    }
    function ours(node) {
      return node.nodeType === 1 && (node.tagName === "SCRIPT" || node.tagName === "BASE" || node.hasAttribute("data-carlegid-bridge")
        || /^CARLEGID-/.test(node.tagName) || (node.tagName === "META" && (node.hasAttribute("http-equiv") || node.hasAttribute("charset"))));
    }
    var still = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches), glows = 0;
    function glow(node) {
      if (still || glows >= 40 || !node || node.nodeType !== 1 || typeof node.animate !== "function") return;
      glows += 1;
      try {
        node.animate([{ outline: "2px solid rgba(201,100,66,.85)", outlineOffset: "2px" },
                      { outline: "2px solid rgba(201,100,66,0)", outlineOffset: "6px" }], { duration: 1400, easing: "ease-out" });
      } catch (error) { /* an element that cannot animate */ }
    }
    function morphTo(data) {
      var ok = false, reason = "";
      try {
        var typing = document.activeElement && document.activeElement !== document.body
          && (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || document.activeElement.isContentEditable);
        if (!data.force && (typing || (data.scope && document.querySelector('[contenteditable="true"], [contenteditable=""]')))) reason = "editing";
        else {
          var parsed = new DOMParser().parseFromString(String(data.html || ""), "text/html");
          var x = window.scrollX, y = window.scrollY, active = document.activeElement, activeId = active && active.id;
          var options = { keep: ours, skip: ours, onAdd: glow, onChange: glow };
          glows = 0;
          if (data.scope) {
            var here = document.querySelector(data.scope), there = parsed.querySelector(data.scope);
            if (!here || !there) reason = "scope";
            else { Morph.morphNode(here, there, options); ok = true; }
          } else {
            Morph.syncAttributes(document.documentElement, parsed.documentElement, { changed: 0 });
            Morph.morphChildren(document.head, parsed.head, options);
            Morph.morphNode(document.body, parsed.body, options);
            ok = true;
          }
          if (ok && parsed.title) document.title = parsed.title;
          if (ok && theme) restyle();          // the interface's theme again (bridge.py): the root element took the new page's attributes
          if (window.scrollX !== x || window.scrollY !== y) window.scrollTo(x, y);
          if (activeId && document.activeElement !== active) {
            var again = document.getElementById(activeId);
            if (again && again.focus) again.focus({ preventScroll: true });
          }
        }
      } catch (error) { ok = false; reason = String((error && error.message) || error).slice(0, 200); }
      tell("morphed", { version: Number(data.version) || 0, ok: ok, reason: reason });
    }
    var picking = false, hovered = null, pickHost = null, box = null, tag = null, frame = 0, under = null;
    function unique(id) {
      try { return !!id && document.querySelectorAll("#" + CSS.escape(id)).length === 1; } catch (error) { return false; }
    }
    function locator(node) {
      var parts = [];
      while (node && node.nodeType === 1 && node !== document.body && node !== document.documentElement && parts.length < 16) {
        if (unique(node.id)) { parts.unshift("#" + CSS.escape(node.id)); return parts.join(" > "); }
        var index = 1, sibling = node;
        while ((sibling = sibling.previousElementSibling)) if (sibling.tagName === node.tagName) index += 1;
        parts.unshift(node.tagName.toLowerCase() + ":nth-of-type(" + index + ")");
        node = node.parentElement;
      }
      return parts.length ? "body > " + parts.join(" > ") : "body";
    }
    function named(node) {
      var text = node.tagName.toLowerCase();
      if (node.id) text += "#" + node.id;
      else if (typeof node.className === "string" && node.className.trim()) text += "." + node.className.trim().split(/\\s+/)[0];
      return text.slice(0, 60);
    }
    function makeHost() {
      pickHost = document.createElement("carlegid-pick");
      pickHost.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647";
      var root = pickHost.attachShadow({ mode: "closed" });
      box = document.createElement("div");
      box.style.cssText = "position:fixed;display:none;box-sizing:border-box;border:2px solid #c96442;border-radius:6px;" +
        "background:rgba(201,100,66,.10);box-shadow:0 0 0 4px rgba(201,100,66,.18);transition:all .09s ease-out";
      tag = document.createElement("div");
      tag.style.cssText = "position:fixed;display:none;font:600 11px/1.6 system-ui,sans-serif;color:#fff;background:#c96442;" +
        "padding:1px 8px;border-radius:999px;box-shadow:0 2px 8px rgba(0,0,0,.25);white-space:nowrap";
      root.appendChild(box);
      root.appendChild(tag);
      document.documentElement.appendChild(pickHost);
    }
    function outline(node) {
      hovered = node;
      if (!box) return;
      if (!node) { box.style.display = tag.style.display = "none"; return; }
      var rect = node.getBoundingClientRect();
      box.style.display = tag.style.display = "block";
      box.style.left = rect.left - 2 + "px"; box.style.top = rect.top - 2 + "px";
      box.style.width = rect.width + 4 + "px"; box.style.height = rect.height + 4 + "px";
      tag.textContent = named(node) + "  " + Math.round(rect.width) + "×" + Math.round(rect.height);
      tag.style.left = Math.max(4, rect.left - 2) + "px";
      tag.style.top = (rect.top > 26 ? rect.top - 24 : Math.min(window.innerHeight - 24, rect.bottom + 6)) + "px";
    }
    function eligible(node) {
      return node && node.nodeType === 1 && node !== document.documentElement && node !== document.body && node !== pickHost ? node : null;
    }
    // one outline a frame, of the element under the pointer LAST (a pick or Escape in between leaves none: live
    // 2026-12-13, a frame drawn after the pick left the outline on the page)
    function onMove(event) {
      under = eligible(event.target);
      if (frame) return;
      frame = window.requestAnimationFrame(function () { frame = 0; if (picking) outline(under); });
    }
    function swallow(event) { if (picking) { event.preventDefault(); event.stopPropagation(); if (event.stopImmediatePropagation) event.stopImmediatePropagation(); } }
    function choose(node) {
      if (!node) return;
      var text = String(node.innerText || node.textContent || "").replace(/\\s+/g, " ").trim();
      tell("pick", { selector: locator(node), id: unique(node.id) ? node.id : "", tag: node.tagName.toLowerCase(),
                     html: String(node.outerHTML || "").slice(0, %(max_html)d), text: text.slice(0, %(max_text)d) });
      setPicking(false);                      // one element a time: the interface turns the mode on again
    }
    function onClick(event) { swallow(event); choose(eligible(event.target) || hovered); }
    function onKey(event) {
      if (!picking) return;
      var node = hovered, next = null;
      if (event.key === "Escape") { swallow(event); tell("pick", { cancel: true }); setPicking(false); return; }
      if (event.key === "Enter" || event.key === " ") { swallow(event); choose(node); return; }
      if (!node) next = eligible(document.body.firstElementChild);
      else if (event.key === "ArrowUp") next = eligible(node.parentElement);
      else if (event.key === "ArrowDown") next = eligible(node.firstElementChild);
      else if (event.key === "ArrowLeft") next = eligible(node.previousElementSibling);
      else if (event.key === "ArrowRight") next = eligible(node.nextElementSibling);
      else return;
      swallow(event);
      if (next) { outline(next); if (next.scrollIntoView) next.scrollIntoView({ block: "nearest" }); }
    }
    var EVENTS = ["mousedown", "mouseup", "pointerdown", "pointerup", "dblclick", "contextmenu", "submit"];
    function setPicking(on) {
      if (on === picking) return;
      picking = on;
      var method = on ? "addEventListener" : "removeEventListener";
      document[method]("mouseover", onMove, true);
      document[method]("click", onClick, true);
      document[method]("keydown", onKey, true);
      for (var i = 0; i < EVENTS.length; i++) document[method](EVENTS[i], swallow, true);
      document.documentElement.style.cursor = on ? "crosshair" : "";
      if (frame) { window.cancelAnimationFrame(frame); frame = 0; }
      if (on) {
        if (!pickHost) makeHost();
        outline(eligible(document.elementFromPoint(window.innerWidth / 2, window.innerHeight / 3)));
      } else outline(null);
    }
    window.addEventListener("message", function (event) {
      if (event.source !== window.parent || window.parent === window) return;
      var data = event.data;
      if (!data || data.carlegid !== PROTOCOL || typeof data.event !== "string" || !nonce || data.nonce !== nonce) return;
      if (data.event === "morph" && Morph) morphTo(data);
      else if (data.event === "pick" && LIVE_PICK) setPicking(!!data.on);
    });
  })();
"""


def source(kind: str) -> str:
    """The live part of the bridge for this kind ("" for a kind with neither morph nor pick)."""
    morph, pick = kind in MORPH_KINDS, kind in PICK_KINDS
    if not (morph or pick):
        return ""
    return LIVE_SOURCE % {"morph": "true" if morph else "false", "pick": "true" if pick else "false",
                          "max_told": MAX_LIVE_NOTICES, "max_html": MAX_HTML_EXCERPT, "max_text": MAX_TEXT_EXCERPT,
                          "morph_source": MORPH_SOURCE if morph else ""}


__all__ = ["MARK", "MORPH_KINDS", "PICK_KINDS", "source"]
