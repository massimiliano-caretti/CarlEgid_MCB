"""Review r4: defects found in engine/coding/assist (each test failed before its fix)."""

from __future__ import annotations

import json
from pathlib import Path

from engine.coding.assist.api.js_resolve import dts_entries, package_dir
from engine.coding.assist.api.names import js_names
from engine.coding.assist.probes import runner
from engine.coding.assist.signature_watch import (SignatureChange, call_fits, changed_signatures, scan_file,
                                                  signatures_of, split_top_level)


# --------------------------------------------------------------------------- #
# api/names.js_names: the loop variable shadowed the set of the monorepo's own packages
# --------------------------------------------------------------------------- #

def test_js_names_named_import_whose_alias_contains_the_package_name(tmp_path):
    text = 'import { render as reactRender } from "react";\nreactRender(x);\n'
    assert "react.render" in js_names(tmp_path, tmp_path / "a.js", text)


def test_js_names_skips_named_imports_of_a_monorepo_package(tmp_path):
    package = tmp_path / "packages" / "core"
    package.mkdir(parents=True)
    (package / "package.json").write_text(json.dumps({"name": "@acme/core"}), encoding="utf-8")
    text = 'import { helper } from "@acme/core";\nhelper(1);\n'
    assert js_names(tmp_path, tmp_path / "b.js", text) == {}


# --------------------------------------------------------------------------- #
# signature_watch: JS function expressions, comparisons in call arguments
# --------------------------------------------------------------------------- #

def test_js_function_expression_signature_is_extracted():
    signatures = signatures_of("lib.js", "const parse = function (a, b) {\n  return a;\n};\n")
    assert "parse" in signatures
    assert [p.name for p in signatures["parse"].params] == ["a", "b"]


def test_js_variable_assigned_a_parenthesised_value_is_still_not_a_function():
    assert signatures_of("lib.js", "const total = (a, b);\nconst functionMap = (a);\n") == {}


def test_split_top_level_comparison_is_not_a_generic():
    assert split_top_level("a < b, c") == ["a < b", "c"]
    assert split_top_level("x <= 1, y, z") == ["x <= 1", "y", "z"]
    assert split_top_level("m: Map<string, number>, b") == ["m: Map<string, number>", "b"]


def test_js_call_with_a_comparison_argument_is_not_a_certain_site(tmp_path):
    lib = tmp_path / "lib.js"
    before = "export function check(a, b) {\n  return a;\n}\n"
    after = "export function check(a, b, c) {\n  return a;\n}\n"
    change = changed_signatures(lib, before, after)[0]
    assert isinstance(change, SignatureChange)
    assert call_fits("x < 1, y, z", change.new) is True
    caller = 'import { check } from "./lib";\ncheck(x < 1, y, z);\ncheck(x, y);\n'
    sites = scan_file(tmp_path / "app.js", caller, change, "app.js", tmp_path)
    assert [site.line for site in sites] == [3]


# --------------------------------------------------------------------------- #
# api/js_resolve: a package name / subpath with ".." left node_modules
# --------------------------------------------------------------------------- #

def test_package_dir_never_leaves_node_modules(tmp_path):
    (tmp_path / "node_modules" / "lodash").mkdir(parents=True)
    assert package_dir(tmp_path, "lodash") == tmp_path / "node_modules" / "lodash"
    assert package_dir(tmp_path, "lodash/../../..") is None
    assert package_dir(tmp_path, "/etc") is None


def test_dts_entries_subpath_never_leaves_the_package(tmp_path):
    package = tmp_path / "node_modules" / "lodash"
    package.mkdir(parents=True)
    (package / "index.d.ts").write_text("export declare function debounce(f: any): any;\n", encoding="utf-8")
    (tmp_path / "secret.d.ts").write_text("export declare const token: string;\n", encoding="utf-8")
    assert dts_entries(tmp_path, "lodash", "lodash") == [package / "index.d.ts"]
    assert dts_entries(tmp_path, "lodash/../../secret", "lodash") == []


# --------------------------------------------------------------------------- #
# probes/runner: PYTHONPATH separator of the platform
# --------------------------------------------------------------------------- #

def test_probe_environment_uses_the_platform_path_separator(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    monkeypatch.setattr("os.pathsep", ";")
    assert runner._environment(Path(tmp_path))["PYTHONPATH"] == f"{tmp_path};{tmp_path / 'src'}"


def test_python_call_positional_only_name_passed_as_keyword_goes_to_kwargs():
    signature = signatures_of("lib.py", "def f(a, /, **options):\n    return a\n")["f"]
    assert call_fits("1, a=2", signature) is True             # a=2 lands in **options
    assert call_fits("a=2", signature) is False               # `a` itself is still missing
    strict = signatures_of("lib.py", "def g(a, /, b=1):\n    return a\n")["g"]
    assert call_fits("1, a=2", strict) is False               # no **kwargs: TypeError
    assert call_fits("1, b=2", strict) is True
