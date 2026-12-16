// @/components/ui/switch: Switch (checked, defaultChecked, onCheckedChange, disabled, name): a role="switch" button.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var OWN = ["checked", "defaultChecked", "onCheckedChange", "required", "name", "value", "asChild", "className"];
  var Switch = React.forwardRef(function Switch(props, ref) {
    var state = lib.useControllable(props.checked, props.defaultChecked || false, props.onCheckedChange);
    var on = !!state[0];
    var button = h("button", Object.assign(lib.without(props, OWN), {
      ref: ref, type: "button", role: "switch", "aria-checked": on, "aria-required": props.required || undefined,
      "data-state": on ? "checked" : "unchecked", className: lib.cn("cui-switch cui-ring", props.className),
      onClick: lib.chain(props.onClick, function () { state[1](!on); })
    }), h("span", { className: "cui-switch-thumb", "data-state": on ? "checked" : "unchecked" }));
    if (!props.name) return button;
    return h(React.Fragment, null, button, h("input", {
      type: "hidden", name: props.name, value: on ? (props.value || "on") : "", disabled: props.disabled
    }));
  });
  lib.define("switch", { Switch: Switch });
})(window.CarlEgidUI.lib);
