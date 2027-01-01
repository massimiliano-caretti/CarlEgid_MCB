// @/components/ui/separator: Separator (orientation horizontal | vertical; decorative, the default, hides it from
// screen readers, decorative={false} makes it a role="separator").
(function (lib) {
  "use strict";
  var React = window.React;
  var Separator = React.forwardRef(function Separator(props, ref) {
    var vertical = props.orientation === "vertical", decorative = props.decorative !== false;
    return lib.h("div", Object.assign(lib.without(props, ["orientation", "decorative"]), {
      ref: ref, role: decorative ? "none" : "separator",
      "aria-orientation": decorative || !vertical ? undefined : "vertical",
      "data-orientation": vertical ? "vertical" : "horizontal",
      className: lib.cn("cui-separator", vertical ? "cui-separator-v" : "cui-separator-h", props.className)
    }));
  });
  lib.define("separator", { Separator: Separator });
})(window.CarlEgidUI.lib);
