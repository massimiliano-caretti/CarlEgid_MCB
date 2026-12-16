"""
The project map's scan (engine/tools/artifacts/project_imports.py, project_scan.py, kind_steps.py): imports read with
code (Python with ast, JavaScript / TypeScript with patterns), resolved to the project's files or named as packages;
the walk skips dependencies, virtual environments and secret-looking files; the caps; the entry points; who may read
which folder (the file tools' rules); and artifact_publish making a project map from 'folder: <path>'.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.security.permissions.path_rules import PathRule
from engine.tools.artifacts import kind_steps, project_scan
from engine.tools.artifacts.project_imports import Resolver, about, is_script, js_imports, python_imports
from tests.unit.tools.artifacts.test_artifact_publish_lenient import run, svc  # noqa: F401  (the fixture)


def _write(root: Path, files: dict[str, str]) -> Path:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def _paths(data: dict) -> list[str]:
    return [item["p"] for item in data["files"]]


def _imports(data: dict, path: str) -> list[str]:
    files = data["files"]
    item = next(item for item in files if item["p"] == path)
    return [files[index]["p"] for index in item["i"]]


def test_python_imports_are_read_with_ast_and_line_by_line_when_broken():
    text = "import os, json as j\nfrom . import util\nfrom ..core.db import Store, open\nfrom x import *\n"
    assert python_imports(text) == [("os", 0, []), ("json", 0, []), ("", 1, ["util"]),
                                    ("core.db", 2, ["Store", "open"]), ("x", 0, ["*"])]
    broken = "import os\nfrom .helpers import (a,\ndef oops(:\n"
    assert ("os", 0, []) in python_imports(broken) and ("helpers", 1, ["a"]) in python_imports(broken)


def test_js_imports_every_form_and_no_comment():
    text = """// import x from "commented"
