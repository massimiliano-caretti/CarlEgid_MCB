"""
Central configuration of the engine logging.
"""

import logging
import sys

from engine.core.log_context import ContextFilter, RedactionFilter

# %(context)s: "[t=<turn> c=<chat> j=<job> a=<agent>] " of the work the line belongs to, "" outside (log_context.py)
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(context)s%(message)s"


def configure_logging(level: int = logging.INFO) -> None:
    """Sets a single handler on stdout with a readable format, the work's ids and secrets masked."""
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%H:%M:%S"))
    handler.addFilter(ContextFilter())
    from engine.core.temporary_log_filter import TemporaryChatFilter
    handler.addFilter(TemporaryChatFilter())         # a temporary chat's lines: metadata only, never its content
    handler.addFilter(RedactionFilter())
    root.addHandler(handler)
    root.setLevel(level)
    # Reduces the noise of the HTTP libraries
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
