"""
CarlEgid's own UI components for react artifacts: `import { Button } from "@/components/ui/button"` and
`import { cn } from "@/lib/utils"` work offline, as models write them. The import paths, the export names and the
props mirror shadcn/ui, so the code runs as written; the code (ui/*.js, ui/*.css) is CarlEgid's own, written from
scratch with React.createElement (nothing compiled at publish, nothing downloaded, no shadcn/ui or Radix source).

  COMPONENTS          component -> the names its module exports
  known(module)       True for "@/lib/utils" and "@/components/ui/<a component>"
  unknown(module, path)   the refusal of an "@/components/ui/<name>" that is not one of them (near names, the list)
  global_of(module)   what the page's require returns for it ("CarlEgidUI.button")
  exports(module)     the names it exports (named imports are checked against them, react_libs.name_problems;
                      SAME names ours for another kit's name: CardBody -> CardContent)
  bundle(modules)     ("_build/ui.<sha>.js", bytes): core.js and the files of the imported components (and of those
                      they build on, NEEDS), each once; None when the component imports none
  stylesheet(modules) their CSS (one class per rule, so a Tailwind-style class the component adds wins)
  labels(modules)     the visible labels they show (the dialog's Close), translated through the page's
                      #carlegid-texts island (page_text.island)
  LIGHT               the theme pinned light, for a page whose Tailwind-style CSS is light only (no dark: class)

A page that imports none of them is the same as before, byte for byte.
"""

from __future__ import annotations

import difflib
import hashlib
import re
from functools import cache
from pathlib import Path

from engine.assistant.artifacts.kinds import vendored
from engine.assistant.artifacts.kinds.theme import LIGHT_COLOURS
from engine.core.i18n import mark

UI_DIR = Path(__file__).with_name("ui")
PREFIX = "@/components/ui/"
UTILS = "@/lib/utils"
GLOBAL = "CarlEgidUI"
CLOSE = mark("Close")

COMPONENTS: dict[str, tuple[str, ...]] = {
    "accordion": ("Accordion", "AccordionItem", "AccordionTrigger", "AccordionContent"),
    "alert": ("Alert", "AlertTitle", "AlertDescription"),
    "alert-dialog": ("AlertDialog", "AlertDialogTrigger", "AlertDialogPortal", "AlertDialogOverlay",
                     "AlertDialogContent", "AlertDialogHeader", "AlertDialogFooter", "AlertDialogTitle",
                     "AlertDialogDescription", "AlertDialogAction", "AlertDialogCancel"),
    "avatar": ("Avatar", "AvatarImage", "AvatarFallback"),
    "badge": ("Badge", "badgeVariants"),
    "button": ("Button", "buttonVariants"),
    "card": ("Card", "CardHeader", "CardTitle", "CardDescription", "CardAction", "CardContent", "CardFooter"),
    "checkbox": ("Checkbox",),
    "collapsible": ("Collapsible", "CollapsibleTrigger", "CollapsibleContent"),
    "dialog": ("Dialog", "DialogTrigger", "DialogClose", "DialogPortal", "DialogOverlay", "DialogContent",
               "DialogHeader", "DialogFooter", "DialogTitle", "DialogDescription"),
    "dropdown-menu": ("DropdownMenu", "DropdownMenuTrigger", "DropdownMenuContent", "DropdownMenuItem",
                      "DropdownMenuCheckboxItem", "DropdownMenuRadioGroup", "DropdownMenuRadioItem",
                      "DropdownMenuLabel", "DropdownMenuSeparator", "DropdownMenuShortcut", "DropdownMenuGroup",
                      "DropdownMenuSub", "DropdownMenuSubTrigger", "DropdownMenuSubContent", "DropdownMenuPortal"),
    "input": ("Input",),
    "label": ("Label",),
    "popover": ("Popover", "PopoverTrigger", "PopoverContent", "PopoverAnchor"),
    "progress": ("Progress",),
    "radio-group": ("RadioGroup", "RadioGroupItem"),
    "scroll-area": ("ScrollArea", "ScrollBar"),
    "select": ("Select", "SelectTrigger", "SelectValue", "SelectContent", "SelectItem", "SelectItemText",
               "SelectGroup", "SelectLabel", "SelectSeparator", "SelectScrollUpButton", "SelectScrollDownButton"),
    "separator": ("Separator",),
    "sheet": ("Sheet", "SheetTrigger", "SheetClose", "SheetPortal", "SheetOverlay", "SheetContent", "SheetHeader",
              "SheetFooter", "SheetTitle", "SheetDescription"),
    "skeleton": ("Skeleton",),
    "slider": ("Slider",),
    "switch": ("Switch",),
    "table": ("Table", "TableHeader", "TableBody", "TableFooter", "TableRow", "TableHead", "TableCell",
              "TableCaption"),
    "tabs": ("Tabs", "TabsList", "TabsTrigger", "TabsContent"),
    "textarea": ("Textarea",),
    "toggle": ("Toggle", "toggleVariants"),
    "tooltip": ("TooltipProvider", "Tooltip", "TooltipTrigger", "TooltipContent"),
}
# the files a component builds on, shipped before it ("field": the look Input and Textarea share)
NEEDS = {"input": ("field",), "textarea": ("field",), "alert-dialog": ("button", "dialog"), "sheet": ("dialog",)}
ORDER = ("core", "field", "button", "dialog") + tuple(name for name in COMPONENTS if name not in ("button", "dialog"))
LABELS = {"dialog": (CLOSE,)}
# names other UI kits use for one of ours: the refusal names ours
SAME = {"CardBody": "CardContent", "SelectOption": "SelectItem", "TabPanel": "TabsContent", "Tab": "TabsTrigger",
        "TabList": "TabsList", "DialogBody": "DialogContent", "Modal": "Dialog", "MenuItem": "DropdownMenuItem"}
