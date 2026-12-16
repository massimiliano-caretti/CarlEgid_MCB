// CarlEgid's own UI components for React AppliCEs (kinds/react_ui.py): the core every component file needs, shipped
// first in the page's _build/ui.<sha>.js. The import paths and export names mirror shadcn/ui (import { Button } from
// "@/components/ui/button") so the code models write runs as written; the code is CarlEgid's own, written from
// scratch (no shadcn/ui or Radix source).
//   window.CarlEgidUI.utils     { cn }: the module "@/lib/utils"
//   window.CarlEgidUI.<name>    a component file's exports (lib.define), what the page's require returns
//   window.CarlEgidUI.lib       the helpers the component files share (not an import of the component)
(function () {
  "use strict";
  var React = window.React, ReactDOM = window.ReactDOM, h = React.createElement;
  var ui = window.CarlEgidUI = window.CarlEgidUI || {};
  var lib = ui.lib = {};

  // class names joined: strings, numbers, arrays and {name: condition} objects (clsx-like), each name once
  function cn() {
    var out = [];
    function add(value) {
      if (!value) return;
      if (typeof value === "string" || typeof value === "number") out.push(String(value));
      else if (Array.isArray(value)) value.forEach(add);
      else if (typeof value === "object") Object.keys(value).forEach(function (key) { if (value[key]) out.push(key); });
    }
    for (var i = 0; i < arguments.length; i++) add(arguments[i]);
    var seen = {};
    return out.join(" ").split(/\s+/).filter(function (name) {
      if (!name || seen[name]) return false;
      seen[name] = true;
      return true;
    }).join(" ");
  }
  ui.utils = { cn: cn };

  // the few labels a component shows (the dialog's Close), in the page's language: the #carlegid-texts island
  var texts = null;
  function t(label) {
    if (texts === null) {
      texts = {};
      try {
        var island = document.getElementById("carlegid-texts");
        var all = island ? JSON.parse(island.textContent || "{}") : {};
        var code = (document.documentElement.getAttribute("data-lang") || navigator.language || "en");
        texts = all[code.slice(0, 2).toLowerCase()] || {};
      } catch (ignored) { texts = {}; }
    }
    return texts[label] || label;
  }

  function without(props, names) {
    var out = {};
    Object.keys(props).forEach(function (key) { if (names.indexOf(key) < 0) out[key] = props[key]; });
    return out;
  }

  // the component's handler first; ours unless it called event.preventDefault()
  function chain(theirs, ours) {
    if (!theirs) return ours;
    if (!ours) return theirs;
    return function (event) {
      theirs(event);
      if (!(event && event.defaultPrevented)) ours(event);
    };
  }

  function setRef(ref, node) {
    if (typeof ref === "function") ref(node);
    else if (ref) ref.current = node;
  }

  function mergeRefs(a, b) {
    if (!a) return b;
    if (!b) return a;
    return function (node) { setRef(a, node); setRef(b, node); };
  }

  function useMergedRef(a, b) {
    return React.useMemo(function () { return mergeRefs(a, b); }, [a, b]);
  }

  // a value the component may control (value + onChange) or leave to us (defaultValue)
  function useControllable(value, defaultValue, onChange) {
    var controlled = value !== undefined;
    var state = React.useState(defaultValue);
    var current = controlled ? value : state[0];
    var latest = React.useRef({});
    latest.current = { value: current, onChange: onChange, controlled: controlled };
    var set = React.useCallback(function (next) {
      var now = latest.current, resolved = typeof next === "function" ? next(now.value) : next;
      if (Object.is(resolved, now.value)) return;
      now.value = resolved;
      if (!now.controlled) state[1](resolved);
      if (now.onChange) now.onChange(resolved);
    }, []);
    return [current, set];
  }

  // asChild: our props merged onto the one child element (its own handlers run first, class names joined)
  var Slot = React.forwardRef(function Slot(props, ref) {
    var child = React.Children.only(props.children);
    if (!React.isValidElement(child)) return null;
    var ours = without(props, ["children"]), theirs = child.props, merged = Object.assign({}, ours, theirs);
    Object.keys(ours).forEach(function (key) {
      if (/^on[A-Z]/.test(key) && typeof theirs[key] === "function") merged[key] = chain(theirs[key], ours[key]);
    });
    merged.className = cn(ours.className, theirs.className) || undefined;
    if (ours.style || theirs.style) merged.style = Object.assign({}, ours.style, theirs.style);
    merged.ref = mergeRefs(ref, child.ref);
    return React.cloneElement(child, merged);
  });

  function tag(asChild, name) { return asChild ? Slot : name; }

  // a plain element with our class first: Card, CardHeader, TableRow...
  function styled(name, className, displayName, extra) {
    var Component = React.forwardRef(function (props, ref) {
      var Tag = tag(props.asChild, name);
      return h(Tag, Object.assign({}, extra, without(props, ["asChild"]), {
        ref: ref, className: cn(className, props.className)
      }));
    });
    Component.displayName = displayName;
    return Component;
  }

  var TABBABLE = "a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled])," +
    "textarea:not([disabled]),iframe,audio[controls],video[controls],[contenteditable]:not([contenteditable=false])," +
    "[tabindex]";
  function tabbables(root) {
    if (!root) return [];
    return Array.prototype.filter.call(root.querySelectorAll(TABBABLE), function (node) {
      return node.tabIndex >= 0 && !node.closest("[hidden],[inert]") && node.getClientRects().length > 0;
    });
  }

  function focus(node) {
    if (node && typeof node.focus === "function") node.focus({ preventScroll: true });
  }

  // ----- layers: Escape and a press outside close the top-most open popup or dialog only ----- //
  var layers = [];
  function inside(layer, target) {
    return layer.nodes().some(function (node) { return node && node.contains(target); });
  }
  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || !layers.length || event.defaultPrevented) return;
    event.preventDefault();
    layers[layers.length - 1].dismiss("escape");
  });
  document.addEventListener("pointerdown", function (event) {
    for (var i = layers.length - 1; i >= 0; i--) {
      var layer = layers[i];
      if (inside(layer, event.target)) return;
      if (layer.modal) event.preventDefault();          // focus stays in the dialog (a press on its backdrop)
      if (layer.outside) { layer.dismiss("outside"); return; }
      if (layer.modal) return;
    }
  }, true);

  // nodes(): the elements that count as inside; options.outside: a press outside closes; options.modal: nothing
  // below is reached
  function useLayer(open, nodes, dismiss, options) {
    var latest = React.useRef(null);
    latest.current = { nodes: nodes, dismiss: dismiss };
    var outside = !options || options.outside !== false, modal = !!(options && options.modal);
    React.useEffect(function () {
      if (!open) return undefined;
      var layer = {
        outside: outside, modal: modal,
        nodes: function () { return latest.current.nodes(); },
        dismiss: function (why) { latest.current.dismiss(why); }
      };
      layers.push(layer);
      return function () {
        var at = layers.indexOf(layer);
        if (at >= 0) layers.splice(at, 1);
      };
    }, [open, outside, modal]);
  }

  function Portal(props) {
    return ReactDOM.createPortal(props.children, props.container || document.body);
  }

  // a popup placed by its anchor (side, align, sideOffset), flipped when it does not fit, kept in the window
  function usePlace(open, anchorRef, floatRef, options) {
    var side = options.side || "bottom", align = options.align || "center";
    var gap = options.sideOffset == null ? 4 : options.sideOffset, match = !!options.matchWidth;
    React.useLayoutEffect(function () {
      var float = floatRef.current, anchor = anchorRef.current;
      if (!open || !float || !anchor) return undefined;
      function place() {
        var a = anchor.getBoundingClientRect(), margin = 8, vw = window.innerWidth, vh = window.innerHeight;
        if (match) float.style.minWidth = a.width + "px";
        var f = float.getBoundingClientRect(), at = side;
        if (at === "bottom" && a.bottom + gap + f.height > vh - margin && a.top - gap - f.height >= margin) at = "top";
        else if (at === "top" && a.top - gap - f.height < margin && a.bottom + gap + f.height <= vh - margin) at = "bottom";
        else if (at === "right" && a.right + gap + f.width > vw - margin && a.left - gap - f.width >= margin) at = "left";
        else if (at === "left" && a.left - gap - f.width < margin && a.right + gap + f.width <= vw - margin) at = "right";
        var top, left;
        if (at === "top" || at === "bottom") {
          top = at === "bottom" ? a.bottom + gap : a.top - gap - f.height;
          left = align === "start" ? a.left : align === "end" ? a.right - f.width : a.left + (a.width - f.width) / 2;
        } else {
          left = at === "right" ? a.right + gap : a.left - gap - f.width;
          top = align === "start" ? a.top : align === "end" ? a.bottom - f.height : a.top + (a.height - f.height) / 2;
        }
        float.style.left = Math.round(Math.max(margin, Math.min(left, vw - f.width - margin))) + "px";
        float.style.top = Math.round(Math.max(margin, Math.min(top, vh - f.height - margin))) + "px";
        float.setAttribute("data-side", at);
      }
      place();
      var observer = window.ResizeObserver ? new ResizeObserver(place) : null;
      if (observer) { observer.observe(float); observer.observe(anchor); }
      window.addEventListener("scroll", place, true);
      window.addEventListener("resize", place);
      return function () {
        if (observer) observer.disconnect();
        window.removeEventListener("scroll", place, true);
        window.removeEventListener("resize", place);
      };
    }, [open, side, align, gap, match]);
  }

  // the index a key moves to among `count` items (arrows by orientation, Home, End), -1 for another key
  function step(key, index, count, orientation, loop) {
    if (!count) return -1;
    if (key === "Home") return 0;
    if (key === "End") return count - 1;
    var forward = orientation === "horizontal" ? "ArrowRight" : orientation === "vertical" ? "ArrowDown" : null;
    var back = orientation === "horizontal" ? "ArrowLeft" : orientation === "vertical" ? "ArrowUp" : null;
    var delta = forward ? (key === forward ? 1 : key === back ? -1 : 0)
      : (key === "ArrowRight" || key === "ArrowDown" ? 1 : key === "ArrowLeft" || key === "ArrowUp" ? -1 : 0);
    if (!delta) return -1;
    var next = index + delta;
    if (next < 0) return loop ? count - 1 : 0;
    if (next >= count) return loop ? 0 : count - 1;
    return next;
  }

  // typing a few letters moves to the next item whose text starts with them
  function typeahead(memory, key, nodes, current) {
    if (key.length !== 1 || (key === " " && !memory.text)) return -1;
    var now = Date.now();
    memory.text = (now - (memory.time || 0) < 700 ? memory.text || "" : "") + key.toLowerCase();
    memory.time = now;
    var start = memory.text.length === 1 ? current + 1 : Math.max(current, 0);
    for (var i = 0; i < nodes.length; i++) {
      var at = (start + i) % nodes.length;
      var text = (nodes[at].getAttribute("data-label") || nodes[at].textContent || "").trim().toLowerCase();
      if (text.indexOf(memory.text) === 0) return at;
    }
    return -1;
  }

  // root's own items (those of a group nested in it left out): items(root, "[role=tab]", "[role=tablist]")
  function items(root, selector, group) {
    if (!root) return [];
    return Array.prototype.filter.call(root.querySelectorAll(selector), function (node) {
      return node.closest(group) === root;
    });
  }

  // one Tab stop among root's items: the current one, else the first enabled one
  function rove(root, selector, group, current) {
    var all = items(root, selector, group), enabled = all.filter(function (node) { return !node.disabled; });
    var chosen = enabled.filter(function (node) { return node.matches(current); })[0] || enabled[0];
    all.forEach(function (node) { node.tabIndex = node === chosen ? 0 : -1; });
  }

  // an id usable in aria-* lists (React's ids carry colons; a value may carry spaces)
  function idPart(value) { return String(value).replace(/[^\w-]+/g, "_"); }

  // small line icons drawn here (24-unit grid, currentColor)
  var ICONS = {
    check: "M20 6 9 17l-5-5", x: "M18 6 6 18M6 6l12 12", chevronDown: "m6 9 6 6 6-6", chevronRight: "m9 18 6-6-6-6",
    chevronUp: "m18 15-6-6-6 6", minus: "M5 12h14", dot: ""
  };
  function Icon(props) {
    var name = props.name;
    return h("svg", {
      className: cn("cui-icon", props.className), viewBox: "0 0 24 24", width: props.size || 16, height: props.size || 16,
      fill: name === "dot" ? "currentColor" : "none", stroke: name === "dot" ? "none" : "currentColor", strokeWidth: 2,
      strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", focusable: "false"
    }, name === "dot" ? h("circle", { cx: 12, cy: 12, r: 5 }) : h("path", { d: ICONS[name] }));
  }

  function define(name, exports) {
    Object.keys(exports).forEach(function (key) {
      var value = exports[key];
      if (value && (typeof value === "function" || typeof value === "object") && !value.displayName &&
          value.$$typeof) value.displayName = key;
    });
    ui[name] = exports;
  }

  Object.assign(lib, {
    h: h, cn: cn, t: t, without: without, chain: chain, mergeRefs: mergeRefs, useMergedRef: useMergedRef,
    useControllable: useControllable, Slot: Slot, tag: tag, styled: styled, tabbables: tabbables, focus: focus,
    useLayer: useLayer, Portal: Portal, items: items, rove: rove, usePlace: usePlace, step: step, typeahead: typeahead,
    idPart: idPart, Icon: Icon, define: define
  });
})();
