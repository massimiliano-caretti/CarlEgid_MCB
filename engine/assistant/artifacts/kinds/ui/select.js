// @/components/ui/select: Select (value, defaultValue, onValueChange, open, onOpenChange, disabled, name),
// SelectTrigger (a role="combobox" button: Enter, Space or the arrows open the list), SelectValue (placeholder),
// SelectContent (a role="listbox" below the trigger: the arrows, Home, End and typed letters move, Enter or Space
// chooses, Escape or Tab closes, focus goes back to the trigger), SelectItem (value, disabled, textValue),
// SelectGroup, SelectLabel, SelectSeparator, SelectItemText, SelectScrollUpButton / SelectScrollDownButton (kept for
// the import: the list scrolls by itself).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null), Store = React.createContext(false);

  function Select(props) {
    var value = lib.useControllable(props.value, props.defaultValue, props.onValueChange);
    var open = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange);
    var labels = React.useRef({}), seen = React.useState(0), trigger = React.useRef(null), focusAt = React.useRef("selected");
    var base = React.useId();
    var context = {
      value: value[0], choose: value[1], open: !!open[0] && !props.disabled, setOpen: open[1], disabled: !!props.disabled,
      trigger: trigger, focusAt: focusAt, list: base + "list", labels: labels.current,
      label: function (key, text) {
        if (labels.current[key] === text) return;
        labels.current[key] = text;
        seen[1](function (n) { return n + 1; });
      }
    };
    return h(Ctx.Provider, { value: context }, props.children,
      props.name ? h("input", { type: "hidden", name: props.name, value: value[0] == null ? "" : value[0] }) : null);
  }

  function close(context) {
    context.setOpen(false);
    lib.focus(context.trigger.current);
  }

  var SelectTrigger = React.forwardRef(function SelectTrigger(props, ref) {
    var context = React.useContext(Ctx), merged = lib.useMergedRef(ref, context.trigger);
    function show(at) { context.focusAt.current = at; context.setOpen(true); }
    return h("button", Object.assign(lib.without(props, ["asChild", "size"]), {
      ref: merged, type: "button", role: "combobox", "aria-haspopup": "listbox", "aria-expanded": context.open,
      "aria-controls": context.open ? context.list : undefined, "aria-autocomplete": "none",
      disabled: context.disabled || props.disabled, "data-state": context.open ? "open" : "closed",
      "data-placeholder": context.value == null || context.value === "" ? "" : undefined,
      className: lib.cn("cui-select-trigger cui-ring", props.size === "sm" && "cui-select-sm", props.className),
      onClick: lib.chain(props.onClick, function () { if (context.open) context.setOpen(false); else show("selected"); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) {
        var at = { ArrowDown: "selected", ArrowUp: "selected", Enter: "selected", " ": "selected" }[event.key];
        if (!at || context.open) return;
        event.preventDefault();
        show(at);
      })
    }), h("span", { className: "cui-select-value" }, props.children), h(lib.Icon, { name: "chevronDown", className: "cui-select-chevron" }));
  });

  function SelectValue(props) {
    var context = React.useContext(Ctx), chosen = context.value != null && context.value !== "";
    var text = chosen ? (context.labels[context.value] !== undefined ? context.labels[context.value] : context.value) : null;
    return h("span", { className: lib.cn(!chosen && "cui-select-placeholder", props.className) },
      chosen ? (props.children || text) : props.placeholder || "");
  }

  var SelectContent = React.forwardRef(function SelectContent(props, ref) {
    var context = React.useContext(Ctx), own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    var memory = React.useRef({});
    lib.usePlace(context.open, context.trigger, own, {
      side: props.side || "bottom", align: props.align || "start", sideOffset: props.sideOffset, matchWidth: true
    });
    lib.useLayer(context.open, function () { return [own.current, context.trigger.current]; }, function (why) {
      if (why === "escape") close(context); else context.setOpen(false);
    });
    React.useLayoutEffect(function () {
      if (!context.open || !own.current) return;
      var options = enabled(own.current);
      var chosen = own.current.querySelector("[role=option][aria-selected=true]");
      lib.focus(chosen && options.indexOf(chosen) >= 0 ? chosen : options[0] || own.current);
    }, [context.open]);
    if (!context.open) {               // the items still say their labels (SelectValue shows the chosen one's)
      return h(Store.Provider, { value: true }, h("div", { hidden: true }, props.children));
    }
    function onKeyDown(event) {
      var options = enabled(own.current), at = options.indexOf(document.activeElement), next = -1;
      if (event.key === "Tab") { event.preventDefault(); close(context); return; }
      var typing = memory.current.text && Date.now() - memory.current.time < 700;
      if (event.key === "Enter" || (event.key === " " && !typing)) {
        event.preventDefault();
        if (at >= 0) options[at].click();
        return;
      }
      next = lib.step(event.key, at, options.length, "vertical", false);
      if (next < 0) next = lib.typeahead(memory.current, event.key, options, at);
      if (next < 0) return;
      event.preventDefault();
      lib.focus(options[next]);
      options[next].scrollIntoView({ block: "nearest" });
    }
    return h(lib.Portal, null, h("div", Object.assign(lib.without(props, ["position", "side", "align", "sideOffset"]), {
      ref: merged, id: context.list, role: "listbox", tabIndex: -1, "data-state": "open",
      className: lib.cn("cui-float cui-select-content", props.className), onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
    }), props.children));
  });

  function enabled(list) {
    return Array.prototype.slice.call(list.querySelectorAll("[role=option]:not([aria-disabled=true])"));
  }

  var SelectItem = React.forwardRef(function SelectItem(props, ref) {
    var context = React.useContext(Ctx), stored = React.useContext(Store), own = React.useRef(null);
    var merged = lib.useMergedRef(ref, own), selected = context.value === props.value;
    React.useLayoutEffect(function () {
      var text = own.current && own.current.querySelector("[data-cui-text]");
      context.label(props.value, props.textValue || (text ? text.textContent : ""));
    });
    return h("div", Object.assign(lib.without(props, ["value", "textValue", "disabled", "children"]), {
      ref: merged, role: stored ? undefined : "option", "aria-selected": stored ? undefined : selected,
      "aria-disabled": props.disabled || undefined, tabIndex: -1, "data-state": selected ? "checked" : "unchecked",
      "data-disabled": props.disabled ? "" : undefined, "data-label": props.textValue,
      className: lib.cn("cui-select-item", props.className),
      onClick: lib.chain(props.onClick, function () {
        if (props.disabled) return;
        context.choose(props.value);
        close(context);
      }),
      onMouseMove: function (event) { if (!props.disabled && document.activeElement !== event.currentTarget) lib.focus(event.currentTarget); }
    }), h("span", { className: "cui-select-check", "aria-hidden": "true" }, selected ? h(lib.Icon, { name: "check", size: 14 }) : null),
    h("span", { "data-cui-text": "" }, props.children));
  });

  function SelectItemText(props) { return h(React.Fragment, null, props.children); }
  function Nothing() { return null; }

  lib.define("select", {
    Select: Select, SelectTrigger: SelectTrigger, SelectValue: SelectValue, SelectContent: SelectContent,
    SelectItem: SelectItem, SelectItemText: SelectItemText,
    SelectGroup: lib.styled("div", "cui-select-group", "SelectGroup", { role: "group" }),
    SelectLabel: lib.styled("div", "cui-select-label", "SelectLabel"),
    SelectSeparator: lib.styled("div", "cui-select-separator", "SelectSeparator", { "aria-hidden": "true" }),
    SelectScrollUpButton: Nothing, SelectScrollDownButton: Nothing
  });
})(window.CarlEgidUI.lib);
