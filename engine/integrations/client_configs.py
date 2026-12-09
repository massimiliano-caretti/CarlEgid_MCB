"""
Ready-to-paste configurations of the coding clients that can use CarlEgid (Settings > Integrations).

The engine speaks three client protocols under /v1 (docs/CLIENTS.md): OpenAI Chat Completions (Continue, Cline,
OpenCode, Aider), OpenAI Responses (Codex CLI) and Anthropic Messages (Claude Code-compatible clients); Zed and
JetBrains talk to `carlegid acp` (the Agent Client Protocol server of the CLI, integrations/cli/carlegid_cli/acp.py)
over stdio. client_configs() fills URL, key and model into each client's own configuration format.

The key (engine/integrations/openai_api_key.py: data/secrets/openai_api_key) is MASKED unless reveal=True: the route that reveals it is owner-only, and
a revealed configuration is built only on an explicit click. Without a key, "local" is written (any text works:
only requests from this computer are accepted then).

probe(): the "Test connection" button. It asks the engine's own /v1/models exactly as a client would (same URL,
same Authorization header) and reports whether the key is accepted and the chosen model is listed. Nothing else
is called and nothing is changed. The full check of one client ("Check this client", `carlegid connect CLIENT
--check`: one short prompt and one tool call the way that client sends them) is engine/integrations/client_check.py.
"""

from __future__ import annotations

import json
import shutil
import ssl
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[2]
AGENT_MODEL = "carlegid"
NO_KEY = "local"
PROBE_TIMEOUT_S = 10.0


def mask_key(key: str) -> str:
    if not key:
        return ""
    return "•" * 8 + key[-4:] if len(key) > 8 else "•" * 8


def engine_base_url(settings) -> str:
    server = settings.server
    scheme = "https" if server.tls_enabled else "http"
    return f"{scheme}://127.0.0.1:{server.engine_port}"


def acp_command() -> dict[str, Any]:
    """How an editor starts `carlegid acp`: the installed launcher, or CarlEgid's Python with the CLI on PYTHONPATH."""
    launcher = shutil.which("carlegid") or (str(Path.home() / ".local" / "bin" / "carlegid")
                                            if (Path.home() / ".local" / "bin" / "carlegid").exists() else "")
    if launcher:
        return {"command": launcher, "args": ["acp"], "env": {}, "installed": True}
    return {"command": sys.executable, "args": ["-m", "carlegid_cli", "acp"],
            "env": {"PYTHONPATH": str(PROJECT_DIR / "integrations" / "cli")}, "installed": False}


def authority_trust(settings) -> dict[str, Any]:
    """How a client trusts the engine's HTTPS: the local authority's PUBLIC certificate (engine/core/platform/tls.py)
    and the variable each kind of client reads ({} over http or before the authority exists)."""
    from engine.core.platform.tls import authority_files

    if not settings.server.tls_enabled:
        return {}
    authority, _ = authority_files(settings.paths.data_dir)
    if not authority.exists():
        return {}
    path = str(authority)
    # Node clients ADD it to their roots; Python and Rust clients read one bundle, so this is for a shell that only
    # talks to CarlEgid (or install the authority system-wide: docs/LOCAL_CERTIFICATE.md)
    return {"authority": path, "node": {"NODE_EXTRA_CA_CERTS": path}, "bundle": {"SSL_CERT_FILE": path}}


def _trust_lines(trust: dict, kind: str, comment: str = "#") -> str:
    if not trust:
        return ""
    names = trust.get(kind) or {}
    return "".join(f"{comment} HTTPS of CarlEgid's local authority: export {name}={value}\n"
                   for name, value in names.items())


def _codex(base: str, key: str, model: str, has_key: bool) -> str:
    lines = [f'model = "{model}"', 'model_provider = "carlegid"', "", "[model_providers.carlegid]", 'name = "CarlEgid"',
             f'base_url = "{base}/v1"', 'wire_api = "responses"']
    if has_key:
        lines.append('env_key = "CARLEGID_API_KEY"')
        return "\n".join(lines) + f"\n\n# in the shell that starts codex:\n# export CARLEGID_API_KEY={key}\n"
    return "\n".join(lines) + "\n"


