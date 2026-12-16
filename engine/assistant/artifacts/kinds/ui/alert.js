// @/components/ui/alert: Alert (role alert, variant default | destructive), AlertTitle, AlertDescription.
(function (lib) {
  "use strict";
  var React = window.React;
  var Alert = React.forwardRef(function Alert(props, ref) {
    var variant = props.variant === "destructive" ? "destructive" : "default";
    return lib.h("div", Object.assign({ role: "alert" }, lib.without(props, ["variant"]), {
      ref: ref, className: lib.cn("cui-alert", "cui-alert-" + variant, props.className)
    }));
  });
  lib.define("alert", {
    Alert: Alert,
    AlertTitle: lib.styled("h5", "cui-alert-title", "AlertTitle"),
    AlertDescription: lib.styled("div", "cui-alert-description", "AlertDescription")
  });
})(window.CarlEgidUI.lib);
