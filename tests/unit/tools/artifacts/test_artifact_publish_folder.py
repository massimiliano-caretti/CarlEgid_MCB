"""artifact_publish puts an artifact in a folder (folder: the artifacts page filters by it); an update without one
keeps it."""

from __future__ import annotations

from tests.unit.tools.artifacts.test_artifact_publish_lenient import run, svc  # noqa: F401  (the fixture)


def test_the_model_sets_the_folder(svc):  # noqa: F811
    made = run(svc, {"title": "Quote", "kind": "document", "content": "# Quote\n", "folder": "Clienti"})
    assert made.ok, made.output
    record = svc.artifacts.list("u1")[0]
    assert record["folder"] == "Clienti"
    updated = run(svc, {"artifact_id": record["id"], "content": "# Quote v2\n"})
    assert updated.ok and svc.artifacts.get(record["id"])["folder"] == "Clienti"
    moved = run(svc, {"artifact_id": record["id"], "content": "# Quote v3\n", "folder": "Archivio"})
    assert moved.ok and svc.artifacts.get(record["id"])["folder"] == "Archivio"