def client_configs(settings, model: str = "", reveal: bool = False) -> dict[str, Any]:
    """Every client's configuration with URL, key (masked unless reveal) and model filled in."""
    from engine.integrations.openai_api_key import effective_api_key

    real_key = effective_api_key(settings)
    has_key = bool(real_key)
    key = (real_key if reveal else mask_key(real_key)) if has_key else NO_KEY
    model = (model or "").strip() or AGENT_MODEL
    base = engine_base_url(settings)
    trust = authority_trust(settings)
    acp = acp_command()
    acp_server = {"command": acp["command"], "args": acp["args"], "env": acp["env"]}
    clients = [
        {"id": "continue", "name": "Continue", "file": "~/.continue/config.yaml", "format": "yaml",
         "text": "models:\n"
                 f"  - name: CarlEgid ({model})\n    provider: openai\n    model: {model}\n"
                 f"    apiBase: {base}/v1\n    apiKey: {key}\n" + _trust_lines(trust, "node")},
        {"id": "cline", "name": "Cline", "file": "Settings > API Provider: OpenAI Compatible", "format": "text",
         "text": f"API Provider: OpenAI Compatible\nBase URL: {base}/v1\nAPI Key: {key}\nModel ID: {model}\n"
                 + _trust_lines(trust, "node", "")},
        {"id": "opencode", "name": "OpenCode", "file": "opencode.json", "format": "json",
         "text": json.dumps({"$schema": "https://opencode.ai/config.json", "provider": {"carlegid": {
             "npm": "@ai-sdk/openai-compatible", "name": "CarlEgid",
             "options": {"baseURL": f"{base}/v1", "apiKey": key}, "models": {model: {}}}}}, indent=2) + "\n"},
        {"id": "codex", "name": "Codex CLI", "file": "~/.codex/config.toml", "format": "toml",
         "text": _codex(base, key, model, has_key) + _trust_lines(trust, "bundle")},
        {"id": "aider", "name": "Aider", "file": ".aider.conf.yml", "format": "yaml",
         "text": f"openai-api-base: {base}/v1\nopenai-api-key: {key}\nmodel: openai/{model}\n"
                 + _trust_lines(trust, "bundle")},
        {"id": "claude_code", "name": "Claude Code-compatible clients", "file": "shell", "format": "shell",
         "text": f"export ANTHROPIC_BASE_URL={base}\nexport ANTHROPIC_AUTH_TOKEN={key}\nexport ANTHROPIC_MODEL={model}\n"
                 + "".join(f"export {name}={value}\n" for name, value in (trust.get("node") or {}).items())},
        {"id": "zed", "name": "Zed (ACP)", "file": "~/.config/zed/settings.json", "format": "json",
         "text": json.dumps({"agent_servers": {"CarlEgid": {"type": "custom", **acp_server}}}, indent=2) + "\n"},
        {"id": "jetbrains", "name": "JetBrains (ACP)", "file": "~/.jetbrains/acp.json", "format": "json",
         "text": json.dumps({"agent_servers": {"CarlEgid": acp_server}}, indent=2) + "\n"},
    ]
    return {"base_url": base, "model": model, "key_set": has_key, "key_masked": mask_key(real_key),
            "revealed": bool(reveal and has_key), "acp": {"installed": acp["installed"], "command": acp["command"]},
            "tls_self_signed": settings.server.tls_enabled and not trust, "trust": trust, "clients": clients}


async def probe(settings, model: str = "", transport=None) -> dict[str, Any]:
    """GET /v1/models of this engine as a client would: reachable, key accepted, model listed."""
    import httpx

    from engine.integrations.openai_api_key import effective_api_key

    key = effective_api_key(settings) or NO_KEY
    base = engine_base_url(settings)
    model = (model or "").strip() or AGENT_MODEL
    started = time.monotonic()
    try:
        # verified against the local authority when there is one; an engine of before (self-signed): this request
        # never leaves the computer
        authority = authority_trust(settings).get("authority")
        verify = ssl.create_default_context(cafile=authority) if authority else False
        async with httpx.AsyncClient(timeout=PROBE_TIMEOUT_S, verify=verify, transport=transport) as client:
            response = await client.get(f"{base}/v1/models", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as exc:
        return {"ok": False, "status": 0, "url": f"{base}/v1/models", "detail": f"{type(exc).__name__}: {exc}"[:300],
                "elapsed_ms": int((time.monotonic() - started) * 1000)}
    elapsed = int((time.monotonic() - started) * 1000)
    if response.status_code != 200:
        try:
            detail = str(response.json().get("detail") or response.text)[:300]
        except ValueError:
            detail = response.text[:300]
        return {"ok": False, "status": response.status_code, "url": f"{base}/v1/models", "detail": detail,
                "elapsed_ms": elapsed}
    try:
        names = [str(item.get("id")) for item in response.json().get("data") or [] if isinstance(item, dict)]
    except ValueError:
        names = []
    found = model in names or f"{model}:latest" in names
    return {"ok": found, "status": 200, "url": f"{base}/v1/models", "models": len(names), "model": model,
            "model_found": found, "detail": "" if found else f"model {model} is not listed by /v1/models",
            "elapsed_ms": elapsed}
