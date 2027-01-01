// @/components/ui/popover: Popover (open, defaultOpen, onOpenChange), PopoverTrigger (asChild), PopoverContent (side,
// align, sideOffset: a role="dialog" box by the trigger; focus moves in, Escape or a press outside closes it, Tab past
// its last field closes it and goes back to the trigger), PopoverAnchor (kept for the import).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null);

  function Popover(props) {
    var state = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange);
    var trigger = React.useRef(null), base = React.useId();
    return h(Ctx.Provider, { value: { open: !!state[0], setOpen: state[1], trigger: trigger, id: base + "popover" } }, props.children);
  }

  var PopoverTrigger = React.forwardRef(function PopoverTrigger(props, ref) {
    var pop = React.useContext(Ctx), merged = lib.useMergedRef(ref, pop.trigger);
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: merged, type: props.asChild ? undefined : "button", "aria-haspopup": "dialog", "aria-expanded": pop.open,
      "aria-controls": pop.open ? pop.id : undefined, "data-state": pop.open ? "open" : "closed",
      onClick: lib.chain(props.onClick, function () { pop.setOpen(!pop.open); })
    }));
  });

  var PopoverContent = React.forwardRef(function PopoverContent(props, ref) {
    var pop = React.useContext(Ctx), own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    lib.usePlace(pop.open, pop.trigger, own, { side: props.side, align: props.align || "center", sideOffset: props.sideOffset });
    lib.useLayer(pop.open, function () { return [own.current, pop.trigger.current]; }, function (why) {
      pop.setOpen(false);
      if (why === "escape") lib.focus(pop.trigger.current);
    });
    React.useEffect(function () {
      if (!pop.open || !own.current) return;
      if (!own.current.contains(document.activeElement)) lib.focus(lib.tabbables(own.current)[0] || own.current);
    }, [pop.open]);
    if (!pop.open) return null;
    function onKeyDown(event) {
      if (event.key !== "Tab" || event.defaultPrevented) return;        // a popup inside handled it
      var list = lib.tabbables(own.current), active = document.activeElement;
      var out = !list.length || (event.shiftKey ? active === list[0] || active === own.current : active === list[list.length - 1]);
      if (!out) return;
      event.preventDefault();
      pop.setOpen(false);
      lib.focus(pop.trigger.current);
    }
    return h(lib.Portal, null, h("div", Object.assign(lib.without(props, ["side", "align", "sideOffset", "alignOffset",
      "forceMount", "onOpenAutoFocus"]), {
      ref: merged, role: "dialog", id: pop.id, tabIndex: -1, "data-state": "open",
      className: lib.cn("cui-float cui-popover", props.className), onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
    })));
  });

  function PopoverAnchor(props) { return h(React.Fragment, null, props.children); }

  lib.define("popover", { Popover: Popover, PopoverTrigger: PopoverTrigger, PopoverContent: PopoverContent,
    PopoverAnchor: PopoverAnchor });
})(window.CarlEgidUI.lib);
