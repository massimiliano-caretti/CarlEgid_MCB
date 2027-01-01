// @/components/ui/button: Button (variant default | destructive | outline | secondary | ghost | link, size default |
// sm | lg | icon, asChild) and buttonVariants({ variant, size, className }) for a link styled as a button.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h;
  var VARIANTS = ["default", "destructive", "outline", "secondary", "ghost", "link"];
  var SIZES = ["default", "sm", "lg", "icon"];

  function buttonVariants(options) {
    var o = options || {};
    var variant = VARIANTS.indexOf(o.variant) >= 0 ? o.variant : "default";
    var size = SIZES.indexOf(o.size) >= 0 ? o.size : "default";
    return lib.cn("cui-btn cui-ring", "cui-btn-" + variant, "cui-btn-size-" + size, o.className);
  }

  var Button = React.forwardRef(function Button(props, ref) {
    var rest = lib.without(props, ["variant", "size", "asChild", "className"]);
    var Tag = lib.tag(props.asChild, "button");
    if (!props.asChild && rest.type === undefined) rest.type = "button";
    return h(Tag, Object.assign(rest, {
      ref: ref, className: buttonVariants({ variant: props.variant, size: props.size, className: props.className })
    }));
  });

  lib.define("button", { Button: Button, buttonVariants: buttonVariants });
})(window.CarlEgidUI.lib);
