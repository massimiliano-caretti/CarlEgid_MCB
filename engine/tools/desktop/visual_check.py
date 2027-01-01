"""
DESK-16's visual check, the pure part: what the coding agent asks the desktop agent to look at (VisualRequest), what
the desktop agent answers (VisualVerdict, with VisualFinding evidence), and the rules that read an app's window from
its accessibility tree and ONE frame held in memory. No I/O here: visual_run.py reads the window, the coding side
(engine/coding/verification/visual_handoff.py) asks and acts on the verdict. Imported on use only.

  visible   the element is shown (exposed by the program, not hidden), has a size, and its whole box lies inside its
            window and on the screen (a button drawn at x=2000 of a 400-pixel window is a defect, whatever the unit
            tests say)
  readable  the element's text can be told from its background on the frame: the WCAG contrast ratio between the
            crop's background colour and its most distant frequent colour is at least min_contrast (3.0 by
            default: WCAG's large-text / UI-component floor). Text the colour of its background is 1.0:1, a defect

A check that cannot be decided (no frame on this desktop, a box the program does not give) is NOT a pass: the verdict
is "not_verified" and the coding item stays open, like the streaming planner's "done only with proof" (DESK-11).
"""

from __future__ import annotations

from dataclasses import dataclass, field

VISIBLE, READABLE = "visible", "readable"
CHECK_KINDS = (VISIBLE, READABLE)
PASSED, DEFECTS, NOT_VERIFIED, REFUSED = "passed", "defects", "not_verified", "refused"
SIMULATION, BACKGROUND = "simulation", "background"          # the only modes of a visual check (never direct)
MIN_CONTRAST = 3.0
EDGE_TOLERANCE = 2                    # pixels of rounding an element's box may pass its window's edge by
INSET = 2                             # pixels left out of each side of a crop (borders, focus rings)
MIN_SHARE = 0.002                     # a colour counts as the text's when it covers this share of the crop at least
DECORATION = " \t≡•▸▾›»:"
CHECKED_ROLES = {"push button", "button", "toggle button", "link", "label", "heading", "check box", "radio button",
                 "menu item", "page tab", "static", "paragraph", "text", "entry"}
MAX_FINDINGS = 20


def normalise(label: str) -> str:
    return " ".join((label or "").strip(DECORATION).split()).casefold()


@dataclass(frozen=True)
class Check:
    kind: str                         # visible | readable
    element: str                      # the element's accessible name (its label)
    role: str = ""                    # narrows the match ("" = any role)
    min_contrast: float = MIN_CONTRAST

    def to_dict(self) -> dict:
        return {self.kind: self.element, **({"role": self.role} if self.role else {}),
                **({"min_contrast": self.min_contrast} if self.kind == READABLE else {})}


def parse_checks(raw) -> tuple[Check, ...]:
    """[{"visible": "Save"}, {"readable": "Total due", "min_contrast": 4.5, "role": "label"}] -> checks (unknown
    entries are dropped; an empty list means every named control and text of the window, both checks)."""
    checks = []
    for item in raw if isinstance(raw, (list, tuple)) else []:
        if not isinstance(item, dict):
            continue
        for kind in CHECK_KINDS:
            if isinstance(item.get(kind), str) and item[kind].strip():
                try:
                    floor = float(item.get("min_contrast") or MIN_CONTRAST)
                except (TypeError, ValueError):
                    floor = MIN_CONTRAST
                checks.append(Check(kind, item[kind].strip(), str(item.get("role") or ""), max(1.0, floor)))
    return tuple(checks)


@dataclass(frozen=True)
class VisualRequest:
    """What the coding side hands over: data only, never a callable or a handle."""
    window: str                       # the window's title, or a part of it (exactly one window must match)
    checks: tuple[Check, ...] = ()
    mode: str = SIMULATION            # simulation | background; anything else is refused (never direct)
    pid: int | None = None            # the process the coding side started (narrows the window when given)
    wait_s: float = 10.0              # how long the window may take to appear
    task: str = ""                    # the coding item this check belongs to (shown in the verdict)

    def to_dict(self) -> dict:
        return {"window": self.window, "checks": [check.to_dict() for check in self.checks], "mode": self.mode,
                "pid": self.pid, "wait_s": self.wait_s, "task": self.task}


