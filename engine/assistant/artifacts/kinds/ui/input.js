// @/components/ui/input: Input (every <input> prop; aria-invalid shows the error colour).
(function (lib) {
  "use strict";
  var React = window.React;
  var Input = React.forwardRef(function Input(props, ref) {
    return lib.h("input", Object.assign({}, props, {
      ref: ref, type: props.type || "text", className: lib.cn("cui-input cui-field", props.className)
    }));
  });
  lib.define("input", { Input: Input });
})(window.CarlEgidUI.lib);
