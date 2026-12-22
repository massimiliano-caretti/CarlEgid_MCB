"""
Tailwind-style utility classes for react artifacts, offline: the CSS of the class names a component actually uses,
written at publish (no Tailwind download, no build tool). A component written for Tailwind (as chat assistants write
them: className="flex items-center gap-2 p-4 rounded-lg bg-white shadow md:p-6 hover:bg-gray-50") looks as meant.

  stylesheet(code)   "" when the component uses fewer than MIN_UTILITIES utilities (or no className), else
                     PREFLIGHT + one rule per class it uses
  rule_for(name)     (order, css) of one class name, None when it is not a known utility

Covered: spacing (p/m/gap/space, negative margins, auto), sizes (w/h/min/max/size, fractions, screen, arbitrary
[12px]), display, position and inset, z, flex and grid (cols, spans, align, justify, wrap, grow), overflow, typography
(size, weight, family, leading, tracking, align, transform, decoration, truncate, whitespace, line-clamp), colours
of the default palette (text, bg, border, ring, fill, stroke, divide, placeholder, gradients from/via/to, /50
opacity, arbitrary [#hex]), borders and divide, rounded, shadow, ring, opacity, transitions, transforms, cursor,
animations, aspect, object-fit, lists, sr-only, container. Variants: sm md lg xl 2xl, dark (prefers-color-scheme),
hover focus focus-visible focus-within active disabled visited checked first last odd even placeholder,
group-hover / group-focus, and the "!" important prefix. Anything else is ignored (the class may be the
component's own).
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.kinds.tailwind_palette import color, with_alpha

MAX_CLASSES = 4000
MIN_UTILITIES = 3        # fewer known class names: a component with its own CSS, left as it is (no preflight)
BREAKPOINTS = {"sm": 640, "md": 768, "lg": 1024, "xl": 1280, "2xl": 1536}
PSEUDO = {"hover": ":hover", "focus": ":focus", "focus-visible": ":focus-visible", "focus-within": ":focus-within",
          "active": ":active", "disabled": ":disabled", "visited": ":visited", "checked": ":checked",
          "first": ":first-child", "last": ":last-child", "odd": ":nth-child(odd)", "even": ":nth-child(even)",
          "placeholder": "::placeholder", "required": ":required", "invalid": ":invalid"}
GROUP = {"group-hover": ".group:hover ", "group-focus": ".group:focus ", "peer-checked": ".peer:checked ~ "}

PREFLIGHT = """*, ::before, ::after { box-sizing: border-box; border-width: 0; border-style: solid; border-color: #e5e7eb; }
html { line-height: 1.5; -webkit-text-size-adjust: 100%; tab-size: 4;
  font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", sans-serif; }
body { margin: 0; line-height: inherit; background: #fff; color: #111827; }
h1, h2, h3, h4, h5, h6 { font-size: inherit; font-weight: inherit; margin: 0; }
blockquote, dl, dd, figure, hr, p, pre { margin: 0; }
ol, ul, menu { list-style: none; margin: 0; padding: 0; }
a { color: inherit; text-decoration: inherit; }
b, strong { font-weight: bolder; }
table { text-indent: 0; border-color: inherit; border-collapse: collapse; }
img, svg, video, canvas, audio, iframe, embed, object { display: block; vertical-align: middle; }
img, video { max-width: 100%; height: auto; }
button, input, optgroup, select, textarea { font: inherit; color: inherit; margin: 0; padding: 0;
  background-color: transparent; background-image: none; }
button, [role="button"] { cursor: pointer; } :disabled { cursor: default; }
input::placeholder, textarea::placeholder { color: #9ca3af; opacity: 1; }
[hidden] { display: none; }
"""
LIGHT_ONLY = ":root { color-scheme: light; }\n"
DARK_BODY = "@media (prefers-color-scheme: dark) { body { background: #030712; color: #f9fafb; } }\n"
# A page with no colour of its own (layout utilities and the theme's components only) follows the viewer's theme,
# light or dark: the body and the default borders take the theme's colours instead of Tailwind's light ones
THEMED_BODY = ("*, ::before, ::after { border-color: var(--border, #e5e7eb); }\n"
               "body { background: var(--bg, #fff); color: var(--ink, #111827); }\n")
# a utility that paints a fixed colour (bg-white, text-gray-900, border-[#ddd], from-sky-500, ring-blue-400 ...)
_FIXED_COLOUR = re.compile(r"(?:^|[;{]\s*)(?:color|background-color|background|border(?:-\w+)?-color|fill|stroke|"
                           r"outline-color|text-decoration-color|accent-color|caret-color|--tw-(?:from|via|to|"
                           r"ring-color))\s*:\s*(?:#|rgba?\(|hsla?\()")

_LITERALS = re.compile(r'"([^"\\\n]*)"|\'([^\'\\\n]*)\'|`([^`]*)`')
_PLACEHOLDER = re.compile(r"\$\{((?:[^{}]|\{[^{}]*\})*)\}")
_TOKEN = re.compile(r"^[!\-]?[\w\-:/.\[\]#%()]+$")
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
_FRACTION = re.compile(r"^(\d+)/(\d+)$")

# ----- scales ------------------------------------------------------------------------------------------------- #

TEXT = {"xs": (".75rem", "1rem"), "sm": (".875rem", "1.25rem"), "base": ("1rem", "1.5rem"),
        "lg": ("1.125rem", "1.75rem"), "xl": ("1.25rem", "1.75rem"), "2xl": ("1.5rem", "2rem"),
        "3xl": ("1.875rem", "2.25rem"), "4xl": ("2.25rem", "2.5rem"), "5xl": ("3rem", "1"), "6xl": ("3.75rem", "1"),
        "7xl": ("4.5rem", "1"), "8xl": ("6rem", "1"), "9xl": ("8rem", "1")}
WEIGHT = {"thin": "100", "extralight": "200", "light": "300", "normal": "400", "medium": "500", "semibold": "600",
          "bold": "700", "extrabold": "800", "black": "900"}
FAMILY = {"sans": 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
          "serif": 'ui-serif, Georgia, Cambria, "Times New Roman", serif',
          "mono": 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace'}
LEADING = {"none": "1", "tight": "1.25", "snug": "1.375", "normal": "1.5", "relaxed": "1.625", "loose": "2"}
TRACKING = {"tighter": "-.05em", "tight": "-.025em", "normal": "0", "wide": ".025em", "wider": ".05em",
            "widest": ".1em"}
RADIUS = {"none": "0", "sm": ".125rem", "": ".25rem", "md": ".375rem", "lg": ".5rem", "xl": ".75rem", "2xl": "1rem",
          "3xl": "1.5rem", "full": "9999px"}
MAX_W = {"xs": "20rem", "sm": "24rem", "md": "28rem", "lg": "32rem", "xl": "36rem", "2xl": "42rem", "3xl": "48rem",
         "4xl": "56rem", "5xl": "64rem", "6xl": "72rem", "7xl": "80rem", "prose": "65ch", "none": "none",
         **{f"screen-{name}": f"{width}px" for name, width in BREAKPOINTS.items()}}
SHADOW = {"sm": "0 1px 2px 0 rgb(0 0 0 / .05)", "": "0 1px 3px 0 rgb(0 0 0 / .1), 0 1px 2px -1px rgb(0 0 0 / .1)",
          "md": "0 4px 6px -1px rgb(0 0 0 / .1), 0 2px 4px -2px rgb(0 0 0 / .1)",
          "lg": "0 10px 15px -3px rgb(0 0 0 / .1), 0 4px 6px -4px rgb(0 0 0 / .1)",
          "xl": "0 20px 25px -5px rgb(0 0 0 / .1), 0 8px 10px -6px rgb(0 0 0 / .1)",
          "2xl": "0 25px 50px -12px rgb(0 0 0 / .25)", "inner": "inset 0 2px 4px 0 rgb(0 0 0 / .05)", "none": "0 0 #0000"}
SHADOWED = "box-shadow: var(--tw-ring-shadow, 0 0 #0000), var(--tw-shadow, 0 0 #0000)"
EASE = {"linear": "linear", "in": "cubic-bezier(.4, 0, 1, 1)", "out": "cubic-bezier(0, 0, .2, 1)",
        "in-out": "cubic-bezier(.4, 0, .2, 1)"}
TRANSITION = {"": "color, background-color, border-color, text-decoration-color, fill, stroke, opacity, box-shadow, "
                  "transform, translate, scale, rotate, filter", "all": "all",
              "colors": "color, background-color, border-color, text-decoration-color, fill, stroke",
              "opacity": "opacity", "shadow": "box-shadow", "transform": "transform, translate, scale, rotate",
              "none": "none"}
KEYFRAMES = {
    "spin": ("spin 1s linear infinite", "@keyframes spin { to { transform: rotate(360deg); } }"),
    "ping": ("ping 1s cubic-bezier(0, 0, .2, 1) infinite",
             "@keyframes ping { 75%, 100% { transform: scale(2); opacity: 0; } }"),
    "pulse": ("pulse 2s cubic-bezier(.4, 0, .6, 1) infinite", "@keyframes pulse { 50% { opacity: .5; } }"),
    "bounce": ("bounce 1s infinite", "@keyframes bounce { 0%, 100% { transform: translateY(-25%); "
               "animation-timing-function: cubic-bezier(.8, 0, 1, 1); } 50% { transform: none; "
               "animation-timing-function: cubic-bezier(0, 0, .2, 1); } }"),
}

STATIC = {
    "block": "display: block", "inline-block": "display: inline-block", "inline": "display: inline",
    "flex": "display: flex", "inline-flex": "display: inline-flex", "grid": "display: grid",
    "inline-grid": "display: inline-grid", "hidden": "display: none", "contents": "display: contents",
    "table": "display: table", "table-row": "display: table-row", "table-cell": "display: table-cell",
    "static": "position: static", "relative": "position: relative", "absolute": "position: absolute",
    "fixed": "position: fixed", "sticky": "position: sticky",
    "flex-row": "flex-direction: row", "flex-row-reverse": "flex-direction: row-reverse",
    "flex-col": "flex-direction: column", "flex-col-reverse": "flex-direction: column-reverse",
    "flex-wrap": "flex-wrap: wrap", "flex-nowrap": "flex-wrap: nowrap", "flex-wrap-reverse": "flex-wrap: wrap-reverse",
    "flex-1": "flex: 1 1 0%", "flex-auto": "flex: 1 1 auto", "flex-initial": "flex: 0 1 auto", "flex-none": "flex: none",
    "grow": "flex-grow: 1", "grow-0": "flex-grow: 0", "shrink": "flex-shrink: 1", "shrink-0": "flex-shrink: 0",
    "flex-grow": "flex-grow: 1", "flex-shrink-0": "flex-shrink: 0",
    "grid-flow-row": "grid-auto-flow: row", "grid-flow-col": "grid-auto-flow: column",
    "grid-flow-dense": "grid-auto-flow: dense", "col-auto": "grid-column: auto", "col-span-full": "grid-column: 1 / -1",
    "row-span-full": "grid-row: 1 / -1", "grid-cols-none": "grid-template-columns: none",
    "overflow-hidden": "overflow: hidden", "overflow-auto": "overflow: auto", "overflow-scroll": "overflow: scroll",
    "overflow-visible": "overflow: visible", "overflow-x-auto": "overflow-x: auto", "overflow-y-auto": "overflow-y: auto",
    "overflow-x-hidden": "overflow-x: hidden", "overflow-y-hidden": "overflow-y: hidden",
    "overflow-x-scroll": "overflow-x: scroll", "overflow-y-scroll": "overflow-y: scroll",
    "truncate": "overflow: hidden; text-overflow: ellipsis; white-space: nowrap",
    "text-left": "text-align: left", "text-center": "text-align: center", "text-right": "text-align: right",
    "text-justify": "text-align: justify", "text-start": "text-align: start", "text-end": "text-align: end",
    "italic": "font-style: italic", "not-italic": "font-style: normal", "uppercase": "text-transform: uppercase",
    "lowercase": "text-transform: lowercase", "capitalize": "text-transform: capitalize",
    "normal-case": "text-transform: none", "underline": "text-decoration-line: underline",
    "line-through": "text-decoration-line: line-through", "no-underline": "text-decoration-line: none",
    "antialiased": "-webkit-font-smoothing: antialiased", "tabular-nums": "font-variant-numeric: tabular-nums",
    "whitespace-nowrap": "white-space: nowrap", "whitespace-normal": "white-space: normal",
    "whitespace-pre": "white-space: pre", "whitespace-pre-wrap": "white-space: pre-wrap",
    "whitespace-pre-line": "white-space: pre-line", "break-words": "overflow-wrap: break-word",
    "break-all": "word-break: break-all", "text-wrap": "text-wrap: wrap", "text-balance": "text-wrap: balance",
    "border-solid": "border-style: solid", "border-dashed": "border-style: dashed", "border-dotted": "border-style: dotted",
    "border-none": "border-style: none", "border-collapse": "border-collapse: collapse",
    "outline-none": "outline: 2px solid transparent; outline-offset: 2px",
    "cursor-pointer": "cursor: pointer", "cursor-default": "cursor: default", "cursor-not-allowed": "cursor: not-allowed",
    "cursor-move": "cursor: move", "cursor-text": "cursor: text", "cursor-grab": "cursor: grab",
    "select-none": "user-select: none", "select-all": "user-select: all", "select-text": "user-select: text",
    "pointer-events-none": "pointer-events: none", "pointer-events-auto": "pointer-events: auto",
    "resize": "resize: both", "resize-none": "resize: none", "resize-y": "resize: vertical",
    "appearance-none": "appearance: none", "visible": "visibility: visible", "invisible": "visibility: hidden",
    "object-cover": "object-fit: cover", "object-contain": "object-fit: contain", "object-center": "object-position: center",
    "object-fill": "object-fit: fill", "aspect-square": "aspect-ratio: 1 / 1", "aspect-video": "aspect-ratio: 16 / 9",
    "aspect-auto": "aspect-ratio: auto", "list-disc": "list-style-type: disc", "list-decimal": "list-style-type: decimal",
    "list-none": "list-style-type: none", "list-inside": "list-style-position: inside",
    "list-outside": "list-style-position: outside",
    "sr-only": "position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; "
               "clip: rect(0, 0, 0, 0); white-space: nowrap; border-width: 0",
    "bg-cover": "background-size: cover", "bg-contain": "background-size: contain", "bg-center": "background-position: center",
    "bg-no-repeat": "background-repeat: no-repeat", "bg-fixed": "background-attachment: fixed",
    "bg-none": "background-image: none", "isolate": "isolation: isolate", "transform": "", "transform-gpu": "",
    "box-border": "box-sizing: border-box", "box-content": "box-sizing: content-box", "mx-auto": "margin-left: auto; "
    "margin-right: auto", "underline-offset-2": "text-underline-offset: 2px", "underline-offset-4": "text-underline-offset: 4px",
    "group": "", "peer": "", "prose": "max-width: 65ch",
}
ALIGN = {"items": ("align-items", {"start": "flex-start", "end": "flex-end", "center": "center",
                                   "baseline": "baseline", "stretch": "stretch"}),
         "justify": ("justify-content", {"start": "flex-start", "end": "flex-end", "center": "center",
                                         "between": "space-between", "around": "space-around", "evenly": "space-evenly",
                                         "stretch": "stretch"}),
         "self": ("align-self", {"auto": "auto", "start": "flex-start", "end": "flex-end", "center": "center",
                                 "stretch": "stretch", "baseline": "baseline"}),
         "content": ("align-content", {"start": "flex-start", "end": "flex-end", "center": "center",
                                       "between": "space-between", "around": "space-around", "evenly": "space-evenly"}),
         "place-items": ("place-items", {"start": "start", "end": "end", "center": "center", "stretch": "stretch"}),
         "place-content": ("place-content", {"start": "start", "end": "end", "center": "center",
                                             "between": "space-between", "stretch": "stretch"}),
         "justify-items": ("justify-items", {"start": "start", "end": "end", "center": "center", "stretch": "stretch"}),
         "justify-self": ("justify-self", {"auto": "auto", "start": "start", "end": "end", "center": "center",
                                           "stretch": "stretch"}),
         "align": ("vertical-align", {"top": "top", "middle": "middle", "bottom": "bottom", "baseline": "baseline",
                                      "text-top": "text-top", "text-bottom": "text-bottom"})}
GRADIENT = {"t": "to top", "tr": "to top right", "r": "to right", "br": "to bottom right", "b": "to bottom",
            "bl": "to bottom left", "l": "to left", "tl": "to top left"}
SPACING = {"p": ("padding",), "px": ("padding-left", "padding-right"), "py": ("padding-top", "padding-bottom"),
           "pt": ("padding-top",), "pr": ("padding-right",), "pb": ("padding-bottom",), "pl": ("padding-left",),
           "ps": ("padding-inline-start",), "pe": ("padding-inline-end",),
           "m": ("margin",), "mx": ("margin-left", "margin-right"), "my": ("margin-top", "margin-bottom"),
           "mt": ("margin-top",), "mr": ("margin-right",), "mb": ("margin-bottom",), "ml": ("margin-left",),
           "ms": ("margin-inline-start",), "me": ("margin-inline-end",),
           "gap": ("gap",), "gap-x": ("column-gap",), "gap-y": ("row-gap",),
           "inset": ("inset",), "inset-x": ("left", "right"), "inset-y": ("top", "bottom"), "top": ("top",),
           "right": ("right",), "bottom": ("bottom",), "left": ("left",), "start": ("inset-inline-start",),
           "end": ("inset-inline-end",),
           "w": ("width",), "h": ("height",), "min-w": ("min-width",), "min-h": ("min-height",),
           "max-h": ("max-height",), "size": ("width", "height"), "basis": ("flex-basis",),
           "scroll-m": ("scroll-margin",), "scroll-p": ("scroll-padding",), "indent": ("text-indent",)}
# a prefix's place in the stylesheet: a later (more specific) one wins, as in Tailwind (px after p, pt after py)
ORDER = {name: index for index, name in enumerate(
    ("static", "inset", "inset-x", "inset-y", "top", "right", "bottom", "left", "z", "order", "col", "row", "m", "mx",
     "my", "mt", "mr", "mb", "ml", "box", "display", "size", "h", "max-h", "min-h", "w", "min-w", "max-w", "flex",
     "basis", "grow", "transform", "animate", "cursor", "grid", "align", "gap", "gap-x", "gap-y", "space", "divide",
     "overflow", "truncate", "rounded", "border", "bg", "from", "via", "to", "fill", "stroke", "object", "p", "px",
     "py", "pt", "pr", "pb", "pl", "text", "font", "leading", "tracking", "decoration", "opacity", "shadow", "ring",
     "transition", "duration", "ease"))}


def _escape(name: str) -> str:
    text = re.sub(r"([^\w-])", r"\\\1", name)
    return f"\\3{text[0]} {text[1:]}" if text[:1].isdigit() else text


def _arbitrary(value: str) -> str | None:
    if value.startswith("[") and value.endswith("]") and len(value) > 2:
        inner = value[1:-1].replace("_", " ")
        if "calc(" in inner:                                  # calc(100%-2rem) -> calc(100% - 2rem)
            inner = re.sub(r"(?<=[\d%a-z)])([+\-])(?=[\d(.])", r" \1 ", inner)
        return inner if not re.search(r"[;{}<>\\]|url\(|expression", inner, re.I) else None
    return None


def length(value: str, negative: bool = False, fractions: bool = True, screen: str = "") -> str | None:
    """The CSS length of a spacing / size value: 4 -> 1rem, px -> 1px, 1/2 -> 50%, full, auto, [12px]."""
    found = _arbitrary(value)
    if found is None:
        fraction = _FRACTION.match(value) if fractions else None
        if _NUMBER.match(value):
            found = "0px" if float(value) == 0 else f"{float(value) / 4:g}rem"
        elif value == "px":
            found = "1px"
        elif fraction and int(fraction.group(2)):
            found = f"{int(fraction.group(1)) / int(fraction.group(2)) * 100:g}%"
        else:
            found = {"full": "100%", "auto": "auto", "screen": screen or None, "min": "min-content",
                     "max": "max-content", "fit": "fit-content", "svh": "100svh", "dvh": "100dvh"}.get(value)
    if found is None:
        return None
    return f"calc({found} * -1)" if negative and found not in ("auto", "0px") else found


def _colour(prefix: str, value: str) -> str | None:
    base, _, alpha = value.partition("/")
    found = color(base)
    if found is None or (alpha and not _NUMBER.match(alpha)):
        return None
    shade = with_alpha(found, alpha or None)
    properties = {"text": "color", "bg": "background-color", "border": "border-color", "fill": "fill",
                  "stroke": "stroke", "decoration": "text-decoration-color", "outline": "outline-color",
                  "accent": "accent-color", "caret": "caret-color", "placeholder": "color", "divide": "border-color",
                  "border-t": "border-top-color", "border-b": "border-bottom-color",
                  "border-l": "border-left-color", "border-r": "border-right-color"}
    if prefix == "ring":
        return f"--tw-ring-color: {shade}"
    if prefix in ("from", "via", "to"):
        stops = {"from": f"--tw-from: {shade}; --tw-stops: var(--tw-from), var(--tw-to, transparent)",
                 "via": f"--tw-via: {shade}; --tw-stops: var(--tw-from, transparent), var(--tw-via), "
                        "var(--tw-to, transparent)", "to": f"--tw-to: {shade}"}
        return stops[prefix]
    return f"{properties[prefix]}: {shade}" if prefix in properties else None


def _border(name: str) -> str | None:
    found = re.match(r"^border(?:-([xytrbl]))?(?:-(\d+))?$", name)
    if not found:
        return None
    width = f"{found.group(2) or 1}px"
    sides = {"x": ("left", "right"), "y": ("top", "bottom"), "t": ("top",), "r": ("right",), "b": ("bottom",),
             "l": ("left",)}.get(found.group(1) or "", ())
    return "; ".join(f"border-{side}-width: {width}" for side in sides) if sides else f"border-width: {width}"


def _rounded(name: str) -> str | None:
    found = re.match(r"^rounded(?:-(t|r|b|l|tl|tr|br|bl|s|e))?(?:-(none|sm|md|lg|xl|2xl|3xl|full))?$", name)
    if not found:
        return None
    size = RADIUS[found.group(2) or ""]
    corners = {"t": ("top-left", "top-right"), "r": ("top-right", "bottom-right"), "b": ("bottom-right", "bottom-left"),
               "l": ("top-left", "bottom-left"), "tl": ("top-left",), "tr": ("top-right",), "br": ("bottom-right",),
               "bl": ("bottom-left",), "s": ("top-left", "bottom-left"), "e": ("top-right", "bottom-right")}
    chosen = corners.get(found.group(1) or "", ())
    return "; ".join(f"border-{corner}-radius: {size}" for corner in chosen) if chosen else f"border-radius: {size}"


def _sized(prefix: str, value: str, negative: bool) -> str | None:
    if prefix == "max-w":
        found = MAX_W.get(value) or length(value)
    else:
        screen = "100vh" if prefix in ("h", "min-h", "max-h") else "100vw"
        found = length(value, negative and prefix not in ("w", "h", "min-w", "min-h", "max-h", "size"), screen=screen)
    if found is None or (prefix.startswith(("p", "gap", "w", "h", "min", "max", "size")) and found == "auto"
                         and prefix not in ("w", "h", "basis", "size")):
        return None
    return "; ".join(f"{prop}: {found}" for prop in SPACING.get(prefix, ("max-width",)))


def _head_value(name: str) -> tuple[str, str]:
    """("w", "[calc(100%-2rem)]"), ("max-w", "screen-sm"), ("px", "4"): the prefix and its value."""
    if "-[" in name:
        index = name.index("-[")
        return name[:index], name[index + 1:]
    if name.startswith("max-w-"):
        return "max-w", name[6:]
    head, _, value = name.rpartition("-")
    return head, value


def utility(name: str, negative: bool = False) -> tuple[str, str, str] | None:
    """(order prefix, declarations, selector suffix) of one class name without its variants."""
    if not negative and name in STATIC:
        return "display", STATIC[name], ""
    if name == "container":
        return "box", "width: 100%", ""
    head, value = _head_value(name)
    if head in SPACING and value:
        found = _sized(head, value, negative)
        return (head, found, "") if found else None
    if head == "max-w":
        found = _sized(head, value, False)
        return (head, found, "") if found else None
    if negative:
        if head in ("translate-x", "translate-y", "rotate", "z", "order"):
            return utility_signed(head, value, True)
        return None
    for prefix in ("space-x", "space-y"):
        if name.startswith(prefix + "-"):
            amount = length(name[len(prefix) + 1:])
            side = "left" if prefix == "space-x" else "top"
            return ("space", f"margin-{side}: {amount}", " > :not([hidden]) ~ :not([hidden])") if amount else None
    if name in ("divide-x", "divide-y") or re.match(r"^divide-[xy]-\d+$", name):
        width = f"{name.split('-')[2] if name.count('-') == 2 else 1}px"
        side = "left" if name.startswith("divide-x") else "top"
        return "divide", f"border-{side}-width: {width}", " > :not([hidden]) ~ :not([hidden])"
    if name.startswith("divide-"):
        found = _colour("divide", name[7:])
        return ("divide", found, " > :not([hidden]) ~ :not([hidden])") if found else None
    for prefix, (prop, values) in ALIGN.items():
        if name.startswith(prefix + "-") and name[len(prefix) + 1:] in values:
            return "align", f"{prop}: {values[name[len(prefix) + 1:]]}", ""
    return _styled(name, head, value)


def utility_signed(head: str, value: str, negative: bool) -> tuple[str, str, str] | None:
    sign = "-" if negative else ""
    if head in ("translate-x", "translate-y"):
        amount = length(value, negative)
        axis = "x" if head.endswith("x") else "y"
        return ("transform", f"--tw-t{axis}: {amount}; translate: var(--tw-tx, 0) var(--tw-ty, 0)", "") \
            if amount else None
    if head == "rotate" and (_NUMBER.match(value) or _arbitrary(value)):
        return "transform", f"rotate: {_arbitrary(value) or f'{sign}{value}deg'}", ""
    if head in ("z", "order") and _NUMBER.match(value):
        return head, f"{'z-index' if head == 'z' else 'order'}: {sign}{value}", ""
    return None


def _styled(name: str, head: str, value: str) -> tuple[str, str, str] | None:
    """Typography, colours, borders, effects: the prefixes whose value is a word or a colour."""
    if name.startswith("text-"):
        rest = name[5:]
        if rest in TEXT:
            size, line = TEXT[rest]
            return "text", f"font-size: {size}; line-height: {line}", ""
        arbitrary = _arbitrary(rest)
        if arbitrary and re.match(r"^[\d.]+(px|rem|em|%)$", arbitrary):
            return "text", f"font-size: {arbitrary}", ""
        found = _colour("text", rest)
        return ("text", found, "") if found else None
    if name.startswith("font-"):
        rest = name[5:]
        if rest in WEIGHT:
            return "font", f"font-weight: {WEIGHT[rest]}", ""
        return ("font", f"font-family: {FAMILY[rest]}", "") if rest in FAMILY else None
    if head == "leading":
        found = LEADING.get(value) or length(value)
        return ("leading", f"line-height: {found}", "") if found else None
    if head == "tracking" and value in TRACKING:
        return "tracking", f"letter-spacing: {TRACKING[value]}", ""
    if name.startswith("bg-gradient-to-") and name[15:] in GRADIENT:
        return "bg", f"background-image: linear-gradient({GRADIENT[name[15:]]}, var(--tw-stops))", ""
    for prefix in ("bg", "from", "via", "to", "fill", "stroke", "decoration", "outline", "accent", "caret",
                   "placeholder", "ring", "border-t", "border-b", "border-l", "border-r", "border"):
        if name.startswith(prefix + "-"):
            found = _colour(prefix, name[len(prefix) + 1:])
            if found:
                suffix = "::placeholder" if prefix == "placeholder" else ""
                return (prefix.split("-")[0], found, suffix)
    if name.startswith("border"):
        found = _border(name)
        return ("border", found, "") if found else None
    if name.startswith("rounded"):
        found = _rounded(name)
        return ("rounded", found, "") if found else None
    if name == "shadow" or name.startswith("shadow-"):
        found = SHADOW.get(name[7:] if name != "shadow" else "")
        return ("shadow", f"--tw-shadow: {found}; {SHADOWED}", "") if found else None
    if name == "ring" or re.match(r"^ring-\d+$", name):
        width = name[5:] if name != "ring" else "3"
        return ("ring", f"--tw-ring-shadow: 0 0 0 {width}px var(--tw-ring-color, rgb(59 130 246 / .5)); {SHADOWED}",
                "")
    if head == "stroke" and _NUMBER.match(value):
        return "stroke", f"stroke-width: {value}", ""
    if head == "outline" and _NUMBER.match(value):
        return "border", f"outline: {value}px solid; outline-offset: 0", ""
    return _effects(name, head, value)


def _effects(name: str, head: str, value: str) -> tuple[str, str, str] | None:
    if head == "opacity" and _NUMBER.match(value):
        return "opacity", f"opacity: {int(value) / 100:g}", ""
    if head in ("z", "order", "rotate", "translate-x", "translate-y"):
        return utility_signed(head, value, False)
    if head == "scale" and _NUMBER.match(value):
        return "transform", f"scale: {int(value) / 100:g}", ""
    if head in ("scale-x", "scale-y") and _NUMBER.match(value):
        return "transform", f"scale: {'%g 1' if head.endswith('x') else '1 %g'}" % (int(value) / 100), ""
    if name == "transition" or name.startswith("transition-"):
        found = TRANSITION.get(name[11:] if name != "transition" else "")
        return ("transition", f"transition-property: {found}; transition-timing-function: cubic-bezier(.4, 0, .2, 1); "
                              "transition-duration: 150ms", "") if found else None
    if head == "duration" and _NUMBER.match(value):
        return "duration", f"transition-duration: {value}ms", ""
    if head == "delay" and _NUMBER.match(value):
        return "duration", f"transition-delay: {value}ms", ""
    if name.startswith("ease-") and name[5:] in EASE:
        return "ease", f"transition-timing-function: {EASE[name[5:]]}", ""
    if name.startswith("animate-") and (name[8:] in KEYFRAMES or name[8:] == "none"):
        return "animate", f"animation: {KEYFRAMES[name[8:]][0] if name[8:] in KEYFRAMES else 'none'}", ""
    if head in ("grid-cols", "grid-rows") and _NUMBER.match(value):
        track = "columns" if head == "grid-cols" else "rows"
        return "grid", f"grid-template-{track}: repeat({value}, minmax(0, 1fr))", ""
    if head in ("col-span", "row-span") and _NUMBER.match(value):
        return head.split("-")[0], f"grid-{'column' if head == 'col-span' else 'row'}: span {value} / span {value}", ""
    if head in ("col-start", "col-end", "row-start", "row-end") and _NUMBER.match(value):
        return head.split("-")[0], f"grid-{head.replace('col', 'column')}: {value}", ""
    if head == "line-clamp" and _NUMBER.match(value):
        return "text", (f"overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; "
                        f"-webkit-line-clamp: {value}"), ""
    if head == "aspect" and _arbitrary(value):
        return "display", f"aspect-ratio: {_arbitrary(value)}", ""
    if head == "columns" and _NUMBER.match(value):
        return "display", f"columns: {value}", ""
    return None


def _split(name: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for char in name:
        depth += char == "["
        depth -= char == "]"
        if char == ":" and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    return [*parts, current]


def rule_for(name: str) -> tuple[tuple, str] | None:
    """((media rank, variant count, order, name), css) of one class name; None when it is not a utility."""
    *variants, last = _split(name)
    important = last.startswith("!")
    base = last[1:] if important else last
    negative = base.startswith("-")
    found = utility(base[1:] if negative else base, negative)
    if found is None or not found[1]:
        return None
    prefix, declarations, suffix = found
    selector, group, media, rank = "." + _escape(name), "", [], 0
    for variant in variants:
        if variant in BREAKPOINTS:
            media.append(f"(min-width: {BREAKPOINTS[variant]}px)")
            rank = max(rank, list(BREAKPOINTS).index(variant) + 2)
        elif variant == "dark":
            media.append("(prefers-color-scheme: dark)")
            rank = max(rank, 1)
        elif variant in PSEUDO:
            selector += PSEUDO[variant]
        elif variant in GROUP:
            group = GROUP[variant]
        else:
            return None
    if important:
        declarations = "; ".join(f"{part.strip()} !important" for part in declarations.split(";"))
    css = f"{group}{selector}{suffix} {{ {declarations}; }}"
    for query in media:
        css = f"@media {query} {{ {css} }}"
    return (rank, len(variants), ORDER.get(prefix, len(ORDER)), name), css + "\n"


def class_names(code: str) -> list[str]:
    """Every whitespace-separated word of the code's string literals (className, clsx(...), conditions), once; the
    literals inside a template's ${...} too."""
    found: dict[str, None] = {}
    pending = [code]
    while pending and len(found) < MAX_CLASSES:
        for match in _LITERALS.finditer(pending.pop()):
            text = next(group for group in match.groups() if group is not None)
            if match.group(3) is not None:
                pending.extend(_PLACEHOLDER.findall(text))
            for word in _PLACEHOLDER.sub(" ", text).split():
                if _TOKEN.match(word) and len(word) <= 80:
                    found.setdefault(word)
    return list(found)[:MAX_CLASSES]


def stylesheet(code: str) -> str:
    rules = [rule for rule in map(rule_for, class_names(code)) if rule is not None]
    if len(rules) < MIN_UTILITIES or "className" not in code:
        return ""
    names = {name for (_, _, _, name), _ in rules}
    animations = "".join(KEYFRAMES[key][1] + "\n" for key in KEYFRAMES
                         if any(name.rsplit(":", 1)[-1] == f"animate-{key}" for name in names))
    if any("dark:" in name for name in names):
        scheme = DARK_BODY
    elif any(_FIXED_COLOUR.search(css) for _, css in rules):
        scheme = LIGHT_ONLY                     # its own colours were chosen for a light page: kept light
    else:
        scheme = THEMED_BODY                    # no colour of its own: light or dark with the viewer
    container = ("".join(f"@media (min-width: {width}px) {{ .container {{ max-width: {width}px; }} }}\n"
                         for width in BREAKPOINTS.values()) if "container" in names else "")
    return PREFLIGHT + scheme + "".join(css for _, css in sorted(rules)) + container + animations
