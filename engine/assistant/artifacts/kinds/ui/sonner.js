// @/components/ui/sonner: Toaster (sonner's props: position, richColors, closeButton, expand, duration, visibleToasts,
// toastOptions) in the page's theme (light, dark or the system's) and toast (sonner's: toast("Saved"),
// toast.success, toast.error, toast.promise, toast.dismiss), shadcn/ui's toaster on the vendored sonner. The region and
// the close buttons are named in the page's language; Alt+T moves the focus to the toasts.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, sonner = window.Sonner;

  function theme() {
    var chosen = document.documentElement.getAttribute("data-theme");
    return chosen === "light" || chosen === "dark" ? chosen : "system";
  }

  var Toaster = React.forwardRef(function Toaster(props, ref) {
    var options = Object.assign({ closeButtonAriaLabel: lib.t("Close") }, props.toastOptions);
    return h(sonner.Toaster, Object.assign({ theme: theme(), containerAriaLabel: lib.t("Notifications") }, props, {
      ref: ref, className: lib.cn("cui-toaster", props.className), toastOptions: options,
      style: Object.assign({
        "--normal-bg": "var(--surface)", "--normal-text": "var(--ink)", "--normal-border": "var(--border)",
        "--border-radius": "var(--cui-radius)"
      }, props.style)
    }));
  });

  lib.define("sonner", { Toaster: Toaster, toast: sonner.toast });
})(window.CarlEgidUI.lib);
