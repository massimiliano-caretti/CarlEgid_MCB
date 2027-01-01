"""
Conventions beyond Python and JS/TS (engine/coding/knowledge/conventions_langs.py and its language modules): Go, Rust,
C/C++, Java/Kotlin and C# sample projects give their formatter / linter configuration, indentation, naming, idioms
and test layout; nothing is stated without a majority; the digest stamp covers their samples and configuration files.
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.knowledge import conventions_digest as cd
from engine.coding.knowledge.base import walk_sources
from engine.coding.knowledge.conventions_langs import other_conventions, other_sampled_files
from engine.coding.knowledge.detection import extract_conventions
from engine.coding.knowledge.conventions_managed import cs_test_rule, jvm_test_rule


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def lines(root: Path) -> str:
    return "\n".join(other_conventions(root, walk_sources(root)))


def test_go_project(tmp_path):
    write(tmp_path, "go.mod", "module example.com/demo\n\ngo 1.22\n")
    write(tmp_path, ".golangci.yml", "linters:\n  enable:\n    - errcheck\n    - govet\nformatters:\n  enable: [gofumpt]\n")
    body = "package store\n\nimport (\n\t\"errors\"\n\t\"fmt\"\n)\n\n"
    for i in range(6):
        body += (f"func Load{i}(name string) error {{\n\tif err := open{i}(name); err != nil {{\n"
                 f"\t\treturn fmt.Errorf(\"load {i}: %w\", err)\n\t}}\n\treturn nil\n}}\n\n"
                 f"func open{i}(name string) error {{\n\tif errors.Is(nil, nil) {{\n\t\treturn nil\n\t}}\n\treturn nil\n}}\n\n")
    write(tmp_path, "store/store.go", body)
    write(tmp_path, "store/store_test.go", "package store_test\n\nimport \"testing\"\n\nfunc TestLoad(t *testing.T) {\n"
          "\tt.Parallel()\n\tcases := []struct{ name string }{{\"a\"}}\n\tfor _, c := range cases {\n"
          "\t\tt.Run(c.name, func(t *testing.T) {})\n\t}\n}\n")
    text = lines(tmp_path)
    assert "Go lint: golangci-lint (linters errcheck, govet; formatters gofumpt)" in text
    assert "Go indentation: tabs" in text
    assert "Go naming: MixedCaps, no underscores (50% of functions exported)" in text
    assert "Go errors: wrapped with fmt.Errorf" in text and "errors.Is / errors.As" in text
    assert "Go tests: testing package, beside the code (_test.go); uses table-driven cases, t.Parallel(), " \
           "black-box package x_test" in text


def test_rust_project(tmp_path):
    write(tmp_path, "Cargo.toml", "[package]\nname = \"demo\"\n\n[dependencies]\nthiserror = \"1\"\n\n"
          "[dev-dependencies]\nrstest = \"0.18\"\n\n[lints.clippy]\npedantic = \"warn\"\n")
    write(tmp_path, "rustfmt.toml", "edition = \"2021\"\nimports_granularity = \"Crate\"\n")
    body = "#![forbid(unsafe_code)]\n\npub struct Config;\npub enum Mode { Fast }\npub trait Store {}\npub struct FileStore;\npub enum ReadError { Missing }\n\n"
    for i in range(6):
        body += f"pub fn read_{i}(path: &str) -> Result<String, Error> {{\n    let text = load(path)?;\n    Ok(text)\n}}\n\n"
    body += "#[cfg(test)]\nmod tests {\n    #[test]\n    fn reads() { super::read_0(\"a\").unwrap(); }\n}\n"
    write(tmp_path, "src/lib.rs", body)
    write(tmp_path, "tests/api.rs", "#[test]\nfn api() {}\n")
    text = lines(tmp_path)
    assert "rustfmt: edition=2021, imports_granularity=Crate" in text
    assert "Rust lints: unsafe_code=forbid, clippy::pedantic=warn" in text
    assert "Rust indentation: 4 spaces" in text
    assert "Rust naming: snake_case functions, PascalCase types" in text
    assert "Rust errors: thiserror; `?` propagation, unwrap/expect rare outside tests" in text
    assert "Rust tests: inline #[cfg(test)] modules in 1 sampled files; integration tests in tests/; uses rstest" in text


def test_cpp_project(tmp_path):
    write(tmp_path, ".clang-format", "BasedOnStyle: Google\nIndentWidth: 2\nColumnLimit: 100\n")
    write(tmp_path, ".clang-tidy", "Checks: '-*,modernize-*'\nWarningsAsErrors: '*'\n")
    write(tmp_path, "CMakeLists.txt", "enable_testing()\nfind_package(GTest)\ngtest_discover_tests(unit)\n")
    body = "#include \"engine.hpp\"\n\n"
    for i in range(6):
        body += f"int Engine::compute_{i}(int value) const {{\n  return value + m_offset{i};\n}}\n\n"
    write(tmp_path, "src/engine.cpp", body)
    for name in ("engine", "parser"):
        write(tmp_path, f"src/{name}.hpp", "#pragma once\n\nclass Engine {\n public:\n  int m_offset0;\n};\n")
    write(tmp_path, "tests/engine_test.cpp", "#include <gtest/gtest.h>\n\nTEST(Engine, Computes) {\n  EXPECT_EQ(1, 1);\n}\n")
    text = lines(tmp_path)
    assert "clang-format: IndentWidth=2, ColumnLimit=100" in text
    assert "clang-tidy: checks -*,modernize-*; warnings as errors" in text
    assert "C/C++ indentation: 2 spaces" in text
    assert "C/C++ naming: snake_case functions, members with m_ prefix" in text
    assert "C/C++ braces: same line" in text
    assert "C/C++ headers: #pragma once, .hpp headers" in text
    assert "C/C++ tests: GoogleTest, CTest in tests/" in text


def test_java_kotlin_project(tmp_path):
    write(tmp_path, "build.gradle.kts", "plugins {\n    id(\"com.diffplug.spotless\")\n    id(\"io.gitlab.arturbosch.detekt\")\n}\n"
          "spotless { kotlin { ktfmt() } }\n")
    body = "package demo\n\n"
    for i in range(6):
        body += f"data class Item{i}(val name: String)\n\nfun loadItem{i}(name: String): Item{i} {{\n    val text = name.trim()\n" \
                f"    return Item{i}(text)\n}}\n\n"
    body += "const val MAX_ITEMS = 10\nconst val MIN_ITEMS = 1\nconst val DEFAULT_NAME = 1\nconst val LIMIT_A = 1\nconst val LIMIT_B = 2\n"
    write(tmp_path, "src/main/kotlin/demo/Items.kt", body)
    write(tmp_path, "src/test/kotlin/demo/ItemsTest.kt", "import org.junit.jupiter.api.Test\nimport io.mockk.mockk\n\n"
          "class ItemsTest {\n    @Test fun `loads an item`() {}\n    @Test fun `trims names`() {}\n"
          "    @Test fun `keeps text`() {}\n}\n")
    text = lines(tmp_path)
    assert "Java/Kotlin tools: spotless, ktfmt, detekt" in text
    assert "Java/Kotlin indentation: 4 spaces" in text
    assert "camelCase methods" in text and "PascalCase types" in text and "UPPER_SNAKE constants" in text
    assert "Kotlin val over var" in text and "Kotlin data classes" in text
    assert "Java/Kotlin tests: JUnit 5, MockK in src/test/kotlin/ (*Test); backticked Kotlin test names" in text
    assert jvm_test_rule(Path("app/FooIT.java")) and not jvm_test_rule(Path("app/Foo.java"))


def test_csharp_project(tmp_path):
    write(tmp_path, ".editorconfig", "[*.cs]\ncsharp_style_namespace_declarations = file_scoped:warning\n"
          "dotnet_diagnostic.CA1000.severity = error\ndotnet_naming_rule.private_fields.style = underscore\n")
    write(tmp_path, "Directory.Build.props", "<Project><PropertyGroup><Nullable>enable</Nullable>"
          "<TreatWarningsAsErrors>true</TreatWarningsAsErrors></PropertyGroup></Project>")
    write(tmp_path, "src/Demo/Demo.csproj", "<Project><ItemGroup><PackageReference Include=\"StyleCop.Analyzers\" />"
          "</ItemGroup></Project>")
    body = "namespace Demo.Core;\n\npublic interface IStore\n{\n}\n\npublic interface IClock\n{\n}\n\npublic class Store\n{\n"
    for i in range(6):
        body += f"    private readonly int _count{i};\n"
    for i in range(6):
        body += f"    public async Task<int> LoadAsync{i}Async(string name)\n    {{\n        return _count{i};\n    }}\n\n"
    body += "}\n"
    write(tmp_path, "src/Demo/Store.cs", body)
    write(tmp_path, "src/Other/Clock.cs", "namespace Demo.Other;\n\npublic class Clock\n{\n}\n")
    write(tmp_path, "tests/Demo.Tests/StoreTests.cs", "using Xunit;\nusing Moq;\n\npublic class StoreTests\n{\n"
          "    [Fact]\n    public void Loads()\n    {\n    }\n}\n")
    text = lines(tmp_path)
    assert ".editorconfig (.NET): csharp_style_namespace_declarations=file_scoped, 1 analyzer severities, " \
           "1 naming-rule lines" in text
    assert "MSBuild: Nullable=enable, TreatWarningsAsErrors=true" in text and "C# tools: StyleCop.Analyzers" in text
    assert "C# naming: PascalCase methods, private fields _camelCase, interfaces prefixed I, async methods end in Async" in text
    assert "C# namespaces: file-scoped" in text and "C# braces: next line (Allman)" in text
    assert "C# tests: xUnit, Moq in test projects like Demo.Tests/" in text
    assert cs_test_rule(Path("tests/Demo.Tests/Helpers.cs"))
    sampled = {p.as_posix() for p in other_sampled_files(tmp_path, walk_sources(tmp_path))}
    assert {"src/Demo/Store.cs", "Directory.Build.props", ".editorconfig", "src/Demo/Demo.csproj"} <= sampled


def test_no_majority_no_line_and_python_only_unchanged(tmp_path):
    write(tmp_path, "src/mixed.go", "package mixed\n\nfunc a_b() {}\nfunc c_d() {}\nfunc eF() {}\nfunc gH() {}\nfunc iJ() {}\n")
    text = lines(tmp_path)
    assert "Go naming" not in text
    write(tmp_path / "py", "app.py", "def main():\n    return 1\n")
    assert other_conventions(tmp_path / "py", walk_sources(tmp_path / "py")) == []


def test_extract_conventions_and_digest_include_other_languages(tmp_path):
    write(tmp_path, "go.mod", "module demo\n")
    write(tmp_path, "main.go", "package main\n\n" + "".join(f"func Run{i}() {{\n\tprintln({i})\n}}\n\n" for i in range(6)))
    assert any(line.startswith("Go indentation: tabs") for line in extract_conventions(tmp_path))
    cd.clear_cache()
    first = cd.conventions_digest(tmp_path)
    assert "Go indentation: tabs" in first
    write(tmp_path, ".golangci.yml", "linters:\n  enable: [errcheck]\n")
    assert "golangci-lint (linters errcheck)" in cd.conventions_digest(tmp_path)    # a config change re-detects
    cd.clear_cache()
