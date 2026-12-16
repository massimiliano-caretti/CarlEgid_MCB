// @/components/ui/command: Command (cmdk's props: value, onValueChange, filter, shouldFilter, loop, label),
// CommandInput (a search field with its icon), CommandList, CommandEmpty, CommandGroup (heading), CommandItem
// (onSelect, value, keywords, disabled), CommandShortcut, CommandSeparator and CommandDialog (open, onOpenChange; a
// command menu in the dialog, named by title, "Search" in the page's language unless given), shadcn/ui's command
// menu on the vendored cmdk. Typing filters and ranks the items, the Up / Down arrows (Home / End) move the active one
// (aria-activedescendant on the field), Enter picks it.
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, cmdk = window.Cmdk;
  var SEARCH = "m21 21-4.34-4.34M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16z";

  function wrap(Base, className, slot) {
    var Component = React.forwardRef(function (props, ref) {
      return h(Base, Object.assign({}, props, { ref: ref, "data-slot": slot, className: lib.cn(className, props.className) }));
    });
    return Component;
  }

  var Command = wrap(cmdk.Command, "cui-command", "command");

  var CommandInput = React.forwardRef(function CommandInput(props, ref) {
    return h("div", { className: "cui-command-search", "data-slot": "command-input-wrapper" },
      h("svg", {
        className: "cui-icon", viewBox: "0 0 24 24", width: 16, height: 16, fill: "none", stroke: "currentColor",
        strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round", "aria-hidden": "true", focusable: "false"
      }, h("path", { d: SEARCH })),
      h(cmdk.CommandInput, Object.assign({}, props, {
        ref: ref, "data-slot": "command-input", className: lib.cn("cui-command-input", props.className)
      })));
  });

  var CommandShortcut = lib.styled("span", "cui-command-shortcut", "CommandShortcut");

  function CommandDialog(props) {
    var d = lib.dialog, Content = window.CarlEgidUI.dialog.DialogContent, Title = window.CarlEgidUI.dialog.DialogTitle;
    var Description = window.CarlEgidUI.dialog.DialogDescription;
    var rest = lib.without(props, ["title", "description", "children", "className", "showCloseButton", "open",
      "defaultOpen", "onOpenChange", "commandProps"]);
    return h(d.Dialog, { open: props.open, defaultOpen: props.defaultOpen, onOpenChange: props.onOpenChange },
      h(Content, { className: lib.cn("cui-command-dialog", props.className), showCloseButton: props.showCloseButton },
        h(Title, { className: "cui-sr" }, props.title || lib.t("Search")),
        props.description ? h(Description, { className: "cui-sr" }, props.description) : null,
        h(Command, Object.assign({}, rest, props.commandProps), props.children)));
  }

  lib.define("command", {
    Command: Command, CommandDialog: CommandDialog, CommandInput: CommandInput,
    CommandList: wrap(cmdk.CommandList, "cui-command-list", "command-list"),
    CommandEmpty: wrap(cmdk.CommandEmpty, "cui-command-empty", "command-empty"),
    CommandGroup: wrap(cmdk.CommandGroup, "cui-command-group", "command-group"),
    CommandItem: wrap(cmdk.CommandItem, "cui-command-item", "command-item"),
    CommandSeparator: wrap(cmdk.CommandSeparator, "cui-command-separator", "command-separator"),
    CommandShortcut: CommandShortcut
  });
})(window.CarlEgidUI.lib);
