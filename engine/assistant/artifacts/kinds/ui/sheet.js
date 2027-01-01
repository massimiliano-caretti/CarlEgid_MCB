// @/components/ui/sheet: Sheet, SheetTrigger, SheetContent (a dialog sliding in from side right | left | top |
// bottom, with its Close button), SheetHeader, SheetFooter, SheetTitle, SheetDescription, SheetClose, SheetPortal and
// SheetOverlay (kept for the import). Built on dialog: the same focus and keyboard rules.
(function (lib) {
  "use strict";
  var d = lib.dialog, dialog = window.CarlEgidUI.dialog, SIDES = ["right", "left", "top", "bottom"];
  lib.define("sheet", {
    Sheet: d.Dialog, SheetTrigger: d.Trigger, SheetClose: d.Close, SheetPortal: dialog.DialogPortal,
    SheetOverlay: dialog.DialogOverlay,
    SheetContent: d.body({ role: "dialog", outside: true, close: true, className: function (props) {
      return "cui-sheet cui-sheet-" + (SIDES.indexOf(props.side) >= 0 ? props.side : "right");
    } }),
    SheetHeader: lib.styled("div", "cui-sheet-header", "SheetHeader"),
    SheetFooter: lib.styled("div", "cui-sheet-footer", "SheetFooter"),
    SheetTitle: d.part("title", "h2", "cui-dialog-title"),
    SheetDescription: d.part("description", "p", "cui-dialog-description")
  });
})(window.CarlEgidUI.lib);
