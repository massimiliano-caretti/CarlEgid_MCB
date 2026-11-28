"""
PlantUML (plantuml.com): reading and writing sequence, class and activity diagrams, and the plain `A --> B`
description diagrams (components, use cases, deployment boxes) read as flowcharts.

Reading is a line parser of the documented syntax between @startuml and @enduml (both optional), not PlantUML:
  sequence  participant / actor / boundary / control / entity / database / collections / queue (with `as` aliases),
            messages -> --> ->> -\\ -x <- <-- (and ? / [ ] ends dropped), notes, alt / else / opt / loop / par /
            break / critical / group ... end, title
  class     class / abstract class / interface / enum / annotation / entity with bodies, stereotypes, generics,
            packages / namespaces as groups, relations <|-- *-- o-- --> ..> ..|> -- .. with "1" / "*" labels and
            `: label`, `Class : member` lines
  activity  the new syntax: start, stop, end, :action;, if / elseif / else / endif, while / endwhile, repeat /
            repeat while, fork / fork again / end fork, swimlanes |Lane| as groups, notes skipped
The kind is decided from the content (an activity keyword, a class body or relation, otherwise messages ->).
Preprocessor lines (!include, !define, !theme...) and skinparam are kept for a round trip and never followed:
nothing outside the text is read.
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: syntax, read, write. Every name of the old module stays importable from here: its
# imports, then its definitions (re-exports).
import re

from engine.formats.diagrams.model import (SHAPES, Cluster, DiagramError, Edge, Fragment, Graph, Message, Note, check_source,
                                   clip, safe_id)

from engine.formats.diagrams.plantuml.syntax import (
    ACTIVITY_LINE,
    CLASS_ENDS,
    CLASS_RELATION,
    CLASS_WORDS,
    HEAD_OUT,
    KEEP_LINE,
    MAX_LINE_CHARS,
    PARTICIPANT_WORDS,
    SEQUENCE_ARROW,
    _body,
    _kind,
    _unquote,
    looks_like_plantuml,
)
from engine.formats.diagrams.plantuml.read import (
    DESC_RELATION,
    DESC_SHAPES,
    DESC_WORDS,
    ELEMENT,
    _Activity,
    _class,
    _element,
    _parse_activity,
    _parse_class,
    _parse_description,
    _parse_sequence,
    parse,
)
from engine.formats.diagrams.plantuml.write import (
    _name,
    _one_line,
    _write_class,
    _write_description,
    _write_sequence,
    write,
)