/* import y from "also" */
import React, { useState } from "react";
import {
  a,
  b,
} from './parts/a.js';
import "./styles.css";
export { c } from "../c";
const lazy = import("./lazy");
const fs = require('node:fs');
"""
    assert js_imports(text) == ["react", "./parts/a.js", "../c", "./styles.css", "./lazy", "node:fs"]


def test_python_resolution_layouts_relative_and_packages():
    resolver = Resolver(["src/shop/__init__.py", "src/shop/cart.py", "src/shop/db/__init__.py", "src/shop/db/orm.py",
                         "scripts/run.py", "tools/helper.py"])
    assert resolver.python("scripts/run.py", "shop.cart", 0, []) == (["src/shop/cart.py"], [])
    assert resolver.python("scripts/run.py", "shop.db", 0, ["orm"]) == (["src/shop/db/orm.py"], [])
    assert resolver.python("scripts/run.py", "shop.db", 0, ["connect"]) == (["src/shop/db/__init__.py"], [])
    assert resolver.python("src/shop/db/orm.py", "", 2, ["cart"]) == (["src/shop/cart.py"], [])
    assert resolver.python("src/shop/cart.py", "db.orm", 1, ["Model"]) == (["src/shop/db/orm.py"], [])
    assert resolver.python("scripts/run.py", "tools.helper", 0, []) == (["tools/helper.py"], [])
    assert resolver.python("scripts/run.py", "numpy.linalg", 0, ["norm"]) == ([], ["numpy"])


def test_js_resolution_extensions_index_aliases_and_packages():
    resolver = Resolver(["src/main.ts", "src/util/index.ts", "src/api.ts", "src/view.tsx", "lib/old.js"])
    assert resolver.js("src/main.ts", "./util") == ("src/util/index.ts", None)
    assert resolver.js("src/main.ts", "./api.js") == ("src/api.ts", None)          # TS written with .js
    assert resolver.js("src/main.ts", "@/view") == ("src/view.tsx", None)
    assert resolver.js("src/main.ts", "../lib/old") == ("lib/old.js", None)
    assert resolver.js("src/main.ts", "@scope/pkg/deep") == (None, "@scope/pkg")
    assert resolver.js("src/main.ts", "lodash/merge") == (None, "lodash")
    assert resolver.js("src/main.ts", "./missing.css") == (None, None)
    assert resolver.js("src/main.ts", "https://cdn.example/x.js") == (None, None)


def test_scripts_and_descriptions():
    assert is_script("pkg/__main__.py", "") and is_script("run.py", "if __name__ == '__main__':\n    main()\n")
    assert not is_script("lib.py", "x = '__main__'")
    assert about('"""Reads the sensors.\n\nMore."""\n', "python") == "Reads the sensors."
    assert about("/**\n * The dashboard. It draws.\n * @module x\n */\nimport a from 'b';", "js") == "The dashboard."
    assert about("// Small helper\n// for dates\nexport const x = 1;", "js") == "Small helper for dates"
    assert about("x = 1\n", "python") == ""


def test_the_scan_skips_what_is_not_the_project(tmp_path):
    root = _write(tmp_path / "app", {
        "app/__init__.py": "", "app/main.py": "from app import store\nimport requests\nimport os\n",
        "app/store.py": "import sqlite3\n", "node_modules/left/index.js": "x", ".git/hooks/x.py": "",
        "myenv/pyvenv.cfg": "home = /usr", "myenv/lib/site.py": "import os", "build/out.js": "",
        "web/app.js": "import { x } from './util.js';\nimport d3 from 'd3';\n", "web/util.js": "export const x = 1;",
        "secrets/token_store.py": "", "README.md": "# not code",
    })
    data = project_scan.scan(root, project_scan.allowed_by(root, SimpleNamespace(services=None)))
    assert _paths(data) == ["app/__init__.py", "app/main.py", "app/store.py", "web/app.js", "web/util.js"]
    assert _imports(data, "app/main.py") == ["app/store.py"] and _imports(data, "web/app.js") == ["web/util.js"]
    main = data["files"][1]
    assert main["x"] == ["requests"] and main["d"] == ["os"] and main["n"] == 3 and main["s"] > 0
    assert data["files"][3]["x"] == ["d3"]
    assert data["left"] == {"rules": 1, "venv": 1}                  # the token file, the virtual environment
    assert data["name"] == "app" and data["scanned"].endswith("Z")


def test_caps_big_files_exclusions_and_entry_points(tmp_path, monkeypatch):
    root = _write(tmp_path / "proj", {
        "pyproject.toml": '[project.scripts]\ntool = "cli.run:main"\n', "cli/__init__.py": "", "cli/run.py": "",
        "pkg/__main__.py": "", "server.py": "if __name__ == \"__main__\":\n    pass\n", "big.py": "import os\n" * 50,
        "front/package.json": '{"main": "src/start.js", "bin": {"x": "cli/x.js"}}', "front/src/start.js": "",
        "front/cli/x.js": "", "index.html": '<script src="front/src/start.js"></script>', "tests/test_a.py": "",
        "deep/a/b/c/d.py": "",
    })
    monkeypatch.setattr(project_scan, "MAX_READ_BYTES", 100)
    data = project_scan.scan(root, lambda path: True, ("tests",))
    entries = sorted(item["p"] for item in data["files"] if item["e"])
    assert entries == ["cli/run.py", "front/cli/x.js", "front/src/start.js", "pkg/__main__.py", "server.py"]
    assert data["left"] == {"big": 1, "excluded": 1}
    big = next(item for item in data["files"] if item["p"] == "big.py")
    assert big["s"] == 500 and big["n"] == 0                           # shown, its imports not read
    monkeypatch.setattr(project_scan, "MAX_FILES", 3)
    capped = project_scan.scan(root, lambda path: True)
    assert len(capped["files"]) == 3 and capped["left"]["cap"] == 6 and "deep/a/b/c/d.py" not in _paths(capped)


def test_a_file_carries_its_first_lines_with_secrets_masked_and_within_a_budget(tmp_path, monkeypatch):
    key, token = "AKIA" + "Q7XK3M9PLR2TZB4W", "ghp_" + "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5"   # made up, built here
    long_line = "# " + "word " * 60 + key
    root = _write(tmp_path / "app", {
        "app/cloud.py": f'"""Talks to the cloud."""\nimport os\nAWS_ID = "{key}"\nTOKEN = "{token}"\n{long_line}\n'
                        + "x = 1\n" * 40,
        "app/empty.py": "", "web/a.js": "export const a = 1;\n",
    })
    data = project_scan.scan(root, lambda path: True)
    cloud = next(item for item in data["files"] if item["p"] == "app/cloud.py")
    head = cloud["h"].split("\n")
    assert head[:2] == ['"""Talks to the cloud."""', "import os"] and len(head) == project_scan.PREVIEW_LINES
    assert key not in cloud["h"] and token[4:12] not in cloud["h"] and cloud["h"].count("[REDACTED secret]") == 2
    assert all(len(line) <= project_scan.PREVIEW_LINE_CHARS for line in head)       # a secret past the cut: masked first
    assert "h" not in next(item for item in data["files"] if item["p"] == "app/empty.py")
    assert next(item for item in data["files"] if item["p"] == "web/a.js")["h"] == "export const a = 1;"
    assert project_scan.preview("x = 1\x00\x01", "bin.py") == "" and project_scan.preview("KEY = 'v'", ".env.py") == ""
    monkeypatch.setattr(project_scan, "PREVIEW_BUDGET", 10)                     # the map's page stays light
    capped = project_scan.scan(root, lambda path: True)
    assert sum(1 for item in capped["files"] if item.get("h")) == 1


def test_the_folder_is_shown_without_the_account(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    root = _write(tmp_path / "code" / "x", {"a.py": ""})
    assert project_scan.scan(root, lambda path: True)["root"] == "~/code/x"


class _Rules:
    def __init__(self, rules):
        self.rules = rules

    def rules_for(self, context):
        if self.rules is None:
            raise RuntimeError("store down")
        return self.rules


def _context(rules=(), **extra):
    values = {"restricted": False, "computer_access": True, "remote": None, "project_root": None,
              "services": SimpleNamespace(path_rules=_Rules(list(rules) if rules is not None else None))}
    values.update(extra)
    return SimpleNamespace(**values)


def test_who_may_read_which_folder(tmp_path):
    root = _write(tmp_path / "proj", {"a.py": "", "private/b.py": ""})
    assert project_scan.refusal(root, _context()) == ""
    assert "computer access" in project_scan.refusal(root, _context(restricted=True))
    assert "computer access" in project_scan.refusal(root, _context(computer_access=False))
    assert "remote" in project_scan.refusal(root, _context(remote=object()))
    assert "not a folder" in project_scan.refusal(root / "a.py", _context())
    hidden = _write(tmp_path / ".config" / "tool", {"x.py": ""})
    assert "hidden or secret" in project_scan.refusal(hidden, _context())
    for action in ("deny", "ask"):
        rule = PathRule(id="r", action=action, path=str(root), scope="file_read")
        assert action in project_scan.refusal(root, _context([rule]))
    assert "could not be read" in project_scan.refusal(root, _context(None))
    inside = PathRule(id="r", action="deny", path=str(root / "private"), scope="all")
    data = project_scan.scan(root, project_scan.allowed_by(root, _context([inside])))
    assert _paths(data) == ["a.py"] and data["left"] == {"rules": 1}


def test_the_publish_step_reads_the_folder_or_refuses(tmp_path):
    root = _write(tmp_path / "proj", {"a.py": "import b\n", "b.py": ""})
    files = [{"path": "projectmap.md", "content": f"# Proj\nfolder: {root}\n"}]
    made, note = asyncio.run(kind_steps.prepared("projectmap", files, _context()))
    data = json.loads(next(item["content"] for item in made if item["path"] == "projectmap.json"))
    assert _imports(data, "a.py") == ["b.py"] and "2 files, 1 imports" in note
    with pytest.raises(kind_steps.Refused, match="folder"):
        asyncio.run(kind_steps.prepared("projectmap", [{"path": "projectmap.md", "content": "# P\n"}], _context()))
    with pytest.raises(kind_steps.Refused, match="computer access"):
        asyncio.run(kind_steps.prepared("projectmap", files, _context(restricted=True)))
    empty = _write(tmp_path / "docs", {"readme.md": "# x"})
    with pytest.raises(kind_steps.Refused, match="no Python"):
        asyncio.run(kind_steps.prepared("projectmap", [{"path": "projectmap.md", "content": f"folder: {empty}"}],
                                        _context()))
    assert asyncio.run(kind_steps.prepared("document", files, _context())) == (files, "")


def test_artifact_publish_makes_the_map_from_the_folder(svc, tmp_path):  # noqa: F811
    root = _write(tmp_path / "proj", {"app.py": "from lib import tool\n", "lib/__init__.py": "",
                                      "lib/tool.py": "import json\n"})
    made = run(svc, {"title": "Proj", "kind": "projectmap", "content": f"# Proj\nfolder: {root}\n"})
    assert made.ok, made.output
    assert "3 files, 1 imports" in made.output
    record = svc.artifacts.list("u1")[0]
    assert record["kind"] == "projectmap"
    refused = run(svc, {"title": "Nope", "kind": "projectmap", "content": "# Nope\nfolder: /does/not/exist\n"})
    assert not refused.ok and "not a folder" in refused.output and "Nothing was published" in refused.output
