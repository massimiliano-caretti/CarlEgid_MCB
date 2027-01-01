// @/components/ui/tooltip: TooltipProvider (delayDuration, 0 by default), Tooltip (open, defaultOpen, onOpenChange,
// delayDuration), TooltipTrigger (asChild), TooltipContent (side top by default, align, sideOffset): a role="tooltip"
// shown while the pointer is on the trigger or on the tooltip itself, or while the trigger has keyboard focus, which
// describes the trigger (aria-describedby); Escape hides it.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Delay = React.createContext(0), Ctx = React.createContext(null);

  function TooltipProvider(props) {
    return h(Delay.Provider, { value: props.delayDuration > 0 ? props.delayDuration : 0 }, props.children);
  }

  function Tooltip(props) {
    var state = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange);
    var fallback = React.useContext(Delay), delay = props.delayDuration != null ? props.delayDuration : fallback;
    var trigger = React.useRef(null), timer = React.useRef(0), base = React.useId();
    var set = state[1];
    var context = {
      open: !!state[0], trigger: trigger, id: base + "tooltip",
      show: function (now) {
        clearTimeout(timer.current);
        if (now || !delay) set(true);
        else timer.current = setTimeout(function () { set(true); }, delay);
      },
      hide: function (soon) {
        clearTimeout(timer.current);
        if (soon) timer.current = setTimeout(function () { set(false); }, 120);
        else set(false);
      }
    };
    React.useEffect(function () { return function () { clearTimeout(timer.current); }; }, []);
    return h(Ctx.Provider, { value: context }, props.children);
  }

  var TooltipTrigger = React.forwardRef(function TooltipTrigger(props, ref) {
    var tip = React.useContext(Ctx), merged = lib.useMergedRef(ref, tip.trigger);
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: merged, type: props.asChild ? undefined : "button", "aria-describedby": tip.open ? tip.id : undefined,
      "data-state": tip.open ? "delayed-open" : "closed",
      onPointerEnter: lib.chain(props.onPointerEnter, function (event) { if (event.pointerType !== "touch") tip.show(false); }),
      onPointerLeave: lib.chain(props.onPointerLeave, function () { tip.hide(true); }),
      onPointerDown: lib.chain(props.onPointerDown, function () { tip.hide(false); }),
      onFocus: lib.chain(props.onFocus, function (event) {
        if (event.target.matches(":focus-visible")) tip.show(true);
      }),
      onBlur: lib.chain(props.onBlur, function () { tip.hide(false); })
    }));
  });

  var TooltipContent = React.forwardRef(function TooltipContent(props, ref) {
    var tip = React.useContext(Ctx), own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    lib.usePlace(tip.open, tip.trigger, own, { side: props.side || "top", align: props.align || "center",
      sideOffset: props.sideOffset == null ? 6 : props.sideOffset });
    lib.useLayer(tip.open, function () { return [own.current]; }, function () { tip.hide(false); }, { outside: false });
    if (!tip.open) return null;
    return h(lib.Portal, null, h("div", Object.assign(lib.without(props, ["side", "align", "sideOffset", "alignOffset",
      "forceMount", "hidden"]), {
      ref: merged, role: "tooltip", id: tip.id, className: lib.cn("cui-float cui-tooltip", props.className),
      onPointerEnter: function () { tip.show(true); }, onPointerLeave: function () { tip.hide(true); }
    })));
  });

  lib.define("tooltip", { TooltipProvider: TooltipProvider, Tooltip: Tooltip, TooltipTrigger: TooltipTrigger,
    TooltipContent: TooltipContent });
})(window.CarlEgidUI.lib);
