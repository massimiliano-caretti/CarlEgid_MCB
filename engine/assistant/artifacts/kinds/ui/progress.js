// @/components/ui/progress: Progress (value 0..max, max 100; no value = indeterminate), a role="progressbar".
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var Progress = React.forwardRef(function Progress(props, ref) {
    var max = props.max > 0 ? props.max : 100, known = typeof props.value === "number" && isFinite(props.value);
    var value = known ? Math.min(max, Math.max(0, props.value)) : null, share = known ? (value / max) * 100 : 0;
    return h("div", Object.assign(lib.without(props, ["value", "max", "getValueLabel"]), {
      ref: ref, role: "progressbar", "aria-valuemin": 0, "aria-valuemax": max,
      "aria-valuenow": known ? value : undefined,
      "aria-valuetext": known && props.getValueLabel ? props.getValueLabel(value, max) : undefined,
      "data-state": !known ? "indeterminate" : value >= max ? "complete" : "loading",
      className: lib.cn("cui-progress", props.className)
    }), h("div", {
      className: lib.cn("cui-progress-bar", !known && "cui-progress-busy"),
      style: known ? { transform: "translateX(-" + (100 - share) + "%)" } : undefined
    }));
  });
  lib.define("progress", { Progress: Progress });
})(window.CarlEgidUI.lib);
