// @/components/ui/dialog: Dialog (open, defaultOpen, onOpenChange), DialogTrigger (asChild), DialogContent (a modal
// role="dialog": focus moves in and stays in with Tab / Shift+Tab, Escape or a press outside closes it and focus goes
// back to what opened it; the rest of the page is inert meanwhile; showCloseButton={false} hides its Close button),
// DialogHeader, DialogFooter, DialogTitle (names it), DialogDescription (describes it), DialogClose (asChild),
// DialogPortal and DialogOverlay (kept for the import: DialogContent brings both). alert-dialog and sheet build on
// it (lib.dialog).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Ctx = React.createContext(null);

  function Dialog(props) {
    var state = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange);
    var parts = React.useState({}), trigger = React.useRef(null), base = React.useId();
    var context = React.useMemo(function () {
      return {
        open: !!state[0], setOpen: state[1], trigger: trigger, parts: parts[0],
        ids: { content: base + "content", title: base + "title", description: base + "description" },
        has: function (part, present) {
          parts[1](function (now) {
            if (!!now[part] === present) return now;
            var next = Object.assign({}, now);
            next[part] = present;
            return next;
          });
        }
      };
    }, [state[0], parts[0]]);
    return h(Ctx.Provider, { value: context }, props.children);
  }

  var NONE = { open: false, setOpen: function () {}, trigger: {}, ids: {}, parts: {}, has: function () {} };
  function useDialog() { return React.useContext(Ctx) || NONE; }

  var DialogTrigger = React.forwardRef(function DialogTrigger(props, ref) {
    var dialog = useDialog(), merged = lib.useMergedRef(ref, dialog.trigger);
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: merged, type: props.asChild ? undefined : "button", "aria-haspopup": "dialog", "aria-expanded": dialog.open,
      "aria-controls": dialog.open ? dialog.ids.content : undefined, "data-state": dialog.open ? "open" : "closed",
      onClick: lib.chain(props.onClick, function () { dialog.setOpen(true); })
    }));
  });

  var DialogClose = React.forwardRef(function DialogClose(props, ref) {
    var dialog = useDialog();
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: ref, type: props.asChild ? undefined : "button",
      onClick: lib.chain(props.onClick, function () { dialog.setOpen(false); })
    }));
  });

  // false when the component's handler (onEscapeKeyDown, onInteractOutside) called preventDefault()
  function allowed(handler) {
    if (typeof handler !== "function") return true;
    var event = { defaultPrevented: false, preventDefault: function () { event.defaultPrevented = true; } };
    handler(event);
    return !event.defaultPrevented;
  }

  // the modal box: role, classes, whether a press outside closes it, its Close button
  function body(options) {
    return React.forwardRef(function (props, ref) {
      var dialog = useDialog(), own = React.useRef(null), merged = lib.useMergedRef(ref, own);
      var open = dialog.open || !!props.forceMount;
      var showClose = props.showCloseButton !== undefined ? props.showCloseButton : options.close;
      lib.useLayer(dialog.open, function () { return [own.current]; }, function (why) {
        if (!allowed(why === "escape" ? props.onEscapeKeyDown : props.onInteractOutside)) return;
        dialog.setOpen(false);
      }, { outside: options.outside, modal: true });

      React.useEffect(function () {
        if (!dialog.open || !own.current) return undefined;
        var node = own.current, wrapper = node.closest("[data-cui-portal]") || node, before = document.activeElement;
        var made = [];
        Array.prototype.forEach.call(document.body.children, function (element) {
          if (element === wrapper || element.inert || element.tagName === "SCRIPT" || element.contains(wrapper)) return;
          element.inert = true;
          made.push(element);
        });
        var overflow = document.body.style.overflow;
        document.body.style.overflow = "hidden";
        var first = lib.tabbables(node).filter(function (item) { return !item.hasAttribute("data-cui-close"); })[0];
        if (!node.contains(document.activeElement)) lib.focus(node.querySelector("[data-autofocus]") || first || node);
        return function () {
          made.forEach(function (element) { element.inert = false; });
          document.body.style.overflow = overflow;
          var back = dialog.trigger.current && dialog.trigger.current.isConnected ? dialog.trigger.current : before;
          if (back && back.isConnected) lib.focus(back);
        };
      }, [dialog.open]);

      function onKeyDown(event) {
        if (event.key !== "Tab" || event.defaultPrevented) return;      // a popup inside handled it
        var list = lib.tabbables(own.current);
        if (!list.length) { event.preventDefault(); return; }
        var first = list[0], last = list[list.length - 1], active = document.activeElement;
        if (event.shiftKey && (active === first || active === own.current)) { event.preventDefault(); lib.focus(last); }
        else if (!event.shiftKey && active === last) { event.preventDefault(); lib.focus(first); }
      }

      if (!open) return null;
      var className = typeof options.className === "function" ? options.className(props) : options.className;
      return h(lib.Portal, null, h("div", { "data-cui-portal": "" },
        h("div", { className: "cui-overlay", "data-state": "open", "aria-hidden": "true" }),
        h("div", Object.assign(lib.without(props, ["forceMount", "showCloseButton", "onEscapeKeyDown",
          "onInteractOutside", "onOpenAutoFocus", "onCloseAutoFocus", "onPointerDownOutside", "side", "children"]), {
          ref: merged, role: options.role, id: dialog.ids.content, tabIndex: -1, "aria-modal": "true",
          "aria-labelledby": dialog.parts.title ? dialog.ids.title : undefined,
          "aria-describedby": dialog.parts.description ? dialog.ids.description : undefined,
          "data-state": "open", className: lib.cn(className, props.className), onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
        }), props.children, showClose ? h("button", {
          type: "button", className: "cui-dialog-close cui-ring", "data-cui-close": "",
          onClick: function () { dialog.setOpen(false); }
        }, h(lib.Icon, { name: "x" }), h("span", { className: "cui-sr" }, lib.t("Close"))) : null)));
    });
  }

  function part(name, tagName, className) {
    return React.forwardRef(function (props, ref) {
      var dialog = useDialog();
      React.useLayoutEffect(function () {
        dialog.has(name, true);
        return function () { dialog.has(name, false); };
      }, []);
      return h(lib.tag(props.asChild, tagName), Object.assign(lib.without(props, ["asChild"]), {
        ref: ref, id: dialog.ids[name], className: lib.cn(className, props.className)
      }));
    });
  }

  function Passing(props) { return props.children === undefined ? null : h(React.Fragment, null, props.children); }
  function Nothing() { return null; }

  lib.dialog = { Dialog: Dialog, Trigger: DialogTrigger, Close: DialogClose, body: body, part: part, use: useDialog };
  lib.define("dialog", {
    Dialog: Dialog, DialogTrigger: DialogTrigger, DialogClose: DialogClose, DialogPortal: Passing,
    DialogOverlay: Nothing,
    DialogContent: body({ role: "dialog", className: "cui-dialog", outside: true, close: true }),
    DialogHeader: lib.styled("div", "cui-dialog-header", "DialogHeader"),
    DialogFooter: lib.styled("div", "cui-dialog-footer", "DialogFooter"),
    DialogTitle: part("title", "h2", "cui-dialog-title"),
    DialogDescription: part("description", "p", "cui-dialog-description")
  });
})(window.CarlEgidUI.lib);
