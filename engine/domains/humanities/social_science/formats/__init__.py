"""
File formats of the social-science modules, read as untrusted data (XML through format_safety.safe_xml, zips through
SafeZip, SQLite opened read-only and immutable: the user's project is never changed).

  ELAN       read_eaf / write_eaf: tiers of time-aligned annotations (.eaf XML 3.0); eaf_from_transcript makes one
             tier per speaker from an SRT / VTT / "Name: words" transcript with time codes
  networks   read_graph: GEXF, GraphML, Pajek .net; graph_metrics: nodes, edges, density, components, degrees,
             betweenness (Brandes), closeness, clustering; write_graph: GEXF / GraphML / Pajek
  coding     read_qdpx (REFI-QDA project: NVivo / ATLAS.ti / MAXQDA / QualCoder / Taguette exchange),
             read_qualcoder (.qda SQLite), read_taguette (SQLite): codes, how often each is used, segments, memos
  IRaMuTeQ   read_result_folder: the files of an analysis folder (settings, report, CSV tables) summarised
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, elan, networks, coding, result_files. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import configparser
import re
import sqlite3
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from engine.formats.common.safety import SafeZip, safe_xml

from engine.domains.humanities.social_science.formats.common import (
    MAX_NODES_PATHS, MAX_SEGMENTS, _children, _iter, _local,
)
from engine.domains.humanities.social_science.formats.elan import (
    CUE, TIMECODE, _mime, _ms, eaf_from_transcript, read_eaf, write_eaf,
)
from engine.domains.humanities.social_science.formats.networks import (
    Graph, _betweenness, _bfs, _neighbours, _read_gexf, _read_graphml, _read_pajek, _reverse, _weight, graph_metrics,
    read_graph, write_graph,
)
from engine.domains.humanities.social_science.formats.coding import (
    _code_tree, _readonly, _source_text, _tables, read_coding_project, read_qdpx, read_qualcoder, read_taguette,
)
from engine.domains.humanities.social_science.formats.result_files import (
    TAG, _html_text, read_limesurvey_structure, read_result_folder, read_stats_archive,
)
