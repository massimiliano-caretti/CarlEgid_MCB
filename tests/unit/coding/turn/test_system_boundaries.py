"""TODO I220 P1 g: a broad plan grouped by system boundary, callers from the repository index (fake index)."""

from __future__ import annotations

from engine.coding.turn import system_boundaries as sb


class FakeIndex:
    def __init__(self, importers):
        self.importers = importers
        self.queries = 0

    def query(self, sql, params=()):
        self.queries += 1
        targets = set(params[:-1])
        return [(path,) for path, imported in self.importers if imported in targets]


def test_paths_are_classified_by_boundary():
    assert sb.boundary_of("engine/api/routes/export.py") == "api"
    assert sb.boundary_of("engine/storage/schema.py") == "persistence"
    assert sb.boundary_of("db/migrations/0004_add_column.py") == "migrations"
    assert sb.boundary_of("engine/integrations/slack/client.py") == "integrations"
    assert sb.boundary_of("tests/unit/test_export.py") == "tests"
    assert sb.boundary_of("engine/core/helpers.py") == "code"


def test_a_broad_plan_is_grouped_with_its_callers():
    plan = ("1. change engine/storage/schema.py (new column)\n2. add db/migrations/0004_add_column.py\n"
            "3. expose it in engine/api/routes/export.py\n4. tests/unit/test_export.py")
    paths = sb.paths_in(plan)
    index = FakeIndex([("engine/cli/main.py", "engine/api/routes/export.py"),
                       ("engine/storage/schema.py", "engine/storage/schema.py"),
                       ("engine/jobs/nightly.py", "engine/storage/schema.py")])
    groups = sb.group(paths, index)
    assert list(groups) == ["api", "persistence", "migrations", "callers (repository index)", "tests"]
    assert groups["callers (repository index)"] == ["engine/cli/main.py", "engine/jobs/nightly.py"]


def test_a_narrow_plan_is_not_grouped_and_reads_no_index():
    index = FakeIndex([])
    assert sb.group(["engine/core/helpers.py"], index) == {} and index.queries == 0
    assert sb.callers_of(None, ["a.py"]) == []


def test_relative_paths_under_the_project(tmp_path):
    inside = tmp_path / "pkg" / "a.py"
    assert sb.relative_paths([str(inside), "./b.py", "b.py"], tmp_path) == ["pkg/a.py", "b.py"]
