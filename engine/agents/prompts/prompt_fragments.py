"""
Alternative CODING_MODE prompt fragments (config/coding_prompt_fragments.yaml).

agent.coding_prompt_fragment names one fragment of the library ("" = none, the default: the prompt is unchanged).
The fragment is appended to the STABLE coding prompt right after CODING_MODE, so it is fixed for the whole chat and
the byte-exact prefix contract holds. The library is data: scripts/evolve/evolve_harness.py tries its fragments on the
coding bench as one knob among others, and the user adopts a winner by setting its name.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import yaml

from engine.core import yaml_fast

logger = logging.getLogger(__name__)

FRAGMENTS_FILE = Path(__file__).resolve().parents[3] / "config" / "coding_prompt_fragments.yaml"
MAX_FRAGMENT_CHARS = 600            # a fragment is a few lines: longer entries are refused (context cost per request)


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict[str, str]:
    try:
        raw = yaml_fast.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        logger.warning("Coding prompt fragments not read (%s): %s", path, exc)
        return {}
    if not isinstance(raw, dict):
        return {}
    fragments = {}
    for name, text in raw.items():
        text = " ".join(str(text or "").split())
        if text and len(text) <= MAX_FRAGMENT_CHARS:
            fragments[str(name)] = text
        elif text:
            logger.warning("Coding prompt fragment %r ignored: longer than %d characters", name, MAX_FRAGMENT_CHARS)
    return fragments


def load_fragments(path: Path | None = None) -> dict[str, str]:
    """name -> text of the library ({} when the file is missing or invalid). Never raises."""
    file = Path(path or FRAGMENTS_FILE)
    try:
        mtime = file.stat().st_mtime
    except OSError:
        return {}
    return dict(_load(str(file), mtime))


def coding_fragment_section(name: str | None, path: Path | None = None) -> str:
    """The section for the stable coding prompt ("" when no fragment is chosen or the name is unknown)."""
    name = str(name or "").strip()
    if not name:
        return ""
    text = load_fragments(path).get(name)
    if not text:
        logger.warning("Unknown coding prompt fragment %r (agent.coding_prompt_fragment): ignored", name)
        return ""
    return f"## Additional coding guidance\n{text}"


def canvas_section(documents: list[dict]) -> str:
    """Canvas documents of the chat, for the per-turn context note."""
    if not documents:
        return ""
    lines = "\n".join(f'- "{d["title"]}" (document_id: {d["id"]}, version {d["version"]}, {d["size"]} characters)'
                      for d in documents[:5])
    return ("## Canvas documents open in this chat\nThe user may have edited them by hand: read the current text with "
            "canvas_document(action='read') before changing it.\n" + lines)
