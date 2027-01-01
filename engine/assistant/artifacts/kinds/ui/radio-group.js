// @/components/ui/radio-group: RadioGroup (value, defaultValue, onValueChange, disabled, name, orientation) and
// RadioGroupItem (value, disabled, id). One Tab stop: the arrows move to the next choice and choose it.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Group = React.createContext(null);

  var RadioGroup = React.forwardRef(function RadioGroup(props, ref) {
    var state = lib.useControllable(props.value, props.defaultValue, props.onValueChange);
    var own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    var context = { value: state[0], set: state[1], disabled: !!props.disabled, root: own };
    function onKeyDown(event) {
      var items = lib.items(own.current, "[role=radio]", "[role=radiogroup]").filter(function (node) {
        return !node.disabled;
      });
      var at = items.indexOf(document.activeElement);
      if (at < 0 || event.key === "Home" || event.key === "End") return;
      var next = lib.step(event.key, at, items.length, props.orientation, true);
      if (next < 0) return;
      event.preventDefault();
      lib.focus(items[next]);
      state[1](items[next].getAttribute("data-value"));
    }
    React.useLayoutEffect(function () {      // one Tab stop: the chosen item, else the first that can be chosen
      lib.rove(own.current, "[role=radio]", "[role=radiogroup]", "[aria-checked=true]");
    });
    return h(Group.Provider, { value: context }, h("div", Object.assign(lib.without(props, ["value", "defaultValue",
      "onValueChange", "name", "required", "orientation", "loop", "disabled"]), {
      ref: merged, role: "radiogroup", "aria-required": props.required || undefined,
      "aria-orientation": props.orientation, "aria-disabled": props.disabled || undefined,
      className: lib.cn("cui-radio-group", props.className), onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
    }), props.children, props.name ? h("input", { type: "hidden", name: props.name, value: state[0] || "" }) : null));
  });

  var RadioGroupItem = React.forwardRef(function RadioGroupItem(props, ref) {
    var group = React.useContext(Group) || { set: function () {} };
    var checked = group.value === props.value, disabled = group.disabled || props.disabled;
    return h("button", Object.assign(lib.without(props, ["value", "asChild"]), {
      ref: ref, type: "button", role: "radio", "aria-checked": checked, "data-value": props.value,
      "data-state": checked ? "checked" : "unchecked", disabled: disabled,
      className: lib.cn("cui-radio cui-ring", props.className),
      onClick: lib.chain(props.onClick, function () { group.set(props.value); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) { if (event.key === "Enter") event.preventDefault(); })
    }), checked ? h(lib.Icon, { name: "dot", size: 10 }) : null);
  });

  lib.define("radio-group", { RadioGroup: RadioGroup, RadioGroupItem: RadioGroupItem });
})(window.CarlEgidUI.lib);
