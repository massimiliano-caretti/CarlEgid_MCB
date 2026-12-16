// @/components/ui/drawer: Drawer (vaul's props: open, defaultOpen, onOpenChange, direction bottom | top | left | right,
// snapPoints, dismissible, modal...), DrawerTrigger and DrawerClose (asChild), DrawerContent (the panel sliding in
// from that side, a handle bar on a bottom one: drag it away, press Escape or outside to close), DrawerHeader,
// DrawerFooter, DrawerTitle (names it), DrawerDescription (describes it), DrawerPortal and DrawerOverlay, shadcn/ui's
// drawer on the vendored vaul (a Radix dialog: focus moves in when it opens and stays in, the rest of the page is
// hidden from screen readers, focus goes back to the trigger when it closes). The other components' popups opened in
// it (select, popover, menu, tooltip, dialog) are placed inside the drawer, so they keep the focus and the pointer,
// and Escape closes the top-most of them before the drawer.
(function (lib) {
  "use strict";
  var React = window.React, ReactDOM = window.ReactDOM, h = lib.h, vaul = window.Vaul.Drawer;
  var SIDES = ["bottom", "top", "left", "right"], Side = React.createContext("bottom"), Host = React.createContext(null);
  var layers = [];                                  // the open popups' dismissals, the top-most last

  // a popup rendered inside an open drawer goes into the drawer's layer (Radix counts it as inside)
  var BasePortal = lib.Portal, baseUseLayer = lib.useLayer;
  lib.Portal = function Portal(props) {
    var host = React.useContext(Host);
    return host && !props.container ? ReactDOM.createPortal(props.children, host) : h(BasePortal, props);
  };
  lib.useLayer = function useLayer(open, nodes, dismiss, options) {
    baseUseLayer(open, nodes, dismiss, options);
    var latest = React.useRef(dismiss);
    latest.current = dismiss;
    React.useEffect(function () {
      if (!open) return undefined;
      var entry = function (why) { latest.current(why); };
      layers.push(entry);
      return function () {
        var at = layers.indexOf(entry);
        if (at >= 0) layers.splice(at, 1);
      };
    }, [open]);
  };

  // the layer covers the window from inside the drawer: the drawer moves (vaul's transform), the layer is moved back
  function useLayerPlace(host) {
    React.useLayoutEffect(function () {
      var drawer = host && host.parentNode;
      if (!drawer) return undefined;
      function place() {
        host.style.transform = "translate(0px, 0px)";
        var at = host.getBoundingClientRect();
        host.style.transform = "translate(" + -at.left + "px, " + -at.top + "px)";
      }
      place();
      var observer = window.MutationObserver ? new MutationObserver(place) : null;
      if (observer) observer.observe(drawer, { attributes: true, attributeFilter: ["style"] });
      drawer.addEventListener("transitionend", place);
      drawer.addEventListener("animationend", place);
      window.addEventListener("resize", place);
      return function () {
        if (observer) observer.disconnect();
        drawer.removeEventListener("transitionend", place);
        drawer.removeEventListener("animationend", place);
        window.removeEventListener("resize", place);
      };
    }, [host]);
  }

  function Drawer(props) {
    var side = SIDES.indexOf(props.direction) >= 0 ? props.direction : "bottom";
    return h(Side.Provider, { value: side }, h(vaul.Root, Object.assign({ autoFocus: true }, props, { direction: side })));
  }

  function slotted(Base, slot, className) {
    return React.forwardRef(function (props, ref) {
      return h(Base, Object.assign({}, props, {
        ref: ref, "data-slot": slot, className: className ? lib.cn(className, props.className) : props.className
      }));
    });
  }

  var DrawerOverlay = slotted(vaul.Overlay, "drawer-overlay", "cui-drawer-overlay");

  var DrawerContent = React.forwardRef(function DrawerContent(props, ref) {
    var side = React.useContext(Side), host = React.useState(null);
    useLayerPlace(host[0]);
    function onEscapeKeyDown(event) {
      if (props.onEscapeKeyDown) props.onEscapeKeyDown(event);
      if (event.defaultPrevented || !layers.length) return;
      event.preventDefault();                       // a popup of it is open: that one closes, the drawer stays
      layers[layers.length - 1]("escape");
    }
    return h(vaul.Portal, null, h(DrawerOverlay, null),
      h(vaul.Content, Object.assign(lib.without(props, ["children"]), {
        ref: ref, "data-slot": "drawer-content", onEscapeKeyDown: onEscapeKeyDown,
        className: lib.cn("cui-drawer", "cui-drawer-" + side, props.className)
      }), side === "bottom" ? h("div", { className: "cui-drawer-handle", "aria-hidden": "true" }) : null,
      h(Host.Provider, { value: host[0] }, props.children),
      h("div", { ref: host[1], className: "cui-drawer-layer", "data-vaul-no-drag": "" })));
  });

  var DrawerHeader = React.forwardRef(function DrawerHeader(props, ref) {
    var side = React.useContext(Side);
    return h("div", Object.assign({}, props, {
      ref: ref, "data-slot": "drawer-header",
      className: lib.cn("cui-drawer-header", side === "left" || side === "right" ? "" : "cui-drawer-center", props.className)
    }));
  });

  lib.define("drawer", {
    Drawer: Drawer, DrawerPortal: vaul.Portal, DrawerOverlay: DrawerOverlay,
    DrawerTrigger: slotted(vaul.Trigger, "drawer-trigger"), DrawerClose: slotted(vaul.Close, "drawer-close"),
    DrawerContent: DrawerContent, DrawerHeader: DrawerHeader,
    DrawerFooter: lib.styled("div", "cui-drawer-footer", "DrawerFooter", { "data-slot": "drawer-footer" }),
    DrawerTitle: slotted(vaul.Title, "drawer-title", "cui-drawer-title"),
    DrawerDescription: slotted(vaul.Description, "drawer-description", "cui-drawer-description")
  });
})(window.CarlEgidUI.lib);
