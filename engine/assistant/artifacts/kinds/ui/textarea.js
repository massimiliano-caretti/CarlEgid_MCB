// @/components/ui/textarea: Textarea (every <textarea> prop).
(function (lib) {
  "use strict";
  var React = window.React;
  var Textarea = React.forwardRef(function Textarea(props, ref) {
    return lib.h("textarea", Object.assign({}, props, {
      ref: ref, className: lib.cn("cui-textarea cui-field", props.className)
    }));
  });
  lib.define("textarea", { Textarea: Textarea });
})(window.CarlEgidUI.lib);
