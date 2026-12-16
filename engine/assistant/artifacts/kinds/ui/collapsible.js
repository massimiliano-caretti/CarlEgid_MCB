// @/components/ui/collapsible: Collapsible (open, defaultOpen, onOpenChange, disabled), CollapsibleTrigger (asChild,
// aria-expanded), CollapsibleContent (hidden when closed).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null);
  var Collapsible = React.forwardRef(function Collapsible(props, ref) {
    var state = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange), base = React.useId();
    var context = { open: !!state[0], setOpen: state[1], disabled: !!props.disabled, id: base + "content" };
    return h(Ctx.Provider, { value: context }, h(lib.tag(props.asChild, "div"), Object.assign(lib.without(props, ["open",
      "defaultOpen", "onOpenChange", "disabled", "asChild"]), { ref: ref, "data-state": context.open ? "open" : "closed" })));
  });
  var CollapsibleTrigger = React.forwardRef(function CollapsibleTrigger(props, ref) {
    var c = React.useContext(Ctx);
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: ref, type: props.asChild ? undefined : "button", "aria-expanded": c.open, "aria-controls": c.id,
      disabled: c.disabled || props.disabled, "data-state": c.open ? "open" : "closed",
      onClick: lib.chain(props.onClick, function () { c.setOpen(!c.open); })
    }));
  });
  var CollapsibleContent = React.forwardRef(function CollapsibleContent(props, ref) {
    var c = React.useContext(Ctx);
    return h("div", Object.assign(lib.without(props, ["forceMount"]), {
      ref: ref, id: c.id, hidden: !c.open, "data-state": c.open ? "open" : "closed"
    }));
  });
  lib.define("collapsible", { Collapsible: Collapsible, CollapsibleTrigger: CollapsibleTrigger,
    CollapsibleContent: CollapsibleContent });
})(window.CarlEgidUI.lib);
