"""
RT-9 (engines.llamacpp_router, off by default): the command line and the models preset of llama.cpp's router mode.
Pure: no process, no file, no request (router_host.py runs the router).

The router (llama-server b13043 lists it in --help: --models-dir, --models-preset, --models-max,
--models-memory-margin, --models-autoload / --no-models-autoload) is ONE llama-server that starts a child server per
model it loads, sends each request to the child of its "model" field, keeps at most --models-max models loaded and
unloads the least recently used one until a new load leaves --models-memory-margin MiB free per device. It is the
other manager RT-9 compares with CarlEgid's own (one server, the VRAM planned by CarlEgid, a restart at every swap).

The preset (an INI file, one section per model of the catalogue, named by the name CarlEgid serves it under): each
section holds what CarlEgid's own start gives that model (the weights, its draft and chat template, the KV cache type,
flash attention, the context of the catalogue, its slots) but none of CarlEgid's VRAM plan (-ngl, --n-cpu-moe,
--override-tensor, --fit*, the split over the cards): llama.cpp's own --fit (on by default in b13043) places each load
in what is free, which is the very thing compared. Keys are the long option names without their dashes; a bare flag
is "true"; an option given twice is one comma-separated value only where llama.cpp reads a list (--lora,
--override-tensor); anything else repeated, a positional word, or a value an INI line cannot carry (";", "#", a line
break) refuses the section: that model keeps CarlEgid's own manager (never a guessed preset).

The memory margin is the reserve CarlEgid keeps free on this GPU (DetectionMixin._reserve_mb: llamacpp.vram_reserve_mb
or the reserve measured for the card's size); no GPU measured = no margin = the router is not used (unknown is
today's behaviour, never 0, which would turn llama.cpp's LRU unloading off).
"""

from __future__ import annotations

from typing import Any

# The router's options this build must list (--models-autoload is optional: without it the router autoloads)
ROUTER_FLAGS = ("--models-preset", "--models-max", "--models-memory-margin")
NO_AUTOLOAD = "--no-models-autoload"
MODELS_MAX = 2                   # the model in use and the one before it (a swap back costs no load when both fit)

# Short spellings CarlEgid's own start uses, as the long option names the preset keys are made of
LONG = {"-m": "model", "-c": "ctx-size", "-ngl": "n-gpu-layers", "-a": "alias", "-t": "threads", "-tb": "threads-batch",
        "-b": "batch-size", "-ub": "ubatch-size", "-md": "model-draft", "-ot": "override-tensor", "-fa": "flash-attn",
        "-np": "parallel", "-ctk": "cache-type-k", "-ctv": "cache-type-v", "-mm": "mmproj", "-sm": "split-mode",
        "-ts": "tensor-split", "-fit": "fit", "-fitt": "fit-target"}
# CarlEgid's VRAM plan and the addresses the router gives its children itself: never in a section
LEFT_OUT = frozenset({"n-gpu-layers", "gpu-layers", "n-cpu-moe", "cpu-moe", "override-tensor", "fit", "fit-target",
                      "fit-ctx", "tensor-split", "split-mode", "main-gpu", "no-op-offload", "op-offload", "host",
                      "port", "alias", "slot-save-path", "log-verbosity", "no-webui", "metrics",
                      "sleep-idle-seconds"})
LIST_KEYS = frozenset({"lora", "lora-scaled", "override-tensor", "shard"})
BAD_VALUE = (";", "#", "\n", "\r")


def supported(features: Any) -> bool:
    """This build lists the router's options (b13043 does; an older one runs CarlEgid's own manager only)."""
    return all(features.has(flag) for flag in ROUTER_FLAGS)


def _key(flag: str) -> str:
    return LONG.get(flag, flag.lstrip("-"))


def section(args: list[str]) -> dict[str, str]:
    """
    The preset keys of one model from the options CarlEgid's own start would pass it (no binary; ValueError when a
    word cannot be written as a key, see the module docstring). The VRAM plan and the addresses are left out.
    """
    keys: dict[str, str] = {}
    index = 0
    while index < len(args):
        word = str(args[index])
        if not word.startswith("-") or word == "-":
            raise ValueError(f"a positional word in the options: {word!r}")
        value = "true"
        following = args[index + 1] if index + 1 < len(args) else None
        if following is not None and (not str(following).startswith("-") or _number(str(following))):
            value, index = str(following), index + 1
        index += 1
        key = _key(word)
        if key in LEFT_OUT:
            continue
        if any(mark in value for mark in BAD_VALUE):
            raise ValueError(f"the value of {word} cannot be written in an INI line")
        if key in keys:
            if key not in LIST_KEYS:
                raise ValueError(f"{word} given twice")
            value = f"{keys[key]},{value}"
        keys[key] = value
    if "model" not in keys:
        raise ValueError("no model file")
    return keys


def _number(text: str) -> bool:
    try:
        float(text)
        return True
    except ValueError:
        return False


def preset_text(sections: dict[str, dict[str, str]]) -> str:
    """The INI file of every section, in a stable order (the same catalogue writes the same bytes)."""
    lines = ["; written by CarlEgid (RT-9, engines.llamacpp_router): one section per model of its catalogue", ""]
    for name in sorted(sections):
        if not name or any(mark in name for mark in (*BAD_VALUE, "[", "]")):
            continue
        lines.append(f"[{name}]")
        lines += [f"{key} = {value}" for key, value in sorted(sections[name].items())]
        lines.append("")
    return "\n".join(lines)


def margin_mb(total_mb: int, reserve_mb: int) -> int | None:
    """--models-memory-margin: the reserve measured for this GPU; None when the GPU was not measured."""
    if int(total_mb or 0) <= 0 or int(reserve_mb or 0) <= 0:
        return None
    return int(reserve_mb)


def router_args(binary: str, preset: str, *, host: str, port: int, margin: int, features: Any,
                models_max: int = MODELS_MAX) -> list[str]:
    """The router's command line: the preset, its address, the models it may keep, the margin; it loads a model only
    when CarlEgid asks (POST /models/load), never at a request for a model it was not asked to load."""
    args = [binary, "--models-preset", preset, "--host", host, "--port", str(int(port)),
            "--models-max", str(max(1, int(models_max))), "--models-memory-margin", str(int(margin))]
    if features.has(NO_AUTOLOAD):
        args.append(NO_AUTOLOAD)
    for flag in ("--no-webui", "--metrics"):
        if features.has(flag):
            args.append(flag)
    return args


__all__ = ["MODELS_MAX", "ROUTER_FLAGS", "margin_mb", "preset_text", "router_args", "section", "supported"]
