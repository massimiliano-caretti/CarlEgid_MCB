"""
Language server client: JSON-RPC over the server's stdin/stdout (asyncio, Content-Length framing).

One LspClient = one server process for one (project root, server language). It is created and started by the
manager (manager.py), which also restarts it after a crash and stops it when idle. Every request has a timeout
(a slow or stuck server never blocks a turn for long: the caller falls back to jedi / text search).

Documents are synchronised from DISK on demand: before a request about a file, sync_file() sends didOpen (first
time) or a full-text didChange (the file changed on disk since it was sent). Nothing is ever edited by the server:
workspace/applyEdit requests from the server are refused; edits are returned to the caller (refactor tool).

Public coordinates are 1-based lines and 1-based character columns; conversions to the negotiated LSP position
encoding (utf-16 by default, utf-8 / utf-32 when the server picks them) happen here.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: transport (idle shutdown, JSON-RPC messages), documents (sync from disk, positions),
# lsp_client (LspClient: state, lifecycle, requests; it inherits the two mixins). Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
import asyncio
import collections
import contextlib
import logging
import os
import signal
import time
from pathlib import Path
from typing import Any, Callable

from engine.coding.lsp.protocol import (SEVERITIES, SYMBOL_KINDS, UTF8, UTF16, UTF32, CallItem, Diagnostic, Location,
                                        LspError, LspTimeout, SymbolInfo, encode_message, from_lsp_position, lines_of,
                                        path_to_uri, read_message, to_lsp_position, uri_to_path)
from engine.coding.lsp import capabilities, mentions
from engine.coding.lsp.servers import ServerSpec, language_id

from engine.coding.lsp.client.transport import (
    MAX_RESULTS, SHUTDOWN_TIMEOUT_S, STDERR_LINES, STREAM_LIMIT, WRITE_TIMEOUT_S, TransportMixin, logger,
)
from engine.coding.lsp.client.documents import DocumentsMixin
from engine.coding.lsp.client.lsp_client import LspClient
