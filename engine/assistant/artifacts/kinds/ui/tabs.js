// @/components/ui/tabs: Tabs (value, defaultValue, onValueChange, orientation, activationMode automatic | manual),
// TabsList (role tablist), TabsTrigger (role tab, value), TabsContent (role tabpanel, value). One Tab stop in the
// list: the arrows move between the tabs (and show them, unless activationMode="manual"), Home and End to the ends.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null);

  var Tabs = React.forwardRef(function Tabs(props, ref) {
    var state = lib.useControllable(props.value, props.defaultValue, props.onValueChange);
    var base = React.useId(), orientation = props.orientation === "vertical" ? "vertical" : "horizontal";
    var context = { value: state[0], set: state[1], base: base, orientation: orientation,
      manual: props.activationMode === "manual" };
    return h(Ctx.Provider, { value: context }, h("div", Object.assign(lib.without(props, ["value", "defaultValue",
      "onValueChange", "orientation", "activationMode", "dir"]), {
      ref: ref, "data-orientation": orientation, className: lib.cn("cui-tabs", props.className)
    })));
  });

  function ids(context, value) {
    var part = lib.idPart(value);
    return { tab: context.base + "tab-" + part, panel: context.base + "panel-" + part };
  }

  var TabsList = React.forwardRef(function TabsList(props, ref) {
    var context = React.useContext(Ctx) || {}, own = React.useRef(null), merged = lib.useMergedRef(ref, own);
    React.useLayoutEffect(function () {
      lib.rove(own.current, "[role=tab]", "[role=tablist]", "[aria-selected=true]");
    });
    function onKeyDown(event) {
      var tabs = lib.items(own.current, "[role=tab]", "[role=tablist]").filter(function (node) { return !node.disabled; });
      var next = lib.step(event.key, tabs.indexOf(document.activeElement), tabs.length, context.orientation, true);
      if (next < 0 || tabs.indexOf(document.activeElement) < 0) return;
      event.preventDefault();
      lib.focus(tabs[next]);
      if (!context.manual) context.set(tabs[next].getAttribute("data-value"));
    }
    return h("div", Object.assign(lib.without(props, ["loop"]), {
      ref: merged, role: "tablist", "aria-orientation": context.orientation,
      className: lib.cn("cui-tabs-list", props.className), onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
    }));
  });

  var TabsTrigger = React.forwardRef(function TabsTrigger(props, ref) {
    var context = React.useContext(Ctx) || {}, selected = context.value === props.value, id = ids(context, props.value);
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["value", "asChild"]), {
      ref: ref, type: props.asChild ? undefined : "button", role: "tab", id: id.tab, "aria-selected": selected,
      "aria-controls": id.panel, "data-state": selected ? "active" : "inactive", "data-value": props.value,
      className: lib.cn("cui-tabs-trigger cui-ring", props.className),
      onClick: lib.chain(props.onClick, function () { if (!props.disabled) context.set(props.value); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) {
        if (context.manual && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); context.set(props.value); }
      })
    }));
  });

  var TabsContent = React.forwardRef(function TabsContent(props, ref) {
    var context = React.useContext(Ctx) || {}, selected = context.value === props.value, id = ids(context, props.value);
    if (!selected && !props.forceMount) return null;
    return h("div", Object.assign(lib.without(props, ["value", "forceMount"]), {
      ref: ref, role: "tabpanel", id: id.panel, "aria-labelledby": id.tab, tabIndex: 0, hidden: !selected,
      "data-state": selected ? "active" : "inactive", className: lib.cn("cui-tabs-content cui-ring", props.className)
    }));
  });

  lib.define("tabs", { Tabs: Tabs, TabsList: TabsList, TabsTrigger: TabsTrigger, TabsContent: TabsContent });
})(window.CarlEgidUI.lib);