@dataclass(frozen=True)
class VisualFinding:
    check: str                        # visible | readable | missing
    element: str
    role: str
    region: tuple[int, int, int, int] | None   # window coordinates [x, y, width, height]
    description: str

    def to_dict(self) -> dict:
        return {"check": self.check, "element": self.element, "role": self.role,
                "region": list(self.region) if self.region else None, "description": self.description}


@dataclass
class VisualVerdict:
    status: str                       # passed | defects | not_verified | refused
    mode: str
    window: str = ""
    findings: list[VisualFinding] = field(default_factory=list)
    why: str = ""                     # not_verified / refused: the reason
    checked: int = 0                  # checks decided
    ms: dict = field(default_factory=dict)
    frames: list = field(default_factory=list, repr=False, compare=False)   # PIL images: memory only, never saved

    @property
    def passed(self) -> bool:
        return self.status == PASSED

    def to_dict(self) -> dict:
        return {"status": self.status, "mode": self.mode, "window": self.window, "checked": self.checked,
                "findings": [finding.to_dict() for finding in self.findings], "why": self.why, "ms": dict(self.ms),
                "frames_in_memory": len(self.frames)}

    def for_model(self) -> str:
        head = f"Visual check by the desktop agent ({self.mode} mode, read only) of the window \"{self.window}\""
        if self.status == PASSED:
            return f"{head}: passed ({self.checked} check(s))."
        if self.status in (NOT_VERIFIED, REFUSED):
            return f"{head}: {self.status.replace('_', ' ')}: {self.why}"
        lines = [f"{head}: {len(self.findings)} visual defect(s) the tests do not catch:"]
        for finding in self.findings[:MAX_FINDINGS]:
            where = f" at {list(finding.region)}" if finding.region else ""
            lines.append(f"- {finding.role or 'element'} \"{finding.element}\"{where}: {finding.description}")
        return "\n".join(lines)


# --------------------------------------------------------------------------- #
# The rules
# --------------------------------------------------------------------------- #

def _luminance(colour) -> float:
    def channel(value: int) -> float:
        value = value / 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    red, green, blue = colour[:3]
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def contrast_ratio(first, second) -> float:
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def crop_contrast(image) -> float:
    """The contrast between the crop's background (its commonest colour) and its most distant frequent colour."""
    pixels = image.width * image.height
    colours = image.convert("RGB").getcolors(maxcolors=pixels + 1) or []
    if not colours:
        return 1.0
    colours.sort(reverse=True)
    background = colours[0][1]
    floor = max(2, int(pixels * MIN_SHARE))
    candidates = [colour for count, colour in colours[1:] if count >= floor]
    return max((contrast_ratio(background, colour) for colour in candidates), default=1.0)


def _inside_of(node: dict, other: dict) -> bool:
    path, outer = list(node.get("path") or []), list(other.get("path") or [])
    return len(path) > len(outer) and path[:len(outer)] == outer


def default_checks(nodes: list[dict]) -> tuple[Check, ...]:
    """Every named control and text of the window, visible and readable (the check when the project lists none)."""
    names, checks = set(), []
    for node in nodes:
        name = str(node.get("name") or "").strip()
        if name and node.get("role") in CHECKED_ROLES and normalise(name) not in names:
            names.add(normalise(name))
            checks += [Check(VISIBLE, name), Check(READABLE, name)]
    return tuple(checks)


def _matches(nodes: list[dict], check: Check, innermost: bool) -> list[dict]:
    wanted = normalise(check.element)
    found = [node for node in nodes if normalise(str(node.get("name") or "")) == wanted
             and (not check.role or node.get("role") == check.role)]
    if innermost:     # a label inside its button: the text is the label's
        return [node for node in found if not any(_inside_of(other, node) for other in found)]
    return [node for node in found if not any(_inside_of(node, other) for other in found)]


