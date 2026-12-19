"""
FEAT-22 scripts/dev/vector_store_copy.py: the owner's commands on an index (an in-memory store in place of the
server): choose a collection's store, push it, pull it back (idempotent: the second run copies nothing), link and
unlink a namespace, and an ambiguous or unknown collection refused.
"""

from __future__ import annotations

import argparse
import asyncio
import json

import pytest

from tests.support.fake_vector_store import FakeVectorStore
from tests.support.script_folders import add_script_folders
from tests.unit.knowledge.test_vector_stores import corpus

add_script_folders("dev")
import vector_store_copy  # noqa: E402


def command(name: str, *values: str) -> argparse.Namespace:
    """The parsed arguments of one command (as main() parses them)."""
    fields = {"push": ("collection",), "pull": ("collection",), "unlink": ("collection",),
              "use": ("collection", "store"), "link": ("collection", "namespace")}.get(name, ())
    return argparse.Namespace(command=name, **dict(zip(fields, values)))


def test_the_owner_commands(tmp_path, monkeypatch, capsys):
    index, _, _, collection = corpus(tmp_path)
    fake = FakeVectorStore()
    index.vector_store = fake
    monkeypatch.setattr(vector_store_copy, "open_index", lambda: index)

    def run(*argv):
        assert asyncio.run(vector_store_copy.run(command(*argv))) == 0
        return capsys.readouterr().out

    run("use", "Home", "pgvector")
    assert index.collection_row(collection["id"])["vector_store"] == "pgvector"
    pushed = json.loads(run("push", "Home").strip().splitlines()[-1])
    assert pushed["copied"] == pushed["source"] > 0 and pushed["namespace"] == collection["id"]
    assert json.loads(run("push", collection["id"]).strip().splitlines()[-1])["copied"] == 0
    assert json.loads(run("pull", "Home").strip().splitlines()[-1])["copied"] == 0     # nothing missing locally
    listing = run("list")
    assert "Home" in listing and "effective=local" in listing                      # the switch is off here
    run("link", "Home", "their-namespace")
    assert index.collection_row(collection["id"])["store_namespace"] == "their-namespace"
    run("unlink", "Home")
    run("use", "Home", "default")
    row = index.collection_row(collection["id"])
    assert row["store_namespace"] is None and row["vector_store"] is None
    index.create_collection("Other", "u2")
    index.create_collection("Home", "u2")                                          # same name, another account
    with pytest.raises(SystemExit):
        run("push", "Home")
