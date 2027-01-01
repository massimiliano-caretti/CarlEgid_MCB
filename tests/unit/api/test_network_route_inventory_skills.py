"""
The Skill Creator's routes (SKC-1, SKC-2) in the network route inventory: creating, importing, exporting and testing
skill folders, and the official catalogs, are the owner's alone (split from test_network_route_inventory.py).
"""

from __future__ import annotations

from tests.unit.api.test_network_route_inventory import inventory


def test_skill_creator_and_catalog_routes_stay_owner_only():
    """SKC-1: creating, importing and exporting skill folders writes and reads the owner's home and projects, and the
    official catalogs reach GitHub as the owner's work: require_owner on every one, never a network user's."""
    reachable, owner_only = inventory()
    assert "routes.knowledge.skill_creator" not in reachable and "routes.integrations.skill_catalog" not in reachable
    assert {("GET", "/api/skill-editor/locations"), ("POST", "/api/skill-editor/draft"),
            ("POST", "/api/skill-editor/create"), ("POST", "/api/skill-editor/import"),
            ("GET", "/api/skill-editor/export"), ("GET", "/api/skill-catalog"),
            ("POST", "/api/skill-catalog/install")} <= set(owner_only)


def test_skill_evals_routes_stay_owner_only():
    """SKC-2: the Skill Creator's evaluations run sub-agents on the owner's machine, write into his skill folders and
    serve the runs' files: the owner's alone (the router's require_owner), never a network user's."""
    reachable, owner_only = inventory()
    assert "routes.knowledge.skill_evals" not in reachable
    assert {("GET", "/api/skill-evals/overview"), ("PUT", "/api/skill-evals/case"),
            ("POST", "/api/skill-evals/case/remove"), ("POST", "/api/skill-evals/runs"),
            ("GET", "/api/skill-evals/job"), ("POST", "/api/skill-evals/job/cancel"),
            ("GET", "/api/skill-evals/iteration"), ("GET", "/api/skill-evals/file"),
            ("PUT", "/api/skill-evals/feedback"), ("POST", "/api/skill-evals/improve"),
            ("POST", "/api/skill-evals/improve/apply"), ("POST", "/api/skill-evals/compare"),
            ("POST", "/api/skill-evals/queries/generate"), ("PUT", "/api/skill-evals/queries"),
            ("POST", "/api/skill-evals/triggers/measure"), ("POST", "/api/skill-evals/triggers/optimize"),
            ("POST", "/api/skill-evals/triggers/apply"), ("GET", "/api/skill-evals/package")} <= set(owner_only)
