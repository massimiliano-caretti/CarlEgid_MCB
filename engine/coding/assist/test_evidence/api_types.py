"""
The shapes of a module's public API (agent.test_evidence): what api.py (Python) and js_api.py (JavaScript) read and
plan.py / objects.py turn into calls. Plain data; nothing here reads or runs code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.coding.assist.test_evidence.temporal import TimeFacts
from engine.coding.assist.test_evidence.values import Boundary


@dataclass
class Param:
    name: str
    annotation: str = ""
    default: object = None
    has_default: bool = False
    default_none: bool = False                        # the default is the literal None (an optional value)
    keyword_only: bool = False
    keys: list[str] = field(default_factory=list)     # keys read from it (mappings / objects)
    options: dict = field(default_factory=dict)       # JavaScript destructured options: name -> default
    attrs: list[str] = field(default_factory=list)    # attributes read from it (param.points): which class it is
    temporal: str = ""                                # used as "date" / "datetime" / "time" / "timedelta" ("": no)
    format: dict | None = None                        # the text format the code parses it with (texts.py)


@dataclass
class Func:
    name: str
    params: list[Param]
    signature: str
    line: int = 0
    is_async: bool = False
    returns: str = ""                                 # the return annotation (a factory returns a class)


@dataclass
class Klass:
    name: str
    init: Func | None
    methods: list[Func]
    line: int = 0
    factories: list[Func] = field(default_factory=list)   # classmethods / static methods that build one
    props: list[str] = field(default_factory=list)        # properties / getters: read like attributes
    record: bool = False                                  # a dataclass / NamedTuple: its fields are its __init__
    exception: bool = False
    checks: bool = False                                  # its constructor runs code (validation, __post_init__)


@dataclass
class ModuleApi:
    path: str                                         # relative to the project root
    language: str
    functions: list[Func] = field(default_factory=list)
    classes: list[Klass] = field(default_factory=list)
    boundaries: list[Boundary] = field(default_factory=list)
    decimal: bool = False
    scale: str = "1"
    module: str = ""                                  # Python: the dotted import path
    commonjs: bool = False
    choices: dict = field(default_factory=dict)       # name -> the literals it is compared with / looked up by
    time: TimeFacts = field(default_factory=TimeFacts)
    relations: list = field(default_factory=list)     # (a, operator, b, raises when true)
    constants: dict = field(default_factory=dict)     # name -> number text (module, class, defaults)
    imports: dict = field(default_factory=dict)       # name -> project module it comes from (rel path)
    base: str = ""                                    # Python: the folder to import it from, when not the root / src

    @property
    def names(self) -> list[str]:
        return [f.name for f in self.functions] + [k.name for k in self.classes]


COLLECTION_PREFIX = re.compile(r"^(default|all|valid|known|allowed|supported|standard)_?", re.IGNORECASE)


def stem(name: str) -> str:
    """'DEFAULT_COLUMNS' / 'columns' / 'column' -> 'column': how a parameter and a collection name meet."""
    text = COLLECTION_PREFIX.sub("", name.strip("_$")).replace("_", "").lower()
    if text.endswith("ies") and len(text) > 4:
        return text[:-3] + "y"
    if text.endswith(("sses", "xes", "ches", "shes")):
        return text[:-2]
    return text[:-1] if text.endswith("s") and not text.endswith("ss") and len(text) > 3 else text


def named_choices(api: ModuleApi, members: dict, used: list[tuple[str, str]]) -> None:
    """Choices from the module's own string collections, after those it already has: by name (`column` <-
    DEFAULT_COLUMNS) or because the code looks it up in a holder of that name (`this.columns.indexOf(to)`)."""
    by_stem: dict[str, list] = {}
    for name, values in members.items():
        strings = [v for v in values if isinstance(v, str) and v]
        if strings:
            by_stem.setdefault(stem(name), strings[:12])
    if not by_stem:
        return
    params = {p.name for f in api.functions for p in f.params}
    params |= {p.name for k in api.classes for m in k.methods + ([k.init] if k.init else []) for p in m.params}
    pairs = [(name, name) for name in sorted(params)] + list(used)
    for name, holder in pairs:
        if name in params and stem(holder) in by_stem:
            mine = api.choices.setdefault(name, [])
            mine += [value for value in by_stem[stem(holder)] if value not in mine][:max(0, 12 - len(mine))]


__all__ = ["Func", "Klass", "ModuleApi", "Param", "named_choices", "stem"]
