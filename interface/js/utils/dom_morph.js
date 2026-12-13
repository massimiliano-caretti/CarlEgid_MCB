/**
 * A small DOM morph of CarlEgid's own (docs/ARTIFACTS.md §7 "Live versions"): changes a live element so that it
 * matches another one, touching only what differs, so the nodes that stay keep their scroll, focus, selection and
 * what was typed in their fields (a field's typed value is a property: only its attributes are set here).
 *
 *   morphChildren(from, to, options)  the children of `from` made like those of `to` (`to` is only read: its nodes
 *                                     are imported, never moved)
 *   morphNode(from, to, options)      one node: its text, or its attributes and then its children
 *   options.keep(node)                a node of `from` left exactly where and as it is (a script, the runtime's own
 *                                     elements): never compared, never removed
 *   options.skip(node)                a node of `to` never brought over (a script)
 *   options.onAdd(node) / onChange(node)   told for the elements inserted or whose attributes / text changed
 *   returns {added, removed, changed}
 *
 * Matching, child by child: an element with an id goes with the element of the same id (moved here when it is
 * further on); otherwise the node at the same place when it is of the same type and tag; an insertion or a deletion
 * of one node is recognised by looking one step ahead on either side; anything else is replaced. Linear in the size
 * of both trees (the id lookup is one map per parent).
 *
 * One file for two places: the canonical copy is interface/js/utils/dom_morph.js (the interface's live preview,
 * artifact_live.js) and engine/assistant/artifacts/runtime/dom_morph.js is a byte-identical copy that the page bridge
 * carries into an artifact's page (runtime/bridge_live.py); a test checks it. UMD: an ES module import sets
 * globalThis.CarlEgidMorph, node's require() returns it. Written without newer syntax: it runs in any page.
 */

(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module && module.exports) module.exports = api;
  if (root) root.CarlEgidMorph = api;
}(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  var ELEMENT = 1, TEXT = 3, COMMENT = 8;

  function never() { return false; }

  function same(a, b) {
    if (!a || !b || a.nodeType !== b.nodeType) return false;
    if (a.nodeType !== ELEMENT) return true;
    if (a.nodeName !== b.nodeName) return false;
    var ida = a.getAttribute("id"), idb = b.getAttribute("id");
    return !(ida || idb) || ida === idb;
  }

  function syncAttributes(from, to, counts) {
    var changed = false, index, attribute;
    var wanted = to.attributes;
    for (index = 0; index < wanted.length; index += 1) {
      attribute = wanted[index];
      if (from.getAttribute(attribute.name) !== attribute.value) {
        from.setAttribute(attribute.name, attribute.value);
        changed = true;
      }
    }
    var present = from.attributes;
    for (index = present.length - 1; index >= 0; index -= 1) {
      attribute = present[index];
      if (!to.hasAttribute(attribute.name)) { from.removeAttribute(attribute.name); changed = true; }
    }
    if (changed) counts.changed += 1;
    return changed;
  }

  function list(node, accept) {
    var out = [], child = node.firstChild;
    while (child) { if (accept(child)) out.push(child); child = child.nextSibling; }
    return out;
  }

  function imported(from, node) {
    var owner = from.ownerDocument || from;
    return owner.importNode ? owner.importNode(node, true) : node.cloneNode(true);
  }

  function morphNode(from, to, options, counts) {
    counts = counts || { added: 0, removed: 0, changed: 0 };
    options = options || {};
    if (from.nodeType === TEXT || from.nodeType === COMMENT) {
      if (from.nodeValue !== to.nodeValue) {
        from.nodeValue = to.nodeValue;
        counts.changed += 1;
        if (options.onChange && from.parentNode) options.onChange(from.parentNode);
      }
      return counts;
    }
    if (from.nodeType === ELEMENT && syncAttributes(from, to, counts) && options.onChange) options.onChange(from);
    morphChildren(from, to, options, counts);
    return counts;
  }

  function morphChildren(from, to, options, counts) {
    options = options || {};
    counts = counts || { added: 0, removed: 0, changed: 0 };
    var keep = options.keep || never, skip = options.skip || never;
    var wanted = list(to, function (node) { return !skip(node); });
    var present = list(from, function (node) { return !keep(node); });
    var byId = {}, index;
    for (index = 0; index < present.length; index += 1) {
      var id = present[index].nodeType === ELEMENT ? present[index].getAttribute("id") : null;
      if (id && !byId[id]) byId[id] = present[index];
    }
    var used = typeof Set === "function" ? new Set() : null;
    var at = 0;
    function isUsed(node) { return used ? used.has(node) : node.__carlegidUsed === true; }
    function use(node) { if (used) used.add(node); else node.__carlegidUsed = true; }
    function nextFree() { while (at < present.length && isUsed(present[at])) at += 1; return present[at] || null; }
    for (index = 0; index < wanted.length; index += 1) {
      var target = wanted[index];
      var current = nextFree();
      var wantedId = target.nodeType === ELEMENT ? target.getAttribute("id") : null;
      var keyed = wantedId && byId[wantedId] && !isUsed(byId[wantedId]) ? byId[wantedId] : null;
      if (keyed && keyed !== current && same(keyed, target)) {
        from.insertBefore(keyed, current);        // moved here, its state kept
        use(keyed);
        morphNode(keyed, target, options, counts);
        continue;
      }
      if (current && same(current, target)) {
        use(current);
        at += 1;
        morphNode(current, target, options, counts);
        continue;
      }
      var following = present[at + 1] && !isUsed(present[at + 1]) ? present[at + 1] : null;
      if (current && following && same(following, target) && !same(current, wanted[index + 1])) {
        from.removeChild(current);                // one node deleted
        use(current);
        counts.removed += 1;
        use(following);
        at += 2;
        morphNode(following, target, options, counts);
        continue;
      }
      var fresh = imported(from, target);         // inserted (or the node here replaced: removed below)
      from.insertBefore(fresh, current);
      counts.added += 1;
      if (options.onAdd && fresh.nodeType === ELEMENT) options.onAdd(fresh);
      else if (options.onChange && fresh.nodeType === TEXT) options.onChange(from);
    }
    for (index = 0; index < present.length; index += 1) {
      if (!isUsed(present[index]) && present[index].parentNode === from) {
        from.removeChild(present[index]);
        counts.removed += 1;
      }
    }
    if (!used) for (index = 0; index < present.length; index += 1) delete present[index].__carlegidUsed;
    return counts;
  }

  return { morphChildren: morphChildren, morphNode: morphNode, syncAttributes: syncAttributes };
}));
