"""
Remote use without opening ports: CarlEgid from the phone through a private VPN (Tailscale or WireGuard).

CarlEgid only DETECTS the VPN (installed? connected? addresses of this computer on it) and tells the user what to do:
the address to open on the phone, and the setup commands, which can be added to the "To do for you" list
(engine/memory/user_actions/). CarlEgid never runs sudo, never installs anything and never changes the VPN.

Rules that do not change: the interface must listen on the network (server.lan_access) for the VPN address to be
reachable; a device reached through the VPN is a network user (it signs in; without an admin account it has no
computer access); requests from the Internet are still refused. Peers of a Tailscale tailnet (100.64.0.0/10) are
accepted only when they reach this computer at its own VPN address (engine/core/platform/network.py, server.vpn_access).
Do not publish CarlEgid with `tailscale serve` / `tailscale funnel` or any other proxy on this computer: the requests
would arrive from 127.0.0.1, i.e. as the owner sitting at this computer. Such proxied requests are refused unless the
proxy is named in server.trusted_proxy (its X-Forwarded-For then gives the real client: engine/security/auth/access_policy.py).
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import platform
import shutil
from typing import Any, Awaitable, Callable

from engine.core.i18n import localization_fields, msg
from engine.core.platform.network import SHARED_ADDRESS_SPACE, vpn_interface_addresses
from engine.core.platform.processes import communicate
from engine.core.service_views import MemoryKnowledge
from engine.core.platform import spawn

Runner = Callable[[list[str]], Awaitable[tuple[int, str]]]
TAILSCALE_DOWNLOAD = "https://tailscale.com/download"


async def run_command(arguments: list[str], timeout_s: float = 8) -> tuple[int, str]:
    """A short read-only command (tailscale status...): (exit code, output); never raises."""
    try:
        process = await spawn.start(*arguments, stdin=asyncio.subprocess.DEVNULL,
                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return 1, ""
    try:
        out, _ = await communicate(process, timeout=timeout_s)   # a hung or abandoned CLI is stopped and reaped
        return process.returncode or 0, out.decode("utf-8", "replace")
    except asyncio.TimeoutError:
        return 1, ""


def install_command(system: str | None = None) -> str:
    system = (system or platform.system()).lower()
    if system == "darwin":
        return "brew install --cask tailscale"
    if system == "windows":
        return "winget install tailscale.tailscale"
    return "curl -fsSL https://tailscale.com/install.sh | sh"


async def detect(settings: Any, run: Runner | None = None, which: Callable[[str], str | None] | None = None,
                 interfaces: Callable[[], dict[str, list[str]]] | None = None) -> dict[str, Any]:
    """What is installed and connected, the addresses of this computer on the VPN and the URLs for the phone."""
    run, which = run or run_command, which or shutil.which
    found = (interfaces or vpn_interface_addresses)()
    tailscale: dict[str, Any] = {"installed": bool(which("tailscale")), "running": False, "ips": [], "dns_name": "",
                                 "backend_state": "", "serve_active": False}
    if tailscale["installed"]:
        code, out = await run(["tailscale", "status", "--json"])
        try:
            status = json.loads(out) if code == 0 or out.strip().startswith("{") else {}
        except ValueError:
            status = {}
        own = status.get("Self") or {}
        tailscale["backend_state"] = str(status.get("BackendState") or "")
        tailscale["running"] = tailscale["backend_state"] == "Running"
        tailscale["ips"] = [ip for ip in own.get("TailscaleIPs") or [] if _ipv4(ip)]
        tailscale["dns_name"] = str(own.get("DNSName") or "").rstrip(".")
        code, out = await run(["tailscale", "serve", "status", "--json"])
        try:
            serve = json.loads(out) if out.strip().startswith("{") else {}
        except ValueError:
            serve = {}
        tailscale["serve_active"] = bool(serve.get("TCP") or serve.get("Web") or serve.get("AllowFunnel"))
    if not tailscale["ips"]:              # the CLI may be missing or need permissions: the interface tells the same
        tailscale["ips"] = [ip for name, ips in found.items() if name.lower().startswith(("tailscale", "utun", "ts"))
                            for ip in ips if _ipv4(ip) and ipaddress.ip_address(ip) in SHARED_ADDRESS_SPACE]
        tailscale["running"] = tailscale["running"] or bool(tailscale["ips"])
    wireguard = {"installed": bool(which("wg") or which("wg-quick")),
                 "interfaces": {name: ips for name, ips in found.items() if name.lower().startswith("wg")}}
    wireguard["running"] = any(wireguard["interfaces"].values())
    server = settings.server
    scheme = "https" if server.lan_access and server.https else "http"
    addresses = list(dict.fromkeys(tailscale["ips"] + [ip for ips in wireguard["interfaces"].values() for ip in ips]))
    urls = [f"{scheme}://{ip}:{server.interface_port}" for ip in addresses] if server.lan_access else []
    if server.lan_access and tailscale["dns_name"] and tailscale["dns_name"] in (server.allowed_hosts or []):
        urls.append(f"{scheme}://{tailscale['dns_name']}:{server.interface_port}")
    detection = {"tailscale": tailscale, "wireguard": wireguard, "lan_access": bool(server.lan_access),
                 "vpn_access": bool(getattr(server, "vpn_access", True)), "https": scheme == "https", "urls": urls,
                 "ready": bool(urls)}
    detection["steps"] = setup_steps(detection)
    return detection


def _ipv4(text: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(text), ipaddress.IPv4Address)
    except ValueError:
        return False


def setup_steps(detection: dict[str, Any], system: str | None = None) -> list[dict[str, Any]]:
    """What the user still has to do (title, why, command, check): CarlEgid shows them and can add them to the to-do list."""
    tailscale, wireguard = detection["tailscale"], detection["wireguard"]
    steps = []
    if not tailscale["installed"] and not wireguard["running"]:
        steps.append({"key": "install", "title": msg("Install Tailscale on this computer"),
                      "why": msg("A private VPN lets the phone reach CarlEgid from anywhere without opening ports."),
                      "command": install_command(system), "check": {"kind": "program", "name": "tailscale"}})
    if tailscale["installed"] and not tailscale["running"]:
        steps.append({"key": "up", "title": msg("Connect this computer to your Tailscale network"),
                      "why": msg("Sign in with the same account you will use on the phone."),
                      "command": "sudo tailscale up", "check": None})
    if not detection["lan_access"]:
        steps.append({"key": "lan_access", "title": msg("Let CarlEgid accept connections from your devices"),
                      "why": msg("Add these lines to config/settings.local.yaml, then restart CarlEgid. Devices still sign in "
                                 "and get no access to the computer."),
                      "command": "server:\n  lan_access: true", "check": None})
    if tailscale["serve_active"]:
        steps.append({"key": "serve", "title": msg("Stop publishing CarlEgid with tailscale serve / funnel"),
                      "why": msg("Through a proxy on this computer every request looks like the owner at this computer."),
                      "command": "tailscale serve reset", "check": None})
    if not wireguard["running"]:
        steps.append({"key": "phone", "title": msg("Install Tailscale on the phone and sign in with the same account"),
                      "why": msg("Then open CarlEgid at the address shown in Settings > Remote access and sign in."),
                      "command": "", "check": None, "url": TAILSCALE_DOWNLOAD})
    return steps


def add_steps_to_user_actions(services: MemoryKnowledge, user_id: str | None, steps: list[dict[str, Any]]) -> list[dict]:
    """The setup steps as items of "To do for you" (no duplicates: the store merges them)."""
    from engine.memory.user_actions import OPEN, public, user_action_store

    store = user_action_store(services)
    created = []
    for step in steps:
        fields = {"why": str(step["why"]), "command": step.get("command") or "", "priority": "normal",
                  "origin": "remote_access", **localization_fields(step["title"], "title_"),
                  **localization_fields(step["why"], "why_")}
        if step.get("check"):
            fields["check"] = step["check"]
        item, _ = store.create(user_id, str(step["title"]), status=OPEN, **fields)
        created.append(public(item))
    return created