def _visible(node: dict, box, window_size, screen_box) -> str:
    """"" when the whole box is shown, else the defect in words."""
    x, y, width, height = box
    if width <= 0 or height <= 0:
        return "it has no size on the screen (0 x 0): not visible"
    window_w, window_h = window_size
    tolerance = EDGE_TOLERANCE
    if x < -tolerance or y < -tolerance or x + width > window_w + tolerance or y + height > window_h + tolerance:
        inside_w = max(0, min(x + width, window_w) - max(x, 0))
        inside_h = max(0, min(y + height, window_h) - max(y, 0))
        share = round(100 * inside_w * inside_h / (width * height))
        return (f"its box x={x}..{x + width}, y={y}..{y + height} lies outside its window (0..{window_w} x "
                f"0..{window_h}): {share}% of it can be seen")
    if screen_box is not None:
        origin_x, origin_y, screen_w, screen_h = screen_box
        left, top = origin_x + x, origin_y + y
        if left < -tolerance or top < -tolerance or left + width > screen_w + tolerance \
                or top + height > screen_h + tolerance:
            return (f"its box on the screen x={left}..{left + width}, y={top}..{top + height} lies outside the "
                    f"screen (0..{screen_w} x 0..{screen_h})")
    states = set(node.get("states") or ())
    if states and "showing" not in states and "visible" not in states:
        return "the program says it is not showing"
    return ""


def _readable(box, frame, window_size, floor: float) -> tuple[str, bool]:
    """("" = readable | the defect, decided). Not decided without a frame or with nothing of it in the window."""
    if frame is None:
        return "no frame of the window could be read on this desktop", False
    x, y, width, height = box
    left, top = max(0, x) + INSET, max(0, y) + INSET
    right = min(x + width, window_size[0], frame.width) - INSET
    bottom = min(y + height, window_size[1], frame.height) - INSET
    if right <= left or bottom <= top:
        return "nothing of it is inside the window to read", True
    ratio = crop_contrast(frame.crop((left, top, right, bottom)))
    if ratio < floor:
        return (f"its text has a contrast of {ratio:.2f}:1 against its background (at least {floor:.1f}:1 is "
                f"needed): it cannot be read"), True
    return "", True


def evaluate(checks: tuple[Check, ...], nodes: list[dict], window_size: tuple[int, int], frame=None,
             screen_box: tuple[int, int, int, int] | None = None) -> tuple[list[VisualFinding], int, list[str]]:
    """(the defects, the checks decided, why some could not be decided). Boxes are in window coordinates; the
    frame is the window's own image (its top-left is the window's), screen_box = (window x, window y, screen w, h)."""
    findings, decided, undecided = [], 0, []
    for check in checks or default_checks(nodes):
        matched = _matches(nodes, check, innermost=check.kind == READABLE)
        if not matched:
            decided += 1
            findings.append(VisualFinding("missing", check.element, check.role, None,
                                          "no element of that name is shown in the window (missing or hidden)"))
            continue
        for node in matched:
            role, box = str(node.get("role") or ""), node.get("bounds")
            if not box or len(box) != 4:
                undecided.append(f"the program gives no box for \"{check.element}\"")
                continue
            box = tuple(int(value) for value in box)
            if check.kind == VISIBLE:
                defect, done = _visible(node, box, window_size, screen_box), True
            else:
                defect, done = _readable(box, frame, window_size, check.min_contrast)
            if not done:
                undecided.append(f"\"{check.element}\" ({check.kind}): {defect}")
                continue
            decided += 1
            if defect:
                findings.append(VisualFinding(check.kind, check.element, role, box, defect))
    return findings, decided, undecided


def verdict_status(findings: list, undecided: list[str]) -> str:
    """Defects first (they are certain); then anything undecided keeps it from passing."""
    if findings:
        return DEFECTS
    return NOT_VERIFIED if undecided else PASSED
