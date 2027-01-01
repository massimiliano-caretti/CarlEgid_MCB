// @/components/ui/dropdown-menu: DropdownMenu (open, defaultOpen, onOpenChange), DropdownMenuTrigger (asChild; Enter,
// Space or Arrow Down open it on the first item, Arrow Up on the last), DropdownMenuContent (role="menu": the arrows,
// Home, End and typed letters move, Enter or Space chooses, Escape or Tab closes and focus goes back to the trigger),
// DropdownMenuItem (onSelect, disabled, inset, variant default | destructive, asChild), DropdownMenuCheckboxItem
// (checked, onCheckedChange), DropdownMenuRadioGroup (value, onValueChange) with DropdownMenuRadioItem (value),
// DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuShortcut, DropdownMenuGroup, DropdownMenuSub with
// DropdownMenuSubTrigger (Arrow Right or Enter opens it) and DropdownMenuSubContent (Arrow Left or Escape closes it),
// DropdownMenuPortal (kept for the import).
(function (lib) {
  "use strict";
  var React = window.React, h = lib.h, Root = React.createContext(null), Menu = React.createContext(null);
  var Radio = React.createContext(null);
  var ITEM = "[role=menuitem],[role=menuitemcheckbox],[role=menuitemradio]";

  function useMenu(props) {
    var state = lib.useControllable(props.open, props.defaultOpen || false, props.onOpenChange);
    var trigger = React.useRef(null), focusAt = React.useRef("first"), base = React.useId();
    return { open: !!state[0], setOpen: state[1], trigger: trigger, focusAt: focusAt, id: base + "menu", triggerId: base + "button" };
  }

  function DropdownMenu(props) {
    var menu = useMenu(props);
    return h(Root.Provider, { value: menu }, h(Menu.Provider, { value: menu }, props.children));
  }

  var DropdownMenuTrigger = React.forwardRef(function DropdownMenuTrigger(props, ref) {
    var menu = React.useContext(Menu), merged = lib.useMergedRef(ref, menu.trigger);
    function show(at) { menu.focusAt.current = at; menu.setOpen(true); }
    return h(lib.tag(props.asChild, "button"), Object.assign(lib.without(props, ["asChild"]), {
      ref: merged, type: props.asChild ? undefined : "button", id: menu.triggerId, "aria-haspopup": "menu",
      "aria-expanded": menu.open, "aria-controls": menu.open ? menu.id : undefined, "data-state": menu.open ? "open" : "closed",
      onClick: lib.chain(props.onClick, function () { if (menu.open) menu.setOpen(false); else show("menu"); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) {
        var at = { Enter: "first", " ": "first", ArrowDown: "first", ArrowUp: "last" }[event.key];
        if (!at) return;
        event.preventDefault();
        show(at);
      })
    }));
  });

  function menuItems(node) {
    return lib.items(node, ITEM, "[role=menu]").filter(function (item) { return item.getAttribute("aria-disabled") !== "true"; });
  }

  // the list of a menu or a sub-menu: placed, keyboard, focus on open
  function list(sub) {
    return React.forwardRef(function (props, ref) {
      var menu = React.useContext(Menu), root = React.useContext(Root), own = React.useRef(null);
      var merged = lib.useMergedRef(ref, own), memory = React.useRef({});
      lib.usePlace(menu.open, menu.trigger, own, sub ? { side: "right", align: "start", sideOffset: props.sideOffset == null ? 2 : props.sideOffset }
        : { side: props.side || "bottom", align: props.align || "center", sideOffset: props.sideOffset });
      lib.useLayer(menu.open, function () { return [own.current, menu.trigger.current]; }, function (why) {
        menu.setOpen(false);
        if (why === "escape") lib.focus(menu.trigger.current);
      });
      React.useLayoutEffect(function () {
        if (!menu.open || !own.current) return;
        var found = menuItems(own.current), at = menu.focusAt.current;
        lib.focus(at === "menu" ? own.current : at === "last" ? found[found.length - 1] : found[0] || own.current);
      }, [menu.open]);
      if (!menu.open) return null;
      function onKeyDown(event) {
        var found = menuItems(own.current), at = found.indexOf(document.activeElement);
        if (event.key === "Tab") {
          event.preventDefault();
          root.setOpen(false);
          lib.focus(root.trigger.current);
          return;
        }
        if (sub && event.key === "ArrowLeft") {
          event.preventDefault();
          event.stopPropagation();
          menu.setOpen(false);
          lib.focus(menu.trigger.current);
          return;
        }
        var next = lib.step(event.key, at, found.length, "vertical", true);
        if (next < 0 && event.key.length === 1 && event.key !== " ") next = lib.typeahead(memory.current, event.key, found, at);
        if (next >= 0) {
          event.preventDefault();
          lib.focus(found[next]);
        }
        if (sub && event.key !== "Escape") event.stopPropagation();
      }
      return h(lib.Portal, null, h("div", Object.assign(lib.without(props, ["side", "align", "sideOffset", "alignOffset",
        "loop", "forceMount"]), {
        ref: merged, role: "menu", id: menu.id, "aria-labelledby": menu.triggerId, "aria-orientation": "vertical",
        tabIndex: -1, "data-state": "open", className: lib.cn("cui-float cui-menu", props.className),
        onKeyDown: lib.chain(props.onKeyDown, onKeyDown)
      }), props.children));
    });
  }

  // an item: chosen with a click, Enter or Space; onSelect may call preventDefault() to keep the menu open
  function useItem(props, choose) {
    var root = React.useContext(Root);
    return {
      tabIndex: -1, "aria-disabled": props.disabled || undefined, "data-disabled": props.disabled ? "" : undefined,
      onClick: lib.chain(props.onClick, function (event) {
        if (props.disabled) { event.preventDefault(); return; }
        if (choose) choose();
        var select = { defaultPrevented: false, preventDefault: function () { select.defaultPrevented = true; } };
        if (props.onSelect) props.onSelect(select);
        if (select.defaultPrevented) return;
        root.setOpen(false);
        lib.focus(root.trigger.current);
      }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        event.currentTarget.click();
      }),
      onMouseMove: lib.chain(props.onMouseMove, function (event) {
        if (!props.disabled && document.activeElement !== event.currentTarget) lib.focus(event.currentTarget);
      })
    };
  }

  var OWN = ["onSelect", "disabled", "inset", "variant", "asChild", "checked", "onCheckedChange", "value", "textValue", "className"];

  var DropdownMenuItem = React.forwardRef(function DropdownMenuItem(props, ref) {
    return h(lib.tag(props.asChild, "div"), Object.assign(lib.without(props, OWN), useItem(props), {
      ref: ref, role: "menuitem", "data-label": props.textValue,
      className: lib.cn("cui-menu-item", props.inset && "cui-menu-inset", props.variant === "destructive" && "cui-menu-danger", props.className)
    }));
  });

  var DropdownMenuCheckboxItem = React.forwardRef(function DropdownMenuCheckboxItem(props, ref) {
    var checked = props.checked === true || props.checked === "indeterminate";
    var item = useItem(props, function () { if (props.onCheckedChange) props.onCheckedChange(!(props.checked === true)); });
    return h("div", Object.assign(lib.without(props, OWN.concat(["children"])), item, {
      ref: ref, role: "menuitemcheckbox", "aria-checked": props.checked === "indeterminate" ? "mixed" : !!props.checked,
      "data-state": checked ? "checked" : "unchecked", className: lib.cn("cui-menu-item cui-menu-inset", props.className)
    }), h("span", { className: "cui-menu-mark" }, checked ? h(lib.Icon, { name: props.checked === true ? "check" : "minus", size: 14 }) : null),
    props.children);
  });

  var DropdownMenuRadioGroup = React.forwardRef(function DropdownMenuRadioGroup(props, ref) {
    return h(Radio.Provider, { value: { value: props.value, set: props.onValueChange } },
      h("div", Object.assign(lib.without(props, ["value", "onValueChange"]), { ref: ref, role: "group" })));
  });

  var DropdownMenuRadioItem = React.forwardRef(function DropdownMenuRadioItem(props, ref) {
    var group = React.useContext(Radio) || {}, checked = group.value === props.value;
    var item = useItem(props, function () { if (group.set) group.set(props.value); });
    return h("div", Object.assign(lib.without(props, OWN.concat(["children"])), item, {
      ref: ref, role: "menuitemradio", "aria-checked": checked, "data-state": checked ? "checked" : "unchecked",
      className: lib.cn("cui-menu-item cui-menu-inset", props.className)
    }), h("span", { className: "cui-menu-mark" }, checked ? h(lib.Icon, { name: "dot", size: 8 }) : null), props.children);
  });

  function DropdownMenuSub(props) {
    var menu = useMenu(props);
    return h(Menu.Provider, { value: menu }, props.children);
  }

  var DropdownMenuSubTrigger = React.forwardRef(function DropdownMenuSubTrigger(props, ref) {
    var menu = React.useContext(Menu), merged = lib.useMergedRef(ref, menu.trigger);
    function show() { menu.focusAt.current = "first"; menu.setOpen(true); }
    return h("div", Object.assign(lib.without(props, OWN.concat(["children"])), {
      ref: merged, role: "menuitem", id: menu.triggerId, tabIndex: -1, "aria-haspopup": "menu", "aria-expanded": menu.open,
      "aria-controls": menu.open ? menu.id : undefined, "aria-disabled": props.disabled || undefined,
      "data-state": menu.open ? "open" : "closed", className: lib.cn("cui-menu-item", props.inset && "cui-menu-inset", props.className),
      onClick: lib.chain(props.onClick, function () { if (!props.disabled) show(); }),
      onKeyDown: lib.chain(props.onKeyDown, function (event) {
        if (props.disabled || (event.key !== "ArrowRight" && event.key !== "Enter" && event.key !== " ")) return;
        event.preventDefault();
        event.stopPropagation();
        show();
      }),
      onMouseMove: function (event) { if (document.activeElement !== event.currentTarget) lib.focus(event.currentTarget); }
    }), props.children, h(lib.Icon, { name: "chevronRight", className: "cui-menu-chevron" }));
  });

  function DropdownMenuPortal(props) { return h(React.Fragment, null, props.children); }

  lib.define("dropdown-menu", {
    DropdownMenu: DropdownMenu, DropdownMenuTrigger: DropdownMenuTrigger, DropdownMenuContent: list(false),
    DropdownMenuItem: DropdownMenuItem, DropdownMenuCheckboxItem: DropdownMenuCheckboxItem,
    DropdownMenuRadioGroup: DropdownMenuRadioGroup, DropdownMenuRadioItem: DropdownMenuRadioItem,
    DropdownMenuLabel: React.forwardRef(function DropdownMenuLabel(props, ref) {
      return h("div", Object.assign(lib.without(props, ["inset"]), {
        ref: ref, className: lib.cn("cui-menu-label", props.inset && "cui-menu-inset", props.className)
      }));
    }),
    DropdownMenuSeparator: lib.styled("div", "cui-menu-separator", "DropdownMenuSeparator", { role: "separator" }),
    DropdownMenuShortcut: lib.styled("span", "cui-menu-shortcut", "DropdownMenuShortcut"),
    DropdownMenuGroup: lib.styled("div", "", "DropdownMenuGroup", { role: "group" }),
    DropdownMenuSub: DropdownMenuSub, DropdownMenuSubTrigger: DropdownMenuSubTrigger, DropdownMenuSubContent: list(true),
    DropdownMenuPortal: DropdownMenuPortal
  });
})(window.CarlEgidUI.lib);
