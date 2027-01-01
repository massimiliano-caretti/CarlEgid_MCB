// @/components/ui/resizable: ResizablePanelGroup (orientation, or direction as older shadcn/ui code writes it:
// horizontal | vertical; onLayout gets the sizes in percent, onLayoutChange the library's layout), ResizablePanel
// (defaultSize, minSize, maxSize, collapsedSize: a number is a percentage, as in shadcn/ui's examples, a string keeps
// its unit ("240px"); collapsible, onResize, panelRef) and ResizableHandle (withHandle shows a grip), shadcn/ui's
// resizable panels on the vendored react-resizable-panels. A handle is a focusable separator named in the page's
// language, with its value in percent: the arrows move it, Home / End to the ends, Enter collapses a collapsible panel.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, panels = window.ReactResizablePanels, Orientation = React.createContext("horizontal");
  var SIZES = ["defaultSize", "minSize", "maxSize", "collapsedSize", "collapsedThreshold"];
  var GRIP = [[9, 5], [9, 12], [9, 19], [15, 5], [15, 12], [15, 19]];

  var ResizablePanelGroup = React.forwardRef(function ResizablePanelGroup(props, ref) {
    var orientation = (props.orientation || props.direction) === "vertical" ? "vertical" : "horizontal";
    var rest = lib.without(props, ["direction", "orientation", "onLayout", "autoSaveId", "storage"]);
    if (props.onLayout && !rest.onLayoutChange) {
      rest.onLayoutChange = function (layout) {
        props.onLayout(Object.keys(layout).map(function (key) { return layout[key]; }));
      };
    }
    return h(Orientation.Provider, { value: orientation }, h(panels.Group, Object.assign(rest, {
      elementRef: lib.mergeRefs(ref, props.elementRef), orientation: orientation, "data-slot": "resizable-panel-group",
      "data-panel-group-direction": orientation, className: lib.cn("cui-resizable", props.className)
    })));
  });

  var ResizablePanel = React.forwardRef(function ResizablePanel(props, ref) {
    var rest = lib.without(props, ["order", "onCollapse", "onExpand"]);
    SIZES.forEach(function (key) { if (typeof rest[key] === "number") rest[key] = rest[key] + "%"; });
    return h(panels.Panel, Object.assign(rest, {
      elementRef: lib.mergeRefs(ref, props.elementRef), "data-slot": "resizable-panel"
    }));
  });

  var ResizableHandle = React.forwardRef(function ResizableHandle(props, ref) {
    var orientation = React.useContext(Orientation);
    var grip = props.withHandle ? h("div", { className: "cui-resizable-grip", "aria-hidden": "true" },
      h("svg", { viewBox: "0 0 24 24", width: 10, height: 10, fill: "currentColor", focusable: "false" },
        GRIP.map(function (at) { return h("circle", { key: at.join(), cx: at[0], cy: at[1], r: 1.6 }); }))) : props.children;
    return h(panels.Separator, Object.assign({ "aria-label": lib.t("Drag to resize") }, lib.without(props, ["withHandle"]), {
      elementRef: lib.mergeRefs(ref, props.elementRef), "data-slot": "resizable-handle",
      className: lib.cn("cui-resizable-handle", orientation === "vertical" ? "cui-resizable-handle-v" : "cui-resizable-handle-h",
        props.className)
    }), grip);
  });

  lib.define("resizable", {
    ResizablePanelGroup: ResizablePanelGroup, ResizablePanel: ResizablePanel, ResizableHandle: ResizableHandle
  });
})(window.CarlEgidUI.lib);
