// @/components/ui/checkbox: Checkbox (checked true | false | "indeterminate", defaultChecked, onCheckedChange,
// disabled, required, name, value): a role="checkbox" button that Space toggles; with a name it also sends a form value.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var OWN = ["checked", "defaultChecked", "onCheckedChange", "required", "name", "value", "asChild", "className"];
  var Checkbox = React.forwardRef(function Checkbox(props, ref) {
    var state = lib.useControllable(props.checked, props.defaultChecked || false, props.onCheckedChange);
    var checked = state[0], mixed = checked === "indeterminate";
    var button = h("button", Object.assign(lib.without(props, OWN), {
      ref: ref, type: "button", role: "checkbox", "aria-checked": mixed ? "mixed" : !!checked,
      "aria-required": props.required || undefined, "data-state": mixed ? "indeterminate" : checked ? "checked" : "unchecked",
      className: lib.cn("cui-checkbox cui-ring", props.className),
      onClick: lib.chain(props.onClick, function () { state[1](mixed ? true : !checked); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) { if (event.key === "Enter") event.preventDefault(); })
    }), checked ? h(lib.Icon, { name: mixed ? "minus" : "check", size: 14 }) : null);
    if (!props.name) return button;
    return h(React.Fragment, null, button, h("input", {
      type: "hidden", name: props.name, value: checked === true ? (props.value || "on") : "", disabled: props.disabled
    }));
  });
  lib.define("checkbox", { Checkbox: Checkbox });
})(window.CarlEgidUI.lib);
