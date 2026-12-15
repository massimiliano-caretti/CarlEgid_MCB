/**
 * "Annotate an element" (opt-in menu item, off by default): runs INSIDE the tab the user right-clicked (injected by
 * background.js with scripting.executeScript, activeTab only), never on its own.
 *
 *   pick(promptText)      explicit selection: the element under the pointer is outlined, a click picks it (the page
 *                         does not receive that click), Escape cancels. Then the user writes a comment (the browser's
 *                         own prompt). Resolves to {element, comment} or null (cancelled)
 *   describe(el)          the bounded snapshot sent with the comment: a locator (a path of tag + position among the
 *                         siblings of the same tag, from the nearest ancestor with an id; a CSS form of it) and the
 *                         element's own short text, role and label, plus the text right around it. A form field's
 *                         value is NEVER read (only its kind and label)
 *   resolve(doc, locator) the element a locator points at (null when the page changed under it): the pick checks it
 *                         points back at the element picked before sending
 *
 * Everything here is page content: the engine fences it as untrusted (engine/integrations/browser_annotation.py).
 * Classic script; exported for the node tests (module.exports).
 */

(function () {
  if (globalThis.CarlEgidAnnotate) return;

  const MAX_STEPS = 24;
  const MAX_TEXT = 200;
  const MAX_CONTAINER = 400;
  const MAX_ATTR = 200;
  const ATTRIBUTES = ["name", "role", "aria-label", "type", "href", "title", "alt", "placeholder"];

  const tidy = (value, limit) => String(value || "").replace(/\s+/g, " ").trim().slice(0, limit);
  const tagOf = (el) => String((el && el.tagName) || "").toLowerCase();
  const childrenOf = (el) => Array.from((el && el.children) || []);
  const isField = (el) => ["input", "textarea", "select"].includes(tagOf(el));
  const textOf = (el, limit) => (isField(el) ? "" : tidy(el && (el.innerText || el.textContent), limit));

  function position(el) {
    const parent = el.parentElement;
    if (!parent) return 1;
    return childrenOf(parent).filter((child) => tagOf(child) === tagOf(el)).indexOf(el) + 1;
  }

  /** The locator of an element: from the nearest ancestor with an id (or the document's root), at most MAX_STEPS. */
  function locatorOf(el) {
    const path = [];
    let node = el;
    let anchor = "";
    while (node && node.parentElement && path.length < MAX_STEPS) {
      if (node !== el && node.id) { anchor = tidy(node.id, 100); break; }
      path.unshift([tagOf(node), position(node)]);
      node = node.parentElement;
    }
    const complete = Boolean(anchor) || !(node && node.parentElement);
    const steps = path.map(([tag, nth]) => `${tag}:nth-of-type(${nth})`);
    const css = (anchor ? [`#${anchor}`, ...steps] : steps).join(" > ");
    return { anchor, path, css: css.slice(0, 600), complete, tag: tagOf(el), id: tidy(el.id, 100) };
  }

  function resolve(doc, locator) {
    if (!locator || !Array.isArray(locator.path)) return null;
    if (!locator.anchor && !locator.complete) return null;      // a path cut at MAX_STEPS has no known start
    let node = locator.anchor ? doc.getElementById(locator.anchor) : doc.documentElement;
    for (const [tag, nth] of locator.path) {
      if (!node) return null;
      node = childrenOf(node).filter((child) => tagOf(child) === tag)[nth - 1] || null;
    }
    return node && tagOf(node) === locator.tag ? node : null;
  }

  function describe(el) {
    const attributes = {};
    for (const name of ATTRIBUTES) {
      const value = el.getAttribute ? el.getAttribute(name) : null;
      if (value) attributes[name] = tidy(value, MAX_ATTR);
    }
    const label = el.labels && el.labels[0] ? tidy(el.labels[0].innerText || el.labels[0].textContent, MAX_TEXT) : "";
    const parent = el.parentElement;
    return {
      locator: locatorOf(el),
      text: textOf(el, MAX_TEXT), label, attributes,
      context: {
        before: textOf(el.previousElementSibling, MAX_TEXT),
        after: textOf(el.nextElementSibling, MAX_TEXT),
        container: parent ? textOf(parent, MAX_CONTAINER) : "",
      },
    };
  }

  /** Explicit selection of one element, then the user's comment. */
  function pick(promptText) {
    const doc = globalThis.document;
    return new Promise((done) => {
      let outlined = null;
      let previous = "";
      const unmark = () => { if (outlined) outlined.style.outline = previous; outlined = null; };
      const finish = (value) => {
        unmark();
        doc.removeEventListener("mouseover", over, true);
        doc.removeEventListener("click", click, true);
        doc.removeEventListener("keydown", key, true);
        done(value);
      };
      function over(event) {
        unmark();
        outlined = event.target;
        if (outlined && outlined.style) { previous = outlined.style.outline || ""; outlined.style.outline = "2px solid #c2410c"; }
      }
      function click(event) {
        event.preventDefault();
        event.stopPropagation();
        const el = event.target;
        unmark();
        const element = describe(el);
        element.locator.verified = resolve(doc, element.locator) === el;
        const comment = tidy(globalThis.prompt ? globalThis.prompt(promptText || "") : "", 4000);
        finish(comment ? { element, comment } : null);
      }
      function key(event) {
        if (event.key === "Escape") { event.preventDefault(); finish(null); }
      }
      doc.addEventListener("mouseover", over, true);
      doc.addEventListener("click", click, true);
      doc.addEventListener("keydown", key, true);
    });
  }

  const exported = { pick, describe, locatorOf, resolve, MAX_STEPS };
  globalThis.CarlEgidAnnotate = exported;
  if (typeof module !== "undefined" && module.exports) module.exports = exported;
})();
