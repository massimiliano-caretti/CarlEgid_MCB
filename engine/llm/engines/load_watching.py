"""
The load profile (RT-5, load_profile.py) of a colibrì / vLLM / Strata start of lifecycle.py: which files the start reads
and the watch around it. lifecycle._start imports this module at a start only.

  weights_of(engine, model_path)  the files the server reads: colibrì's import folder AND the GGUF it was imported from,
                                  vLLM's safetensors, the model file of Strata's run config; any other file as it is,
                                  a folder's weight files (WEIGHT_SUFFIXES) otherwise
  begin(...)                      a LoadWatch (the server's whole process group: vLLM runs its engine core apart),
                                  its before() done off the event loop; NULL (does nothing) with engines.load_profile off
  end(...)                        finished with the start's outcome and published (live metrics, speeds store)
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

WEIGHT_SUFFIXES = (".gguf", ".safetensors", ".bin", ".strata", ".pt")
MAX_FILES = 64


class _Null:
    """No measure (engines.load_profile off, or the watch could not be made): every hook does nothing."""
    finished = True

    def started(self, pid: int) -> None:
        pass

    def sample(self) -> None:
        pass

    def healthy(self) -> None:
        pass


NULL = _Null()


def _folder_files(folder: Path) -> list[str]:
    try:
        found = [child for child in folder.iterdir() if child.is_file() and child.suffix.lower() in WEIGHT_SUFFIXES]
    except OSError:
        return []
    return [str(child) for child in sorted(found)[:MAX_FILES]]


def weights_of(engine: str, model_path: str) -> list[str]:
    """The files a start of `engine` with `model_path` reads (see the module docstring); [] when none is readable."""
    from engine.llm.engines import COLIBRI, STRATA
    from engine.llm.engines import identity

    path = Path(os.path.expanduser(str(model_path or "")))
    if not model_path:
        return []
    if engine == STRATA and path.is_file():
        config = identity.strata_config(path)
        if config is not None and config.model_file:
            return [os.path.expanduser(config.model_file)]
    if engine == COLIBRI and path.is_dir():
        found = identity.colibri_import(path)
        source = [found.weights.path] if found is not None and found.weights is not None else []
        return source + _folder_files(path)
    if path.is_file():
        return [str(path)]
    return _folder_files(path) if path.is_dir() else []


async def begin(lifecycle: Any, engine: str, values: dict[str, Any], log: Path, offset: int) -> Any:
    from engine.llm.engines import load_probe
    from engine.llm.engines.load_profile import LoadWatch, enabled

    if not enabled(lifecycle._engines_settings()):
        return NULL
    try:
        watch = LoadWatch(engine, str(values.get("model_id") or ""), weights_of(engine, str(values.get("model_path"))),
                          log=str(log), log_offset=offset, data_dir=lifecycle.folder.parent, group=True,
                          probe=getattr(lifecycle, "load_probe", None) or load_probe)
        await asyncio.to_thread(watch.before)
        return watch
    except Exception as exc:                             # a measure never stops a start
        logger.warning("Load of %s not measured: %s", engine, exc)
        return NULL


async def end(lifecycle: Any, watch: Any, outcome: Any) -> None:
    if watch is NULL or watch.finished or watch.pid is None:     # never started (a port taken, one still running)
        return
    try:
        from engine.llm.engines.load_profile import publish

        await asyncio.to_thread(watch.finish, bool(outcome.ok), str(outcome.reason or ""))
        await publish(watch, lifecycle._gpu)
    except Exception as exc:
        logger.warning("Load of %s not measured: %s", watch.engine, exc)


__all__ = ["NULL", "begin", "end", "weights_of"]
