// @/components/ui/avatar: Avatar, AvatarImage (shown once it has loaded), AvatarFallback (initials or an icon until
// then, or when the picture fails; delayMs waits before showing it).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Status = React.createContext(null);

  var Avatar = React.forwardRef(function Avatar(props, ref) {
    var state = React.useState("idle");
    return h(Status.Provider, { value: state },
      h("span", Object.assign({}, props, { ref: ref, className: lib.cn("cui-avatar", props.className) })));
  });

  var AvatarImage = React.forwardRef(function AvatarImage(props, ref) {
    var status = React.useContext(Status) || [null, function () {}], set = status[1], src = props.src;
    React.useLayoutEffect(function () {
      if (!src) { set("error"); return undefined; }
      var image = new Image(), live = true;
      set("loading");
      image.onload = function () { if (live) set("loaded"); };
      image.onerror = function () { if (live) set("error"); };
      image.src = src;
      return function () { live = false; };
    }, [src]);
    if (status[0] !== "loaded") return null;
    return h("img", Object.assign({ alt: "" }, props, { ref: ref, className: lib.cn("cui-avatar-image", props.className) }));
  });

  var AvatarFallback = React.forwardRef(function AvatarFallback(props, ref) {
    var status = React.useContext(Status) || ["error"], delay = props.delayMs;
    var shown = React.useState(!delay);
    React.useEffect(function () {
      if (!delay) return undefined;
      var timer = setTimeout(function () { shown[1](true); }, delay);
      return function () { clearTimeout(timer); };
    }, [delay]);
    if (status[0] === "loaded" || !shown[0]) return null;
    return h("span", Object.assign(lib.without(props, ["delayMs"]), {
      ref: ref, className: lib.cn("cui-avatar-fallback", props.className)
    }));
  });

  lib.define("avatar", { Avatar: Avatar, AvatarImage: AvatarImage, AvatarFallback: AvatarFallback });
})(window.CarlEgidUI.lib);
