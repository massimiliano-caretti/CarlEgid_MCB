"""
Mermaid (mermaid.js.org): reading and writing flowcharts (flowchart / graph), sequence, class, ER and state diagrams.

Reading is a line parser of the documented syntax, not Mermaid itself: node shapes, every link kind (--> --- -.->
==> --o --x <-->, labels |text| and -- text -->, chains A --> B --> C and A & B --> C), nested subgraphs; sequence
participants / actors with aliases, every message arrow, notes, loop / alt / else / opt / par / critical / break
blocks; class bodies, members, annotations, every relation with cardinalities; ER entities with attributes and the
crow's-foot cardinalities; states, [*] start / end per composite state, composite states, <<choice>> / <<fork>>.
Styling lines (classDef, class, style, linkStyle, click) are kept verbatim for a Mermaid round trip and ignored by
the drawing. Front matter (--- title: ... ---) gives the title; %% comments and %%{init}%% directives are skipped.

Markdown: fenced ```mermaid blocks are found by fenced_blocks().
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, classes, er, flowchart, sequence, state, reader, writer. Every name of the
# old module stays importable from here: its imports, then its definitions (re-exports).
import bisect
import re

from engine.formats.diagrams.model import (Cluster, DiagramError, Edge, Fragment, Graph, Message, Note, check_source, clip,
                                   normal_direction, safe_id)

from engine.formats.diagrams.mermaid.common import (
    FENCE_OPEN,
    HEADERS,
    MAX_LINE_CHARS,
    STYLE_LINE,
    _header,
    _keep_style,
    _lines,
    _strip_comment,
    fenced_blocks,
    looks_like_mermaid,
    unquote,
)
from engine.formats.diagrams.mermaid.classes import (
    CLASS_NAME,
    END_HEADS,
    HEAD_TOKENS,
    RELATION,
    _class_node,
    _parse_class,
)
from engine.formats.diagrams.mermaid.er import (
    ER_LEFT,
    ER_RELATION,
    ER_RIGHT,
    _parse_er,
)
from engine.formats.diagrams.mermaid.flowchart import (
    NODE_ID,
    PLAIN_LINK,
    SHAPE_DELIMITERS,
    TEXT_LINK,
    _link,
    _parse_chain,
    _parse_flowchart,
    _parse_group,
    _parse_node_ref,
    _split_statements,
)
from engine.formats.diagrams.mermaid.sequence import (
    BLOCKS,
    SEQ_ARROWS,
    SEQ_MESSAGE,
    _parse_sequence,
    _participant,
)
from engine.formats.diagrams.mermaid.state import (
    STATE_EDGE,
    _inside,
    _open_composite,
    _parse_state,
    _state,
)
from engine.formats.diagrams.mermaid.reader import (
    parse,
)
from engine.formats.diagrams.mermaid.writer import (
    CARD_LEFT,
    CARD_RIGHT,
    WRITE_SHAPES,
    _ids,
    _link_token,
    _one_line,
    _quote,
    _write_class,
    _write_er,
    _write_flowchart,
    _write_sequence,
    _write_state,
    write,
)
