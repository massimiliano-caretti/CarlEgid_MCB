"""
Generation of the knowledge sections: the deterministic ones plus one optional batched model call (architecture
and conventions summary). Part of engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from engine.coding.knowledge.architecture import critical_modules, describe_architecture
from engine.coding.knowledge.base import SOURCE_SUFFIXES, _read, is_test_path, walk_sources
from engine.coding.knowledge.detection import detect_commands, extract_conventions, sample_files
from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Generation (deterministic + one optional batched model call)
# --------------------------------------------------------------------------- #

SUMMARY_PROMPT = """You document a software project for the engineers (and coding agents) who work on it.
From the FACTS below (detected automatically) write what is missing to understand the project, without repeating
the facts. Answer ONLY with JSON:
{{"architecture": ["at most 5 short bullets: main components, how they interact, where to start reading"],
"conventions": ["at most 4 short bullets: coding conventions visible in the samples and not already in the facts"]}}
Never invent files, commands or tools that are not in the facts or samples.

FACTS:
{facts}

CODE SAMPLES:
{samples}"""


def _bullets(lines: list[str]) -> str:
    return "\n".join(f"- {line}" for line in lines) if lines else ""


def deterministic_sections(root: Path) -> dict[str, str]:
    root = Path(root)
    files = walk_sources(root)
    commands = detect_commands(root)
    return {
        "Architecture": _bullets(describe_architecture(root, files)),
        "Commands": _bullets([f"{kind}: `{command}`" for kind, command in commands.items()]),
        "Conventions": _bullets(extract_conventions(root, files)),
        "Critical modules": _bullets(critical_modules(root, files)),
    }


def _samples_text(root: Path, limit_chars: int = 6000) -> str:
    files = [f for f in walk_sources(root, 3000) if not is_test_path(f)]
    parts, used = [], 0
    for relative in sample_files(root, files, SOURCE_SUFFIXES, 6):
        text = "\n".join(_read(root / relative, 4000).splitlines()[:40])
        chunk = f"### {relative}\n{text}"
        if used + len(chunk) > limit_chars:
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n\n".join(parts) or "(none)"


def _parse_summary(text: str) -> dict[str, list[str]]:
    match = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    result = {}
    for key, limit in (("architecture", 5), ("conventions", 4)):
        items = data.get(key) if isinstance(data, dict) else None
        if isinstance(items, list):
            result[key] = [" ".join(str(item).split())[:200] for item in items if str(item).strip()][:limit]
    return result


async def model_summary(services: ModelAccess, model_name: str, root: Path,
                        sections: dict[str, str]) -> dict[str, list[str]]:
    """One call to the resident model (the chat's model: no swap); {} when it fails or is not available."""
    if not model_name:
        return {}
    import asyncio

    facts = "\n\n".join(f"## {name}\n{body}" for name, body in sections.items() if body)
    samples = await asyncio.to_thread(_samples_text, root)
    prompt = SUMMARY_PROMPT.format(facts=facts[:6000], samples=samples)
    try:
        reply = await services.ollama.chat(model_name, [{"role": "user", "content": prompt}], think=False,
                                           options={"temperature": 0.2})
    except Exception as exc:
        logger.warning("Knowledge summary not written by the model: %s", exc)
        return {}
    return _parse_summary((reply or {}).get("content") if isinstance(reply, dict) else str(reply))


async def generate_sections(services: ModelAccess | None, root: Path, model_name: str = "") -> dict[str, str]:
    import asyncio

    sections = await asyncio.to_thread(deterministic_sections, root)
    use_model = services is not None and getattr(services.settings.agent, "knowledge_model_summary", True)
    if use_model and model_name:
        summary = await model_summary(services, model_name, root, sections)
        for key, title in (("architecture", "Architecture"), ("conventions", "Conventions")):
            extra = [line for line in summary.get(key, []) if line not in sections[title]]
            if extra:
                sections[title] = "\n".join(filter(None, [sections[title], _bullets(extra)]))
    return sections
