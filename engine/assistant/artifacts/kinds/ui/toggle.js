// @/components/ui/toggle: Toggle (pressed, defaultPressed, onPressedChange, variant default | outline, size default |
// sm | lg): a button with aria-pressed; toggleVariants for the look alone.
(function (lib) {
  "use strict";
  var React = window.React;
  function toggleVariants(options) {
    var o = options || {};
    return lib.cn("cui-toggle cui-ring", o.variant === "outline" && "cui-toggle-outline",
      "cui-toggle-size-" + (["sm", "lg"].indexOf(o.size) >= 0 ? o.size : "default"), o.className);
  }
  var Toggle = React.forwardRef(function Toggle(props, ref) {
    var state = lib.useControllable(props.pressed, props.defaultPressed || false, props.onPressedChange);
    return lib.h("button", Object.assign(lib.without(props, ["pressed", "defaultPressed", "onPressedChange", "variant",
      "size", "asChild"]), {
      ref: ref, type: "button", "aria-pressed": !!state[0], "data-state": state[0] ? "on" : "off",
      className: toggleVariants({ variant: props.variant, size: props.size, className: props.className }),
      onClick: lib.chain(props.onClick, function () { state[1](!state[0]); })
    }));
  });
  lib.define("toggle", { Toggle: Toggle, toggleVariants: toggleVariants });
})(window.CarlEgidUI.lib);
