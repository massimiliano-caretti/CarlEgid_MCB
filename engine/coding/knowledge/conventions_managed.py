"""
Deterministic conventions of Java / Kotlin and C# projects: formatter and linter configuration (build-file plugins,
checkstyle / detekt / ktlint, .editorconfig dotnet keys, MSBuild properties), naming, idioms and the test layout,
counted on sample files. A line is stated only with a clear majority (MAJORITY) on enough names.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from engine.coding.knowledge.base import MAJORITY, _read, is_test_path
from engine.coding.knowledge.conventions_common import (MIN_NAMES, Language, brace_style, dominant_style, globbed,
                                                        indentation_line, ini_values, most_common_folder, read_texts,
                                                        strip_comments_and_strings)
from engine.coding.knowledge.detection import _percent, _share

JVM_SUFFIXES = frozenset({".java", ".kt"})
CS_SUFFIXES = frozenset({".cs"})
BUILD_FILES = ("build.gradle", "build.gradle.kts", "pom.xml", "settings.gradle.kts")
JVM_CONFIGS = BUILD_FILES + ("checkstyle.xml", "config/checkstyle/checkstyle.xml", "detekt.yml",
                             "config/detekt/detekt.yml", ".editorconfig", "lombok.config")
CS_CONFIGS = (".editorconfig", "Directory.Build.props", "stylecop.json", ".csharpierrc", ".csharpierrc.json",
              ".csharpierrc.yaml")
CS_PROJECT_GLOBS = ("*.csproj", "*/*.csproj", "src/*/*.csproj")
JVM_TOOLS = (("spotless", r"\bspotless\b"), ("google-java-format", r"google-java-format|googleJavaFormat"),
             ("palantir-java-format", r"palantir-java-format|palantirJavaFormat"), ("ktlint", r"\bktlint\b"),
             ("ktfmt", r"\bktfmt\b"), ("detekt", r"\bdetekt\b"), ("checkstyle", r"\bcheckstyle\b"), ("PMD", r"\bpmd\b"),
             ("SpotBugs", r"\bspotbugs\b"), ("Error Prone", r"errorprone|error_prone"))
MSBUILD_KEYS = ("Nullable", "TreatWarningsAsErrors", "EnforceCodeStyleInBuild", "AnalysisLevel", "LangVersion",
                "ImplicitUsings")
EDITORCONFIG_DOTNET = ("csharp_style_namespace_declarations", "csharp_new_line_before_open_brace",
                       "csharp_style_var_for_built_in_types", "dotnet_sort_system_directives_first")
CS_ANALYZERS = ("StyleCop.Analyzers", "Roslynator.Analyzers", "SonarAnalyzer.CSharp", "Meziantou.Analyzer")


def _named_test(relative: Path, suffixes: frozenset[str]) -> bool:
    return relative.suffix.lower() in suffixes and re.search(r"(?:Test|Tests|IT|Spec)\.\w+$", relative.name) is not None


def jvm_test_rule(relative: Path) -> bool:
    return is_test_path(relative) or _named_test(relative, JVM_SUFFIXES)


def cs_test_rule(relative: Path) -> bool:
    return (is_test_path(relative) or _named_test(relative, CS_SUFFIXES)
            or any(re.search(r"\.(?:Unit|Integration)?Tests?$", part) for part in relative.parts[:-1]))


def _frameworks(body: str, table: tuple[tuple[str, str], ...]) -> list[str]:
    return [name for name, pattern in table if re.search(pattern, body)]


# --------------------------------------------------------------------------- #
# Java / Kotlin
# --------------------------------------------------------------------------- #

JVM_TEST_TABLE = (("JUnit 5", r"org\.junit\.jupiter"), ("JUnit 4", r"import org\.junit\.Test\b"), ("TestNG", r"org\.testng"),
                  ("Kotest", r"io\.kotest"), ("Mockito", r"org\.mockito"), ("MockK", r"io\.mockk"),
                  ("AssertJ", r"org\.assertj"), ("Hamcrest", r"org\.hamcrest"), ("Testcontainers", r"testcontainers"))


def _jvm_tools(root: Path) -> list[str]:
    build = "\n".join(_read(root / name) for name in BUILD_FILES)
    tools = [name for name, pattern in JVM_TOOLS if re.search(pattern, build, re.IGNORECASE)]
    for name, paths in (("checkstyle", ("checkstyle.xml", "config/checkstyle/checkstyle.xml")),
                        ("detekt", ("detekt.yml", "config/detekt/detekt.yml"))):
        if name not in tools and any((root / path).is_file() for path in paths):
            tools.append(name)
    checkstyle = _read(root / "config/checkstyle/checkstyle.xml") + _read(root / "checkstyle.xml") + build
    style = next((label for label, mark in (("Google", "google_checks"), ("Sun", "sun_checks")) if mark in checkstyle), "")
    if style and "checkstyle" in tools:
        tools[tools.index("checkstyle")] = f"checkstyle ({style} checks)"
    code_style = ini_values(_read(root / ".editorconfig"), ("ktlint_code_style",)).get("ktlint_code_style")
    if code_style:
        tools.append(f"ktlint code style {code_style}")
    return ["Java/Kotlin tools: " + ", ".join(tools)] if tools else []


def jvm_conventions(root: Path, files: list[Path]) -> list[str]:
    code, tests = JVM.split(files)
    texts = read_texts(root, code, JVM_SUFFIXES)
    if not texts:
        return []
    stripped = [strip_comments_and_strings(text) for text in texts]
    body = "\n".join(stripped)
    result = _jvm_tools(root) + indentation_line("Java/Kotlin", texts)
    methods = re.findall(r"\bfun\s+(?:<[^>]+>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)\s*\(", body)
    methods += re.findall(r"^\s*(?:(?:public|protected|private|static|final|abstract|synchronized)\s+)+"
                          r"[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*\([^;]*?\)\s*(?:throws\s+[\w., ]+)?\{", body, re.MULTILINE)
    types = re.findall(r"\b(?:class|interface|enum|record|object)\s+([A-Za-z_]\w*)", body)
    constants = re.findall(r"\bstatic\s+final\s+[\w<>\[\]]+\s+([A-Za-z_]\w*)\s*=|\bconst\s+val\s+([A-Za-z_]\w*)", body)
    naming = [label for label, names, wanted in (("camelCase methods", methods, "camelCase"),
                                                 ("PascalCase types", types, "PascalCase")) if dominant_style(names) == wanted]
    names = [first or second for first, second in constants]
    if len(names) >= MIN_NAMES and _share(sum(1 for n in names if re.fullmatch(r"[A-Z][A-Z0-9_]*", n)), len(names)) >= MAJORITY:
        naming.append("UPPER_SNAKE constants")
    if naming:
        result.append("Java/Kotlin naming: " + ", ".join(naming))
    braces = brace_style(texts)
    if braces:
        result.append(f"Java/Kotlin braces: {braces}")
    idioms = _jvm_idioms(body)
    if idioms:
        result.append("Java/Kotlin idioms: " + ", ".join(idioms))
    result += _jvm_tests(root, tests)
    return result


def _jvm_idioms(body: str) -> list[str]:
    idioms = []
    vals, variables = len(re.findall(r"\bval\s", body)), len(re.findall(r"\bvar\s+\w+\s*[:=]", body))
    if vals + variables >= MIN_NAMES and _share(vals, vals + variables) >= MAJORITY:
        idioms.append(f"Kotlin val over var ({_percent(vals, vals + variables)})")
    if len(re.findall(r"\bdata\s+class\b", body)) >= 2:
        idioms.append("Kotlin data classes")
    if len(re.findall(r"@(?:Data|Value|Getter|Setter|Builder|RequiredArgsConstructor)\b", body)) >= 2:
        idioms.append("Lombok annotations")
    if len(re.findall(r"\brecord\s+[A-Z]\w*\s*\(", body)) >= 2:
        idioms.append("Java records")
    if len(re.findall(r"\bOptional<", body)) >= 3:
        idioms.append("Optional for absent values")
    return idioms


def _jvm_tests(root: Path, tests: list[Path]) -> list[str]:
    if not tests:
        return []
    body = "\n".join(read_texts(root, tests, JVM_SUFFIXES, 25))
    frameworks = _frameworks(body, JVM_TEST_TABLE)
    folders = Counter("/".join(t.parts[:3]) for t in tests if t.parts[:2] == ("src", "test") and len(t.parts) > 3)
    location = folders.most_common(1)[0][0] if folders else most_common_folder(tests)
    suffixes = Counter(match.group(1) for t in tests if (match := re.search(r"(Test|Tests|IT|Spec)\.\w+$", t.name)))
    names = f" (*{suffixes.most_common(1)[0][0]})" if suffixes else ""
    backticks = len(re.findall(r"fun\s+`[^`]+`\s*\(", body))
    return [f"Java/Kotlin tests: {', '.join(frameworks) or 'test classes'} in {location}/{names}"
            + ("; backticked Kotlin test names" if backticks >= 3 else "")]


# --------------------------------------------------------------------------- #
# C#
# --------------------------------------------------------------------------- #

CS_TEST_TABLE = (("xUnit", r"\[(?:Fact|Theory)\b"), ("NUnit", r"\[(?:Test|TestFixture|TestCase)\b"),
                 ("MSTest", r"\[(?:TestMethod|TestClass)\b"), ("FluentAssertions", r"FluentAssertions|\.Should\(\)"),
                 ("Moq", r"\bMoq\b|new Mock<"), ("NSubstitute", r"NSubstitute|Substitute\.For<"))


def _cs_tools(root: Path) -> list[str]:
    result = []
    editor = _read(root / ".editorconfig")
    values = ini_values(editor, EDITORCONFIG_DOTNET)
    rules = len(re.findall(r"^\s*dotnet_diagnostic\.\w+\.severity", editor, re.MULTILINE))
    naming_rules = len(re.findall(r"^\s*dotnet_naming_rule\.", editor, re.MULTILINE))
    if values or rules or naming_rules:
        parts = [f"{key}={value.split(':')[0].strip()}" for key, value in values.items()]
        parts += [f"{rules} analyzer severities"] * bool(rules) + [f"{naming_rules} naming-rule lines"] * bool(naming_rules)
        result.append(".editorconfig (.NET): " + ", ".join(parts))
    msbuild = "\n".join(_read(path, 60_000) for path in [root / "Directory.Build.props"] + globbed(root, CS_PROJECT_GLOBS))
    properties = {key: match.group(1) for key in MSBUILD_KEYS
                  if (match := re.search(rf"<{key}>\s*([^<\s]+)\s*</{key}>", msbuild))}
    if properties:
        result.append("MSBuild: " + ", ".join(f"{key}={value}" for key, value in properties.items()))
    tools = [name for name in CS_ANALYZERS if name in msbuild]
    tools += [name for name, files in (("StyleCop settings", ("stylecop.json",)),
                                       ("CSharpier", (".csharpierrc", ".csharpierrc.json", ".csharpierrc.yaml")))
              if any((root / f).is_file() for f in files)]
    if tools:
        result.append("C# tools: " + ", ".join(tools))
    return result


def cs_conventions(root: Path, files: list[Path]) -> list[str]:
    code, tests = CSHARP.split(files)
    texts = read_texts(root, code, CS_SUFFIXES)
    if not texts:
        return []
    body = "\n".join(strip_comments_and_strings(text) for text in texts)
    result = _cs_tools(root) + indentation_line("C#", texts)
    methods = re.findall(r"^\s*(?:(?:public|protected|private|internal|static|virtual|override|async|sealed|abstract)\s+)+"
                         r"[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*(?:<[^>]+>)?\s*\([^;]*?\)\s*(?:\{|=>|\n\s*\{)", body, re.MULTILINE)
    fields = re.findall(r"^\s*private\s+(?:readonly\s+|static\s+)*[\w<>\[\],.? ]+\s+([A-Za-z_]\w*)\s*[;=]", body, re.MULTILINE)
    interfaces = re.findall(r"\binterface\s+([A-Za-z_]\w*)", body)
    naming = ["PascalCase methods"] if dominant_style(methods) == "PascalCase" else []
    prefixes = Counter("_camelCase" if re.fullmatch(r"_[a-z]\w*", f) else "m_ prefix" if f.startswith("m_")
                       else "camelCase" if re.fullmatch(r"[a-z]\w*", f) else "other" for f in fields)
    if len(fields) >= MIN_NAMES:
        kind, count = prefixes.most_common(1)[0]
        if kind != "other" and _share(count, len(fields)) >= MAJORITY:
            naming.append(f"private fields {kind}")
    if len(interfaces) >= 2 and _share(sum(1 for n in interfaces if re.fullmatch(r"I[A-Z]\w*", n)), len(interfaces)) >= MAJORITY:
        naming.append("interfaces prefixed I")
    asynchronous = re.findall(r"\basync\s+(?:Task|ValueTask)(?:<[^>]+>)?\s+([A-Za-z_]\w*)\s*\(", body)
    if len(asynchronous) >= 3 and _share(sum(1 for n in asynchronous if n.endswith("Async")), len(asynchronous)) >= MAJORITY:
        naming.append("async methods end in Async")
    if naming:
        result.append("C# naming: " + ", ".join(naming))
    scoped = len(re.findall(r"^\s*namespace\s+[\w.]+\s*;", body, re.MULTILINE))
    blocks = len(re.findall(r"^\s*namespace\s+[\w.]+\s*\{?\s*$", body, re.MULTILINE))
    if scoped + blocks >= 2:
        if _share(scoped, scoped + blocks) >= MAJORITY:
            result.append("C# namespaces: file-scoped (namespace X;)")
        elif _share(blocks, scoped + blocks) >= MAJORITY:
            result.append("C# namespaces: block-scoped")
    braces = brace_style(texts)
    if braces:
        result.append(f"C# braces: {braces}")
    if tests:
        test_body = "\n".join(read_texts(root, tests, CS_SUFFIXES, 25))
        frameworks = _frameworks(test_body, CS_TEST_TABLE)
        projects = Counter(next((p for p in t.parts[:-1] if re.search(r"Tests?$", p)), "") for t in tests)
        project = projects.most_common(1)[0][0]
        result.append(f"C# tests: {', '.join(frameworks) or 'test classes'}"
                      + (f" in test projects like {project}/" if project else f" in {most_common_folder(tests)}/"))
    return result


JVM = Language("Java/Kotlin", JVM_SUFFIXES, jvm_test_rule, JVM_CONFIGS, jvm_conventions)
CSHARP = Language("C#", CS_SUFFIXES, cs_test_rule, CS_CONFIGS, cs_conventions, CS_PROJECT_GLOBS)