_EXTENSION = re.compile(r"\.(?:jsx?|tsx?)$")
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.S)

# the page's colours pinned light: shadcn-style components on a page whose Tailwind-style CSS is light only
_LIGHT_VARS = "; ".join(f"--{name}: {value}" for name, value in LIGHT_COLOURS.items())
LIGHT = (':root, :root:not([data-theme="light"]), :root[data-theme="dark"] { color-scheme: light; '
         f"{_LIGHT_VARS}; --cui-danger: #c62828; --cui-field: #86857f; }}\n")


def component_of(module: str) -> str | None:
    """"button" for "@/components/ui/button" (or button.jsx), None for another module."""
    return _EXTENSION.sub("", module[len(PREFIX):]) if module.startswith(PREFIX) else None


def known(module: str) -> bool:
    return module == UTILS or component_of(module) in COMPONENTS


def unknown(module: str, path: str) -> str | None:
    """The refusal of an "@/components/ui/<name>" that CarlEgid does not have, None for any other module."""
    name = component_of(module)
    if name is None or name in COMPONENTS:
        return None
    close = difflib.get_close_matches(name.lower(), list(COMPONENTS), n=3, cutoff=0.6)
    hint = f" (did you mean {', '.join(PREFIX + found for found in close)}?)" if close else ""
    return (f'{path} imports "{module}": no such component{hint}; available: {PREFIX}<{"|".join(COMPONENTS)}>, '
            f"{UTILS} (write the rest in the component)")


def global_of(module: str) -> str:
    return f"{GLOBAL}.utils" if module == UTILS else f"{GLOBAL}.{component_of(module)}"


def exports(module: str) -> frozenset[str]:
    return frozenset(("cn",) if module == UTILS else COMPONENTS.get(component_of(module) or "", ()))


def accepted(name: str, names: frozenset[str]) -> bool:
    """A named import a module has, or a TypeScript props type of it (ButtonProps), which the compile drops."""
    return name in names or (name.endswith("Props") and len(name) > 5)


def pieces(modules: list[str]) -> list[str]:
    """The ui files the imported modules need, core first, in ORDER; [] when they import none of them."""
    wanted = {component_of(module) for module in modules if known(module) and module != UTILS}
    if not wanted and UTILS not in modules:
        return []
    for name in list(wanted):
        wanted.update(NEEDS.get(name, ()))
    return ["core"] + [name for name in ORDER if name in wanted]


@cache
def _read(name: str) -> str:
    """A ui file as shipped: without indentation, blank lines and comments (a JS file keeps its first line, what it
    is). The files hold no multi-line string, so this changes no code."""
    target = UI_DIR / name
    if not target.is_file():
        return ""
    text = target.read_text(encoding="utf-8")
    head, text = ("", _CSS_COMMENT.sub("", text)) if name.endswith(".css") else text.partition("\n")[::2]
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(([head] if head else []) + [line for line in lines if line and not line.startswith("//")]) + "\n"


def bundle(modules: list[str]) -> tuple[str, bytes] | None:
    names = pieces(modules)
    if not names:
        return None
    data = "".join(_read(f"{name}.js") for name in names).encode("utf-8")
    return f"{vendored.BUILD}ui.{hashlib.sha256(data).hexdigest()[:16]}.js", data


def stylesheet(modules: list[str]) -> str:
    return "".join(_read(f"{name}.css") for name in pieces(modules))


def labels(modules: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(label for name in pieces(modules) for label in LABELS.get(name, ())))
