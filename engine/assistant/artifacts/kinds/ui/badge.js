// @/components/ui/badge: Badge (variant default | secondary | destructive | outline, asChild) and badgeVariants.
(function (lib) {
  "use strict";
  var React = window.React;
  var VARIANTS = ["default", "secondary", "destructive", "outline"];
  function badgeVariants(options) {
    var o = options || {};
    return lib.cn("cui-badge", "cui-badge-" + (VARIANTS.indexOf(o.variant) >= 0 ? o.variant : "default"), o.className);
  }
  var Badge = React.forwardRef(function Badge(props, ref) {
    return lib.h(lib.tag(props.asChild, "span"), Object.assign(lib.without(props, ["variant", "asChild"]), {
      ref: ref, className: badgeVariants({ variant: props.variant, className: props.className })
    }));
  });
  lib.define("badge", { Badge: Badge, badgeVariants: badgeVariants });
})(window.CarlEgidUI.lib);
