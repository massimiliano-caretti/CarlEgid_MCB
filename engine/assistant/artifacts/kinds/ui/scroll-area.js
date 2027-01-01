// @/components/ui/scroll-area: ScrollArea (a box that scrolls, reachable with Tab when its content overflows, so a
// keyboard can scroll it) and ScrollBar (kept for the import: the box draws its own thin scroll bars).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var ScrollArea = React.forwardRef(function ScrollArea(props, ref) {
    var viewport = React.useRef(null);
    React.useLayoutEffect(function () {
      var node = viewport.current;
      if (!node) return undefined;
      function check() {
        var overflows = node.scrollHeight > node.clientHeight + 1 || node.scrollWidth > node.clientWidth + 1;
        if (overflows) node.setAttribute("tabindex", "0");
        else node.removeAttribute("tabindex");
      }
      check();
      var observer = window.ResizeObserver ? new ResizeObserver(check) : null;
      if (observer) {
        observer.observe(node);
        if (node.firstElementChild) observer.observe(node.firstElementChild);
      }
      return function () { if (observer) observer.disconnect(); };
    }, []);
    return h("div", Object.assign(lib.without(props, ["children", "type", "scrollHideDelay"]), {
      ref: ref, className: lib.cn("cui-scroll", props.className)
    }), h("div", { ref: viewport, className: "cui-scroll-viewport cui-ring" }, h("div", null, props.children)));
  });
  function ScrollBar() { return null; }
  lib.define("scroll-area", { ScrollArea: ScrollArea, ScrollBar: ScrollBar });
})(window.CarlEgidUI.lib);
