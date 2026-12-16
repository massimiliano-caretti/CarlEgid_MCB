// @/components/ui/accordion: Accordion (type single | multiple, collapsible, value, defaultValue, onValueChange,
// disabled), AccordionItem (value, disabled), AccordionTrigger (a button in a heading, aria-expanded; Arrow Up / Down,
// Home and End move between the triggers), AccordionContent (a region named by its trigger, hidden when closed).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Root = React.createContext(null), Item = React.createContext(null);

  var Accordion = React.forwardRef(function Accordion(props, ref) {
    var multiple = props.type === "multiple";
    var state = lib.useControllable(props.value, props.defaultValue !== undefined ? props.defaultValue : multiple ? [] : "",
      props.onValueChange);
    var own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    var open = multiple ? (Array.isArray(state[0]) ? state[0] : []) : state[0];
    var context = {
      disabled: !!props.disabled, root: own,
      isOpen: function (value) { return multiple ? open.indexOf(value) >= 0 : open === value; },
      locked: function (value) { return !multiple && !props.collapsible && open === value; },
      toggle: function (value) {
        if (multiple) state[1](open.indexOf(value) >= 0 ? open.filter(function (v) { return v !== value; }) : open.concat([value]));
        else if (open !== value) state[1](value);
        else if (props.collapsible) state[1]("");
      }
    };
    function onKeyDown(event) {
      var triggers = lib.items(own.current, "[data-cui-accordion]", "[data-cui-accordion-root]").filter(function (node) {
        return !node.disabled;
      });
      var at = triggers.indexOf(document.activeElement);
      if (at < 0) return;
      var next = lib.step(event.key, at, triggers.length, props.orientation === "horizontal" ? "horizontal" : "vertical", true);
      if (next < 0) return;
      event.preventDefault();
      lib.focus(triggers[next]);
    }
    return h(Root.Provider, { value: context }, h("div", Object.assign(lib.without(props, ["type", "collapsible", "value",
      "defaultValue", "onValueChange", "disabled", "orientation", "dir"]), {
      ref: merged, "data-cui-accordion-root": "", className: lib.cn("cui-accordion", props.className),
      onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
    })));
  });

  var AccordionItem = React.forwardRef(function AccordionItem(props, ref) {
    var root = React.useContext(Root), base = React.useId(), open = root.isOpen(props.value);
    var context = { value: props.value, open: open, disabled: root.disabled || !!props.disabled,
      trigger: base + "trigger", content: base + "content" };
    return h(Item.Provider, { value: context }, h("div", Object.assign(lib.without(props, ["value", "disabled"]), {
      ref: ref, "data-state": open ? "open" : "closed", className: lib.cn("cui-accordion-item", props.className)
    })));
  });

  var AccordionTrigger = React.forwardRef(function AccordionTrigger(props, ref) {
    var root = React.useContext(Root), item = React.useContext(Item), locked = root.locked(item.value);
    return h("h3", { className: "cui-accordion-heading" }, h("button", Object.assign(lib.without(props, ["children", "asChild"]), {
      ref: ref, type: "button", id: item.trigger, "aria-expanded": item.open, "aria-controls": item.content,
      "aria-disabled": locked || undefined, disabled: item.disabled, "data-cui-accordion": "",
      "data-state": item.open ? "open" : "closed", className: lib.cn("cui-accordion-trigger cui-ring", props.className),
      onClick: lib.chain(props.onClick, function () { root.toggle(item.value); })
    }), props.children, h(lib.Icon, { name: "chevronDown", className: "cui-accordion-chevron" })));
  });

  var AccordionContent = React.forwardRef(function AccordionContent(props, ref) {
    var item = React.useContext(Item);
    return h("div", Object.assign(lib.without(props, ["children", "forceMount", "className"]), {
      ref: ref, role: "region", id: item.content, "aria-labelledby": item.trigger, hidden: !item.open,
      "data-state": item.open ? "open" : "closed", className: "cui-accordion-content"
    }), h("div", { className: lib.cn("cui-accordion-inner", props.className) }, props.children));
  });

  lib.define("accordion", { Accordion: Accordion, AccordionItem: AccordionItem, AccordionTrigger: AccordionTrigger,
    AccordionContent: AccordionContent });
})(window.CarlEgidUI.lib);
