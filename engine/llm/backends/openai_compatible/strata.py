"""
A Strata server (`strata serve`, github.com/Niko1221/Strata, MIT) on THIS computer as one more local backend, OFF by
default (remote_models.strata, engine/core/settings/models.py StrataSettings), with the same guarantees as colibrì:
it is one of the local servers of local_server.py (loopback only, health first, tools on, never the router or network
users, no confidential-chat dialog, the GPU coordinator's shared use, chat priority). Its models are listed as
"<model>@strata" (the run config's model_name). What is Strata's own:

  - API on port 8797 here (every port of 8780-8789 is CarlEgid's, 8790-8795 another program's); GET /health at the
    server's root (200 with "loaded": false while its model is unloaded); it also speaks Anthropic's /v1/messages,
    which CarlEgid does not use (the OpenAI chat completions are the one wire of local_server.py);
  - started from a run config (strata-<model>.json, written by `strata launch` into ~/.local/share/strata/install;
    one made with --model-path reads the owner's own GGUF where it is): `strata serve --profile <run config>
    --offline`. --offline keeps Strata's own MCP / tool subprocesses and remote image fetches off: CarlEgid runs the
    tools. A run config with MCP servers or before_load commands is refused with --offline (Strata's own check). Its
    "exe" may be "component:<name>": Strata finds the engine in its components folder (STRATA_COMPONENTS_DIR, else
    ~/.local/share/strata/components), with no variable of CarlEgid's;
  - its key, when the run config or STRATA_API_KEY sets one: remote_models.strata.api_key_env names the variable;
  - the turn's reasoning choice as `reasoning_effort` none / low / medium / high (endpoints.EFFORT_LEVEL);
  - its VRAM: Strata holds its model on the GPU, and POST /unload gives the VRAM back while the server keeps running
    (409 while a request runs; ?wait=N waits for it), the next request loading the model again. Where CarlEgid must
    give the GPU back from a Strata it started (another engine starting, a calibration measure ending), it asks for
    /unload first and stops the server only when that fails (engine/llm/engines/lifecycle.py release). A Strata
    CarlEgid did not start is never unloaded nor stopped.

CarlEgid does not install Strata; it starts and stops it only with the engine selector on (engines.selector,
engine/llm/engines/lifecycle.py; docs/CLIENTS.md has the command tested on this machine).
"""

from __future__ import annotations

from typing import Any

from engine.llm.backends.openai_compatible.endpoints import Endpoint
from engine.llm.backends.openai_compatible.local_server import STRATA, server_endpoints
from engine.llm.backends.openai_compatible.local_server import settings_of as _settings_of
from engine.llm.backends.openai_compatible.local_server import switched_on as _switched_on

SERVER = STRATA
NAME = STRATA.name
LABEL = STRATA.label
DEFAULT_URL = STRATA.default_url
UNLOADED = ("unloaded", "not loaded")      # POST /unload's answers that leave no model on the GPU


def settings_of(section: Any) -> Any:
    """remote_models.strata as its settings object (absent = off)."""
    return _settings_of(STRATA, section)


def switched_on(section: Any) -> bool:
    return _switched_on(STRATA, section)


def strata_endpoints(section: Any) -> dict[str, Endpoint]:
    """{"strata": its endpoint} when remote_models.strata.enabled and its address is loopback; else {}."""
    return server_endpoints(STRATA, section)


__all__ = ["DEFAULT_URL", "LABEL", "NAME", "SERVER", "UNLOADED", "settings_of", "strata_endpoints", "switched_on"]
