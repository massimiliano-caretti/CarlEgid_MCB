// @/components/ui/alert-dialog: AlertDialog, AlertDialogTrigger, AlertDialogContent (role="alertdialog": a press
// outside does not close it, Escape does), AlertDialogHeader, AlertDialogFooter, AlertDialogTitle,
// AlertDialogDescription, AlertDialogAction (a button that closes it), AlertDialogCancel (an outline one, focused
// first), AlertDialogPortal and AlertDialogOverlay (kept for the import). Built on dialog.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, d = lib.dialog, variants = window.CarlEgidUI.button.buttonVariants;

  function closer(variant, first) {
    return React.forwardRef(function (props, ref) {
      var dialog = d.use();
      return h(lib.tag(props.asChild, "button"), Object.assign({ "data-autofocus": first ? "" : undefined }, lib.without(props, ["asChild"]), {
        ref: ref, type: props.asChild ? undefined : "button",
        className: variants({ variant: variant, className: props.className }),
        onClick: lib.chain(props.onClick, function () { dialog.setOpen(false); })
      }));
    });
  }

  lib.define("alert-dialog", {
    AlertDialog: d.Dialog, AlertDialogTrigger: d.Trigger, AlertDialogPortal: window.CarlEgidUI.dialog.DialogPortal,
    AlertDialogOverlay: window.CarlEgidUI.dialog.DialogOverlay,
    AlertDialogContent: d.body({ role: "alertdialog", className: "cui-dialog", outside: false, close: false }),
    AlertDialogHeader: lib.styled("div", "cui-dialog-header", "AlertDialogHeader"),
    AlertDialogFooter: lib.styled("div", "cui-dialog-footer", "AlertDialogFooter"),
    AlertDialogTitle: d.part("title", "h2", "cui-dialog-title"),
    AlertDialogDescription: d.part("description", "p", "cui-dialog-description"),
    AlertDialogAction: closer("default", false), AlertDialogCancel: closer("outline", true)
  });
})(window.CarlEgidUI.lib);
