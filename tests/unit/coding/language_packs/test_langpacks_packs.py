"""
The main-language packs of the coding turns (engine/coding/language_packs: census, toolchains, pack_kit and the
JavaScript / SQL / JVM / C / C++ / .NET / Go / Rust / PHP / Ruby / shell / Dart / R packs), all without a model:

  - the project's main language decides the pack (manifests first, then the file counts); a Python or Julia project
    is never claimed; langpacks.enabled / langpacks.disabled turn the packs off;
  - the notes say what the project files say and what is installed here (missing tools with the command for this OS);
  - the toolchain resolver picks the first applicable installed program, or says what is missing;
  - the language guides join the turn only in the pack's projects and only on a matching request;
  - ChatRunner, multi-turn: a Python project's coding turn is byte-identical to a CarlEgid without these packs, and so
    is a JavaScript project's with langpacks.enabled off; a JavaScript project's turns carry lang_check in
    every request, the note once per chat, the guide on a matching request.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup, stable
from tests.unit.domains.framework.test_framework_on_demand import _requests, _turn

PACK_TOOLS = {"lang_check"}


@pytest.fixture(autouse=True)
def fresh_state():
    from engine.coding import language_packs
    from engine.coding.language_packs import census

    language_packs._chats.clear()
    census.clear_cache()
    yield
    language_packs._chats.clear()
    census.clear_cache()


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


PACKAGE_JSON = json.dumps({
    "name": "shop-web", "version": "1.2.0", "type": "module", "scripts": {"test": "vitest run", "build": "vite build",
                                                                         "lint": "eslint ."},
    "dependencies": {"react": "^18.3.1"}, "devDependencies": {"vite": "^5.4.0", "vitest": "^2.0.0",
                                                              "typescript": "^5.6.0", "eslint": "^9.0.0"}})


def js_project(root: Path) -> Path:
    return write(root, {"package.json": PACKAGE_JSON, "package-lock.json": "{}",
                        "tsconfig.json": '{\n  // comment\n  "compilerOptions": {"strict": true, "target": "ES2022",},\n}',
                        "eslint.config.js": "export default [];\n", "src/app.tsx": "export const x = 1;\n",
                        "src/util.ts": "export const add = (a: number, b: number) => a - b;\n",
                        "index.html": "<!doctype html><title>x</title>\n"})


PROJECTS = {
    "javascript": js_project,
    "sql": lambda root: write(root, {"dbt_project.yml": "name: 'shop'\n", "models/orders.sql": "select 1\n",
                                     "migrations/V1__init.sql": "create table a(id int primary key);\n"}),
    "jvm": lambda root: write(root, {"pom.xml": "<project><groupId>it.shop</groupId><artifactId>core</artifactId>"
                                                "<properties><maven.compiler.release>21</maven.compiler.release>"
                                                "</properties><dependency><artifactId>junit-jupiter</artifactId>"
                                                "</dependency><artifactId>spring-boot-starter</artifactId></project>",
                                     "src/main/java/it/shop/App.java": "class App {}\n"}),
    "cfamily": lambda root: write(root, {"CMakeLists.txt": "cmake_minimum_required(VERSION 3.20)\nproject(calc)\n"
                                                           "set(CMAKE_CXX_STANDARD 20)\nenable_testing()\n",
                                         "src/calc.cpp": "int add(int a, int b) { return a + b; }\n"}),
    "dotnet": lambda root: write(root, {"Shop.sln": "", "src/Shop/Shop.csproj":
                                        '<Project Sdk="Microsoft.NET.Sdk.Web"><PropertyGroup><TargetFramework>net8.0'
                                        '</TargetFramework><Nullable>enable</Nullable></PropertyGroup><ItemGroup>'
                                        '<PackageReference Include="xunit" Version="2.9.0" /></ItemGroup></Project>',
                                        "src/Shop/Program.cs": "class P {}\n"}),
    "go": lambda root: write(root, {"go.mod": "module example.com/shop\n\ngo 1.22\n\nrequire (\n"
                                              "\tgithub.com/stretchr/testify v1.9.0\n\tgolang.org/x/sys v0.1.0 // indirect\n)\n",
                                    "main.go": "package main\n", "main_test.go": "package main\n"}),
    "rust": lambda root: write(root, {"Cargo.toml": '[package]\nname = "calc"\nversion = "0.1.0"\nedition = "2021"\n'
                                                    '[dependencies]\nserde = "1"\n', "src/lib.rs": "pub fn f() {}\n"}),
    "php": lambda root: write(root, {"composer.json": json.dumps({"name": "acme/shop", "require": {
        "php": ">=8.2", "laravel/framework": "^11.0"}, "require-dev": {"phpunit/phpunit": "^11"}}),
        "src/A.php": "<?php\n"}),
    "ruby": lambda root: write(root, {"Gemfile": "source 'https://rubygems.org'\ngem 'rails'\ngem 'rspec-rails'\n"
                                                 "gem 'rspec'\n", "app/models/a.rb": "class A; end\n",
                                      "config/application.rb": "", ".ruby-version": "3.3.0\n"}),
    "shell": lambda root: write(root, {"deploy.sh": "#!/usr/bin/env bash\necho hi\n", "lib/util.sh": "#!/bin/sh\n",
                                       "setup.ps1": "Write-Host hi\n"}),
    "dart": lambda root: write(root, {"pubspec.yaml": "name: shop_app\nenvironment:\n  sdk: '>=3.3.0 <4.0.0'\n"
                                                      "dependencies:\n  flutter:\n    sdk: flutter\n",
                                      "lib/main.dart": "void main() {}\n"}),
    "r": lambda root: write(root, {"DESCRIPTION": "Package: tidycalc\nVersion: 0.2.0\n", "R/calc.R": "f <- 1\n",
                                   "tests/testthat/test-calc.R": "test_that('x', {})\n"}),
}


def _services(**langpacks):
    settings = SimpleNamespace(langpacks=SimpleNamespace(enabled=True, disabled=[], **langpacks),
                               julia=SimpleNamespace(pack=True), agent=SimpleNamespace(python_executable="python3"))
    return SimpleNamespace(settings=settings, tools=SimpleNamespace(get=lambda name: None))


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("language", sorted(PROJECTS))
def test_each_language_gets_its_pack(tmp_path, language):
    from engine.coding import language_packs

    root = PROJECTS[language](tmp_path / language)
    pack = language_packs.decide(root, _services().settings)
    assert pack is not None and pack.name == language
    assert "lang_check" in pack.tools and pack.search is not None
    assert [tools for _, tools in pack.keyword_tools] == [("solution_search",)]


def test_python_julia_and_mixed_projects(tmp_path):
    from engine.coding import language_packs
    from engine.coding.language_packs.census import primary_language

    settings = _services().settings
    python = write(tmp_path / "py", {"pyproject.toml": "[project]\nname='x'\n", "app.py": "", "b.py": "",
                                     "package.json": "{}", "static/app.js": "", "templates/a.html": ""})
    assert primary_language(python) == "python" and language_packs.decide(python, settings).name == "python"
    # a Django-style project without package.json: its HTML / JS never make it a web project
    django = write(tmp_path / "dj", {"requirements.txt": "django\n", "manage.py": "",
                                     **{f"static/{i}.js": "" for i in range(8)}})
    assert language_packs.decide(django, settings).name == "python"
    julia = write(tmp_path / "jl", {"Project.toml": 'name = "A"\nuuid = "3f1c2c0e-6b8a-4d6e-9a59-2d0b3c1e7a11"\n',
                                    "src/A.jl": "module A end\n"})
    pack = language_packs.decide(julia, settings)
    assert pack is None or pack.name in ("julia", "python")
    # a JS front end that is most of the code, next to a small Python helper: JavaScript
    mixed = js_project(tmp_path / "mixed")
    write(mixed, {"requirements.txt": "", "tools/gen.py": ""})
    assert language_packs.decide(mixed, settings).name == "javascript"
    # generated / dependency folders are not counted
    vendored = write(tmp_path / "vend", {"main.go": "", "go.mod": "module x\n",
                                         **{f"node_modules/p/{i}.js": "" for i in range(30)}})
    assert primary_language(vendored) == "go"
    static = write(tmp_path / "site", {"index.html": "", "style.css": "", "app.js": ""})
    assert language_packs.decide(static, settings).name == "javascript"
    assert language_packs.decide(tmp_path / "missing", settings) is None


def test_settings_turn_packs_off(tmp_path):
    from engine.coding import language_packs

    root = js_project(tmp_path / "web")
    assert language_packs.decide(root, _services(online_search="ask").settings).name == "javascript"
    off = _services().settings
    off.langpacks.enabled = False
    assert language_packs.decide(root, off) is None
    single = _services().settings
    single.langpacks.disabled = ["javascript"]
    assert language_packs.decide(root, single) is None
    sql = PROJECTS["sql"](tmp_path / "sql")
    assert language_packs.decide(sql, single).name == "sql"           # only that pack is off


def test_settings_defaults():
    from engine.core.settings import PROJECT_ROOT, LangpacksSettings, _build_settings, load_raw_config

    defaults = LangpacksSettings()
    assert defaults.enabled is True and defaults.disabled == [] and defaults.online_search == "ask"
    shipped = _build_settings(load_raw_config(PROJECT_ROOT / "config" / "settings.yaml")).langpacks
    assert shipped == defaults                                   # settings.yaml documents the same defaults


# --------------------------------------------------------------------------- #
# Notes
# --------------------------------------------------------------------------- #

def _no_programs(monkeypatch, installed=()):
    from engine.coding.language_packs import toolchains

    monkeypatch.setattr(toolchains, "find_program",
                        lambda spec, root: next((f"/usr/bin/{n}" for n in spec.split("|") if n in installed), ""))


def test_javascript_note(tmp_path, monkeypatch):
    from engine.coding.language_packs.javascript import PACK

    _no_programs(monkeypatch, installed=("node",))
    root = js_project(tmp_path / "web")
    text = PACK.note(root, _services().settings)
    assert text.startswith("## JavaScript / TypeScript project (language pack)")
    assert "package shop-web 1.2.0; package manager npm (package-lock.json); modules ESM." in text
    assert "TypeScript: strict mode, target ES2022." in text
    assert "frameworks: React; bundlers: Vite; tests: Vitest; quality: ESLint, TypeScript." in text
    assert "scripts (npm run <name>): test, build, lint." in text
    assert "Installed here" in text and "Node.js LTS" in text
    # missing tools the project uses (eslint configured, tsconfig) with the install command; pnpm is not listed
    assert "ESLint (`npm install --save-dev eslint`)" in text and "TypeScript (tsc)" in text and "pnpm" not in text
    assert "never installed by you" in text and "solution_search" in text
    assert len(text.splitlines()) <= 12


@pytest.mark.parametrize("language,expected", [
    ("sql", ["2 .sql scripts", "dialect ansi", "migrations in migrations", "1 Flyway versioned scripts",
             "dbt project shop", "READ-ONLY by default"]),
    ("jvm", ["Maven it.shop:core", "Java release 21", "Spring Boot", "JUnit 5"]),
    ("cfamily", ["CMake project calc (minimum 3.20)", "C++20", "no compile_commands.json", "tests: CTest"]),
    ("dotnet", ["solution Shop.sln", "1 projects (Shop)", "target net8.0", "ASP.NET Core", "nullable reference types",
                "packages: xUnit"]),
    ("go", ["module example.com/shop", "go 1.22", "1 test files", "direct requirements: github.com/stretchr/testify."]),
    ("rust", ["crate calc 0.1.0", "edition 2021", "no Cargo.lock", "dependencies: serde."]),
    ("php", ["package acme/shop", "php >=8.2", "uses: Laravel, PHPUnit."]),
    ("ruby", ["Ruby 3.3.0", "Rails application", "uses: Rails, RSpec."]),
    ("shell", ["2 shell scripts (bash 1, sh 1)", "1 PowerShell scripts"]),
    ("dart", ["package shop_app", "SDK >=3.3.0 <4.0.0", "Flutter app"]),
    ("r", ["R package tidycalc 0.2.0", "no renv", "testthat tests"]),
])
def test_language_notes(tmp_path, monkeypatch, language, expected):
    from engine.domains.framework import dependencies
    from engine.coding.language_packs import get

    _no_programs(monkeypatch)
    monkeypatch.setattr(dependencies, "check", lambda deps, settings=None, os_name=None:
                        [dependencies.Status(dep, False) for dep in deps])
    root = PROJECTS[language](tmp_path / language)
    text = get(language).note(root, _services().settings)
    for part in expected:
        assert part in text, (part, text)
    assert "Not installed:" in text and "only with the user's OK" in text      # the runtime is missing here
    assert len(text.splitlines()) <= 12


def test_sql_note_lists_database_files(tmp_path, monkeypatch):
    from engine.coding.language_packs.sql import PACK

    _no_programs(monkeypatch)
    root = PROJECTS["sql"](tmp_path / "sql")
    connection = sqlite3.connect(root / "shop.sqlite")
    connection.execute("create table t(id integer primary key)")
    connection.commit()
    connection.close()
    text = PACK.note(root, _services().settings)
    assert "database files: shop.sqlite (" in text and "dialect sqlite" in text
    assert {"sql_database", "query_sqlite", "edit_sqlite", "create_diagram"} <= set(PACK.tools)


# --------------------------------------------------------------------------- #
# Toolchains
# --------------------------------------------------------------------------- #

def test_resolve_picks_the_first_installed_applicable_tool(tmp_path, monkeypatch):
    from engine.coding.language_packs import toolchains

    root = js_project(tmp_path / "web")
    _no_programs(monkeypatch)
    missing = toolchains.resolve("javascript", "lint", root)
    assert missing.check is None and "ESLint is not installed" in missing.reason
    assert "npm install --save-dev eslint" in missing.reason
    _no_programs(monkeypatch, installed=("local:eslint",))
    lint = toolchains.resolve("javascript", "lint", root)
    assert lint.check.label == "ESLint" and lint.argv == ["/usr/bin/local:eslint", "--format", "unix", "."]
    _no_programs(monkeypatch, installed=("local:tsc",))
    build = toolchains.resolve("javascript", "build", root)
    assert build.check.label.startswith("TypeScript") and "--noEmit" in build.argv
    # no formatter configured: nothing to run (and nothing reported missing)
    assert "no format_check tool is configured" in toolchains.resolve("javascript", "format_check", root).reason
    audit = toolchains.resolve("javascript", "audit", PROJECTS["javascript"](tmp_path / "w2"))
    assert audit.check is None or audit.check.online


def test_resolve_expands_files_and_dialect(tmp_path, monkeypatch):
    from engine.coding.language_packs import toolchains

    root = PROJECTS["shell"](tmp_path / "sh")
    _no_programs(monkeypatch, installed=("shellcheck", "sqlfluff"))
    lint = toolchains.resolve("shell", "lint", root)
    assert lint.argv == ["/usr/bin/shellcheck", "--format=gcc", "deploy.sh", "lib/util.sh"]
    only = toolchains.resolve("shell", "lint", root, files=["deploy.sh"])
    assert only.argv[-1] == "deploy.sh" and len(only.argv) == 3
    outside = toolchains.resolve("shell", "lint", root, files=["../x.sh", "/etc/y.sh", "deploy.sh"])   # review 2026-10-29
    assert outside.argv[2:] == ["deploy.sh"]
    sql = PROJECTS["sql"](tmp_path / "sql")
    (sql / ".sqlfluff").write_text("[sqlfluff]\ndialect = postgres\n")
    resolved = toolchains.resolve("sql", "lint", sql)
    assert resolved.argv[:4] == ["/usr/bin/sqlfluff", "lint", "--dialect", "postgres"]
    assert "migrations/V1__init.sql" in resolved.argv
    assert toolchains.resolve("jvm", "audit", root).reason.startswith("no audit tool")


def test_project_wrappers_and_local_tools(tmp_path):
    from engine.coding.language_packs.toolchains import find_program

    root = PROJECTS["jvm"](tmp_path / "jvm")
    (root / "mvnw").write_text("#!/bin/sh\n")
    assert find_program("./mvnw|mvn", root) == str(root / "mvnw")
    web = js_project(tmp_path / "web")
    (web / "node_modules" / ".bin").mkdir(parents=True)
    (web / "node_modules" / ".bin" / "eslint").write_text("")
    assert find_program("local:eslint", web) == str(web / "node_modules" / ".bin" / "eslint")
    assert find_program("local:prettier", web) == ""


def test_every_check_names_a_declared_dependency():
    from engine.coding.language_packs.census import LANGUAGES
    from engine.coding.language_packs.toolchains import ACTIONS, CHECKS, DEPENDENCIES

    for language, actions in CHECKS.items():
        assert language in LANGUAGES and set(actions) == set(ACTIONS)
        keys = {dep.key for dep in DEPENDENCIES[language]}
        for checks in actions.values():
            for check in checks:
                assert not check.dependency or check.dependency in keys, (language, check.label)
        for dep in DEPENDENCIES[language]:
            assert dep.licence and dep.install and dep.purpose, dep.key


# --------------------------------------------------------------------------- #
# Guides
# --------------------------------------------------------------------------- #

def test_guides_only_for_the_pack_and_a_matching_request():
    from engine.agents.prompts.instruction_packs import MAX_PACK_CHARS
    from engine.coding.language_packs import get, guides, packs

    for pack in packs():
        if pack.name in ("julia", "python"):
            continue
        path = guides.GUIDES_DIR / f"{pack.name}.md"
        assert path.is_file(), pack.name
        assert len(path.read_text(encoding="utf-8")) < MAX_PACK_CHARS + 600
    javascript, sql = get("javascript"), get("sql")
    assert guides.guide_for(javascript, "the eslint check fails on src/app.tsx").name == "lang-javascript"
    assert guides.guide_for(javascript, "rename the variable foo to bar") is None
    assert guides.guide_for(None, "eslint") is None
    assert guides.guide_for(sql, "this query is slow, add an index").name == "lang-sql"
    base = [SimpleNamespace(name="code-review")]
    assert guides.with_guide(base, javascript, "nothing relevant") is base
    assert [p.name for p in guides.with_guide(base, javascript, "fix tsconfig")] == ["code-review", "lang-javascript"]


def test_guides_are_not_in_the_instruction_index():
    from engine.agents.prompts.instruction_packs import InstructionPackLibrary
    from engine.core.settings import PROJECT_ROOT

    library = InstructionPackLibrary(PROJECT_ROOT / "config" / "instruction_packs", Path("/nonexistent"))
    assert not any(pack.name.startswith("lang-") for pack in library.list())
    assert "lang-" not in library.index_text()


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _no_packs(patch):
    """A CarlEgid without the main-language packs (Julia and Python packs only)."""
    from engine.coding import language_packs

    original = language_packs.packs
    patch.setattr(language_packs, "packs", lambda: [p for p in original() if p.name in ("julia", "python")])
    language_packs._chats.clear()


def _compare(services, runner, fake, seen, monkeypatch, project, request, *, before=None):
    with_packs = new_chat(services, project)
    _turn(runner, fake, with_packs, request)
    packed = first_request(seen, 0 if before is None else before)
    start = len(seen)
    with monkeypatch.context() as patch:
        _no_packs(patch)
        without = new_chat(services, project)
        _turn(runner, fake, without, request)
    plain = first_request(seen, start)
    ids = (with_packs["id"], without["id"])
    return packed, plain, ids


def test_python_project_turn_byte_identical(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    packed, plain, ids = _compare(services, runner, fake, seen, monkeypatch, project,
                                  "Fix the bug in calc.py: average() crashes on an empty list")
    assert packed["schemas"] == plain["schemas"] and not PACK_TOOLS & set(packed["tools"])
    assert stable(json.dumps(packed["messages"], ensure_ascii=False), *ids) == \
        stable(json.dumps(plain["messages"], ensure_ascii=False), *ids)
    assert " project (language pack)" not in json.dumps(packed["messages"], ensure_ascii=False)


def test_packs_off_javascript_turn_byte_identical(services, tmp_path, monkeypatch):
    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.langpacks.enabled = False
    web = js_project(tmp_path / "web")
    packed, plain, ids = _compare(services, runner, fake, seen, monkeypatch, web,
                                  "The eslint check fails in src/util.ts: add() subtracts, fix it")
    assert packed["schemas"] == plain["schemas"] and not PACK_TOOLS & set(packed["tools"])
    assert stable(json.dumps(packed["messages"], ensure_ascii=False), *ids) == \
        stable(json.dumps(plain["messages"], ensure_ascii=False), *ids)


def test_javascript_project_turns_get_tools_note_and_guide(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_workflow_examples import call

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    web = js_project(tmp_path / "web")
    chat = new_chat(services, web)
    _turn(runner, fake, chat, "The eslint check fails in src/util.ts: add() subtracts, fix it",
          scripts=[call("read_file", path="src/util.ts"), {"message": {"content": "Fixed."}, "done": True}])
    first_turn = _requests(seen, 0)
    assert len(first_turn) >= 2 and all(PACK_TOOLS <= set(r["tools"]) for r in first_turn)
    assert len({r["schemas"] for r in first_turn}) == 1                        # fixed for the whole turn
    whole = json.dumps(first_turn[0]["messages"], ensure_ascii=False)
    assert "## JavaScript / TypeScript project (language pack)" in whole and "package shop-web 1.2.0" in whole
    assert "## JavaScript / TypeScript project" not in first_turn[0]["messages"][0]["content"]   # not the stable prompt
    assert "Specialised instructions for this job: lang-javascript" in whole       # eslint -> the guide
    start = len(seen)
    _turn(runner, fake, chat, "Now rename add to sum everywhere")
    second = first_request(seen, start)
    assert second["tools"] == first_turn[0]["tools"]                              # sticky tool list
    text = json.dumps(second["messages"], ensure_ascii=False)
    assert "## JavaScript / TypeScript project (language pack)" not in text        # the note once per chat
    assert "lang-javascript" not in text.split("Now rename add to sum")[-1]        # no keyword: no guide
