"""
Network-user isolation, route by route (engine/api/routes_*.py, engine/api/dependencies.py require_owner):

  - every route module is mounted by create_app (otherwise this inventory would miss its routes);
  - the routes WITHOUT the require_owner dependency are exactly the reviewed set below: a new route reachable by a
    user connected from the network fails here until someone decides it is per-user (and adds it) or owner-only
    (and gives it Depends(require_owner)). Routes of the set check ownership in their body (owned_conversation,
    per-user stores, access.restricted) and are covered by their own tests;
  - every route WITH require_owner answers 403 to a signed-in network user, before reading any parameter or body.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from fastapi.testclient import TestClient

from engine.api.dependencies import require_owner
from tests.unit.api.network_reachable import NETWORK_REACHABLE

API_DIR = Path(__file__).resolve().parents[3] / "engine" / "api"
LOCAL = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50001)


def _dependency_calls(dependant):
    yield dependant.call
    for sub in dependant.dependencies:
        yield from _dependency_calls(sub)


def route_modules() -> list[str]:
    """Every module under engine/api/ that may hold a router, as its dotted path below engine.api."""
    return sorted(".".join(path.relative_to(API_DIR).with_suffix("").parts) for path in API_DIR.rglob("*.py")
                  if path.name != "__init__.py" and path.parent != API_DIR)


def inventory() -> tuple[dict[str, set[str]], list[tuple[str, str]]]:
    """({module: routes without require_owner}, [(method, path) of the owner-only HTTP routes])."""
    reachable: dict[str, set[str]] = {}
    owner_only: list[tuple[str, str]] = []
    for name in route_modules():
        router = getattr(importlib.import_module(f"engine.api.{name}"), "router", None)
        if router is None:
            continue
        for route in router.routes:
            if not isinstance(route, (APIRoute, APIWebSocketRoute)):
                continue
            methods = sorted(route.methods) if isinstance(route, APIRoute) else ["WS"]
            if require_owner in set(_dependency_calls(route.dependant)):
                owner_only += [(method, route.path) for method in methods if method != "WS"]
            else:
                reachable.setdefault(name, set()).add(f"{','.join(methods)} {route.path}")
    return reachable, owner_only


def test_every_route_module_is_mounted_by_the_app():
    from engine.app.features import ROUTERS                # the app mounts its routers from this table (I217 M2)

    with_router = [name for name in route_modules()
                   if getattr(importlib.import_module(f"engine.api.{name}"), "router", None) is not None]
    assert len(with_router) > 40
    mounted = {spec.split(":")[0].removeprefix("engine.api.") for _, spec in ROUTERS}
    assert sorted(set(with_router) - mounted) == []


def test_routes_reachable_from_the_network_are_the_reviewed_ones():
    reachable, _ = inventory()
    found = {(module, route) for module, routes in reachable.items() for route in routes}
    reviewed = {(module, route) for module, routes in NETWORK_REACHABLE.items() for route in routes}
    assert sorted(found - reviewed) == [], ("new routes reachable by network users: add Depends(require_owner) or, "
                                           "when they are per-user and check ownership, add them to NETWORK_REACHABLE")
    assert sorted(reviewed - found) == [], "routes no longer reachable (or gone): remove them from NETWORK_REACHABLE"


@pytest.fixture()
def app(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL):        # starts and then closes the engine (lifespan)
        yield application


def test_every_owner_only_route_refuses_a_network_user(app):
    lan = TestClient(app, client=LAN)
    response = lan.post("/api/auth/register", json={"username": "network_user", "password": "segreta123-test-passphrase"})
    assert response.status_code == 200, response.text
    assert response.json()["user"]["role"] == "user"
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    _, owner_only = inventory()
    assert len(owner_only) > 100
    wrong = []
    for method, path in owner_only:
        url = re.sub(r"\{[^}]+\}", "0" * 32, path)
        kwargs = {"headers": headers}
        if method in ("POST", "PUT", "PATCH"):
            kwargs["json"] = {}
        status = lan.request(method, url, **kwargs).status_code
        if status != 403:
            wrong.append((method, path, status))
    assert wrong == []


def test_mcp_serve_routes_stay_owner_only():
    """They run CarlEgid's tools and, with ask_agent on, its domain agents: never reachable by a network user."""
    reachable, owner_only = inventory()
    assert "routes_mcp_serve" not in reachable
    assert {("GET", "/api/mcp-serve/tools"), ("POST", "/api/mcp-serve/call")} <= set(owner_only)


def test_invite_routes_stay_owner_only():
    """UNS-22: making, listing and revoking invite codes, their QR codes and the registration mode are the owner's;
    a network user only redeems a code, through POST /api/auth/register (reviewed above)."""
    reachable, owner_only = inventory()
    assert "routes.system.invites" not in reachable
    assert {("GET", "/api/invites"), ("POST", "/api/invites"), ("POST", "/api/invites/qr"),
            ("PUT", "/api/invites/mode"), ("POST", "/api/invites/{invite_id}/revoke")} <= set(owner_only)


def test_interface_mods_routes_stay_owner_only():
    """RG-9: the interface mods (a theme changes the owner's interface, a panel reads the to-do list) are the owner's
    alone; a panel's page is served by GET /a/_mod/... (the artifacts' page route: its signed key or 404)."""
    reachable, owner_only = inventory()
    assert "routes.system.interface_mods" not in reachable
    assert {("GET", "/api/interface-mods"), ("PUT", "/api/interface-mods"),
            ("POST", "/api/interface-mods/{name}/enable"), ("POST", "/api/interface-mods/{name}/disable"),
            ("DELETE", "/api/interface-mods/{name}"),
            ("GET", "/api/interface-mods/{name}/data/{collection}")} <= set(owner_only)   # what a panel reads
