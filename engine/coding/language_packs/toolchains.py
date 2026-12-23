"""
The toolchains of the language packs: for each language, the programs that lint, check the formatting, build /
type-check and audit a project, the best FREE one per operating system first, and how the user installs a missing one.

Everything here is data plus a resolver; nothing is ever installed (CarlEgid's rule: the user installs, after being
asked, and the install goes into TO_DO_INSTAL/TO_DO_INSTAL.md):

  DEPENDENCIES[language]   the programs / libraries of the language (engine/domains/framework/spec.Dependency: per-OS
                           install commands, licence, OS-specific entries) -> the "status" report and the missing
                           messages (engine/domains/framework/dependencies.py probes them, cached)
  CHECKS[language]         per action (lint | format_check | build | audit), the candidates in order of preference;
                           resolve(language, action, root) returns the first one that applies to the project and is
                           installed, or why none could run

A candidate's program is looked up as: "local:<name>" in the project's own tool folders (node_modules/.bin,
vendor/bin, bin/), "./<wrapper>" (mvnw, gradlew) at the project's root, else on the PATH and CarlEgid's extra program
folders (engine/core/program_paths.which). Arguments: "@files" becomes the project's files of the check's extensions
(bounded); "@dialect" the SQL dialect of the project. Checks that need the network (audit) are marked online: the tool
declares them and asks the user's OK first (engine/domains/framework/online.py).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.domains.framework.spec import LINUX, MACOS, PROGRAM, PYTHON, R_PACKAGE, WINDOWS, Dependency, OnlineService
from engine.core import foreign_dirs

MAX_FILES = 200
ACTIONS = ("lint", "format_check", "build", "audit")
ADVISORIES = OnlineService(
    "package_advisories", "Package vulnerability databases (npm, crates.io, Go, NuGet, Packagist advisories)",
    "check the project's dependencies for known vulnerabilities", consent=True,
    note="the dependency names and versions of the lockfile are sent to the package registry's advisory service")


def _dep(key: str, label: str, target: str, purpose: str, licence: str, install: dict[str, str], url: str = "",
         kind: str = PROGRAM, oses: tuple[str, ...] = ()) -> Dependency:
    return Dependency(key, label, kind, target, purpose, licence, install, url, True, oses)


def _same(command: str) -> dict[str, str]:
    return {"any": command}


# --------------------------------------------------------------------------- #
# Programs and libraries of each language (all free; none installed by CarlEgid)
# --------------------------------------------------------------------------- #

NODE = _dep("node", "Node.js LTS", "node", "runs JavaScript / TypeScript and the npm tools", "MIT",
            {LINUX: "sudo apt install nodejs npm", WINDOWS: "winget install OpenJS.NodeJS.LTS", MACOS: "brew install node"},
            "https://nodejs.org")
DEPENDENCIES: dict[str, tuple[Dependency, ...]] = {
    "javascript": (
        NODE,
        _dep("pnpm", "pnpm", "pnpm", "fast package manager for pnpm-lock.yaml projects", "MIT",
             {LINUX: "corepack enable pnpm", WINDOWS: "winget install pnpm.pnpm", MACOS: "brew install pnpm"},
             "https://pnpm.io"),
        _dep("typescript", "TypeScript (tsc)", "local:tsc|tsc", "type checks TypeScript (tsc --noEmit)", "Apache-2.0",
             _same("npm install --save-dev typescript"), "https://www.typescriptlang.org"),
        _dep("eslint", "ESLint", "local:eslint|eslint", "JavaScript / TypeScript linter", "MIT",
             _same("npm install --save-dev eslint"), "https://eslint.org"),
        _dep("biome", "Biome", "local:biome|biome", "fast linter + formatter (alternative to ESLint + Prettier)",
             "MIT / Apache-2.0", _same("npm install --save-dev --save-exact @biomejs/biome"), "https://biomejs.dev"),
        _dep("prettier", "Prettier", "local:prettier|prettier", "code formatter (JS / TS / CSS / HTML / JSON)", "MIT",
             _same("npm install --save-dev prettier"), "https://prettier.io"),
        _dep("vitest", "Vitest", "local:vitest", "unit tests (Vite projects)", "MIT", _same("npm install --save-dev vitest"),
             "https://vitest.dev"),
        _dep("playwright", "Playwright", "local:playwright", "end-to-end browser tests", "Apache-2.0",
             _same("npm install --save-dev @playwright/test && npx playwright install"), "https://playwright.dev"),
        _dep("axe", "axe-core CLI", "local:axe|axe", "accessibility checks (WCAG) of web pages", "MPL-2.0",
             _same("npm install --save-dev @axe-core/cli"), "https://github.com/dequelabs/axe-core-npm"),
        _dep("lighthouse", "Lighthouse", "local:lighthouse|lighthouse", "web performance / accessibility audits",
             "Apache-2.0", _same("npm install --save-dev lighthouse"), "https://github.com/GoogleChrome/lighthouse"),
    ),
    "jvm": (
        _dep("jdk", "JDK (Eclipse Temurin)", "javac", "compiles Java / Kotlin projects", "GPL-2.0 + Classpath Exception",
             {LINUX: "sudo apt install openjdk-21-jdk", WINDOWS: "winget install EclipseAdoptium.Temurin.21.JDK",
              MACOS: "brew install --cask temurin"}, "https://adoptium.net"),
        _dep("maven", "Apache Maven", "./mvnw|mvn", "builds pom.xml projects", "Apache-2.0",
             {LINUX: "sudo apt install maven", WINDOWS: "scoop install maven", MACOS: "brew install maven"},
             "https://maven.apache.org"),
        _dep("gradle", "Gradle", "./gradlew|gradle", "builds build.gradle(.kts) projects", "Apache-2.0",
             {LINUX: "sdk install gradle", WINDOWS: "scoop install gradle", MACOS: "brew install gradle"},
             "https://gradle.org"),
        _dep("google_java_format", "google-java-format", "google-java-format", "Java formatter", "Apache-2.0",
             {MACOS: "brew install google-java-format", LINUX: "download the all-deps jar from the GitHub releases",
              WINDOWS: "download the all-deps jar from the GitHub releases"},
             "https://github.com/google/google-java-format"),
        _dep("pmd", "PMD", "pmd", "static analysis of Java (bugs, dead code, complexity)", "BSD-style",
             {LINUX: "sdk install pmd", WINDOWS: "scoop install pmd", MACOS: "brew install pmd"}, "https://pmd.github.io"),
        _dep("ktlint", "ktlint", "ktlint", "Kotlin linter + formatter", "MIT",
             {LINUX: "sdk install ktlint", WINDOWS: "scoop install ktlint", MACOS: "brew install ktlint"},
             "https://pinterest.github.io/ktlint"),
    ),
    "go": (
        _dep("go", "Go", "go", "builds, tests and vets Go modules", "BSD-3-Clause",
             {LINUX: "sudo apt install golang-go", WINDOWS: "winget install GoLang.Go", MACOS: "brew install go"},
             "https://go.dev"),
        _dep("golangci_lint", "golangci-lint", "golangci-lint", "Go meta-linter", "GPL-3.0",
             {LINUX: "go install github.com/golangci/golangci-lint/v2/cmd/golangci-lint@latest",
              WINDOWS: "scoop install golangci-lint", MACOS: "brew install golangci-lint"}, "https://golangci-lint.run"),
        _dep("govulncheck", "govulncheck", "govulncheck", "known vulnerabilities in the Go dependencies", "BSD-3-Clause",
             _same("go install golang.org/x/vuln/cmd/govulncheck@latest"), "https://go.dev/security/vuln"),
        _dep("delve", "Delve", "dlv", "Go debugger", "MIT", _same("go install github.com/go-delve/delve/cmd/dlv@latest"),
             "https://github.com/go-delve/delve"),
    ),
    "rust": (
        _dep("cargo", "Rust (rustup: cargo, rustc)", "cargo", "builds and tests Rust crates", "MIT / Apache-2.0",
             {LINUX: "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh",
              MACOS: "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh",
              WINDOWS: "winget install Rustlang.Rustup"}, "https://rustup.rs"),
        _dep("clippy", "Clippy", "cargo-clippy", "Rust linter", "MIT / Apache-2.0", _same("rustup component add clippy")),
        _dep("rustfmt", "rustfmt", "rustfmt", "Rust formatter", "MIT / Apache-2.0", _same("rustup component add rustfmt")),
        _dep("cargo_audit", "cargo-audit", "cargo-audit", "known vulnerabilities in Cargo.lock", "MIT / Apache-2.0",
             _same("cargo install cargo-audit --locked"), "https://rustsec.org"),
    ),
    "cfamily": (
        _dep("cc_linux", "GCC / Clang", "gcc|clang|cc", "compiles C / C++", "GPL-3.0 / Apache-2.0",
             {LINUX: "sudo apt install build-essential"}, oses=(LINUX,)),
        _dep("cc_macos", "Clang (Xcode Command Line Tools)", "clang|cc", "compiles C / C++", "Apache-2.0",
             {MACOS: "xcode-select --install"}, oses=(MACOS,)),
        _dep("cc_windows", "Clang (LLVM) or MSVC Build Tools", "clang|clang-cl|cl", "compiles C / C++",
             "Apache-2.0 / free licence", {WINDOWS: "winget install LLVM.LLVM"}, "https://llvm.org", oses=(WINDOWS,)),
        _dep("cmake", "CMake", "cmake", "configures and builds CMake projects", "BSD-3-Clause",
             {LINUX: "sudo apt install cmake", WINDOWS: "winget install Kitware.CMake", MACOS: "brew install cmake"},
             "https://cmake.org"),
        _dep("clang_format", "clang-format", "clang-format", "C / C++ formatter", "Apache-2.0 with LLVM exception",
             {LINUX: "sudo apt install clang-format", WINDOWS: "winget install LLVM.LLVM", MACOS: "brew install clang-format"},
             "https://clang.llvm.org/docs/ClangFormat.html"),
        _dep("clang_tidy", "clang-tidy", "clang-tidy", "C / C++ linter (needs compile_commands.json)",
             "Apache-2.0 with LLVM exception",
             {LINUX: "sudo apt install clang-tidy", WINDOWS: "winget install LLVM.LLVM", MACOS: "brew install llvm"},
             "https://clang.llvm.org/extra/clang-tidy"),
        _dep("cppcheck", "Cppcheck", "cppcheck", "C / C++ static analysis without a build", "GPL-3.0",
             {LINUX: "sudo apt install cppcheck", WINDOWS: "winget install Cppcheck.Cppcheck", MACOS: "brew install cppcheck"},
             "https://cppcheck.sourceforge.io"),
        _dep("gdb", "GDB", "gdb", "debugger (Linux)", "GPL-3.0", {LINUX: "sudo apt install gdb"}, oses=(LINUX,)),
        _dep("lldb", "LLDB", "lldb", "debugger (macOS / Windows)", "Apache-2.0",
             {MACOS: "xcode-select --install", WINDOWS: "winget install LLVM.LLVM"}, oses=(MACOS, WINDOWS)),
    ),
    "dotnet": (
        _dep("dotnet", ".NET SDK", "dotnet", "builds, tests (xUnit / NUnit / MSTest) and formats .NET projects", "MIT",
             {LINUX: "sudo apt install dotnet-sdk-8.0", WINDOWS: "winget install Microsoft.DotNet.SDK.8",
              MACOS: "brew install --cask dotnet-sdk"}, "https://dotnet.microsoft.com"),
    ),
    "php": (
        _dep("php", "PHP CLI", "php", "runs PHP and its syntax check (php -l)", "PHP License 3.01",
             {LINUX: "sudo apt install php-cli", WINDOWS: "scoop install php", MACOS: "brew install php"},
             "https://www.php.net"),
        _dep("composer", "Composer", "composer", "PHP dependencies (composer.json)", "MIT",
             {LINUX: "sudo apt install composer", WINDOWS: "scoop install composer", MACOS: "brew install composer"},
             "https://getcomposer.org"),
        _dep("phpstan", "PHPStan", "local:phpstan|phpstan", "PHP static analysis", "MIT",
             _same("composer require --dev phpstan/phpstan"), "https://phpstan.org"),
        _dep("php_cs_fixer", "PHP CS Fixer", "local:php-cs-fixer|php-cs-fixer", "PHP formatter", "MIT",
             _same("composer require --dev friendsofphp/php-cs-fixer"), "https://cs.symfony.com"),
        _dep("phpunit", "PHPUnit", "local:phpunit", "PHP unit tests", "BSD-3-Clause",
             _same("composer require --dev phpunit/phpunit"), "https://phpunit.de"),
    ),
    "ruby": (
        _dep("ruby", "Ruby", "ruby", "runs Ruby and its syntax check (ruby -wc)", "Ruby / BSD-2-Clause",
             {LINUX: "sudo apt install ruby-full", WINDOWS: "scoop install ruby", MACOS: "brew install ruby"},
             "https://www.ruby-lang.org"),
        _dep("bundler", "Bundler", "bundle", "Ruby dependencies (Gemfile)", "MIT", _same("gem install bundler")),
        _dep("rubocop", "RuboCop", "local:rubocop|rubocop", "Ruby linter + formatter", "MIT",
             _same("bundle add rubocop --group development"), "https://rubocop.org"),
        _dep("bundler_audit", "bundler-audit", "bundle-audit|bundler-audit", "known vulnerabilities in Gemfile.lock",
             "GPL-3.0", _same("gem install bundler-audit"), "https://github.com/rubysec/bundler-audit"),
    ),
    "shell": (
        _dep("shellcheck", "ShellCheck", "shellcheck", "shell script linter", "GPL-3.0",
             {LINUX: "sudo apt install shellcheck", WINDOWS: "winget install koalaman.shellcheck",
              MACOS: "brew install shellcheck"}, "https://www.shellcheck.net"),
        _dep("shfmt", "shfmt", "shfmt", "shell formatter", "BSD-3-Clause",
             {LINUX: "sudo apt install shfmt", WINDOWS: "scoop install shfmt", MACOS: "brew install shfmt"},
             "https://github.com/mvdan/sh"),
        _dep("pwsh", "PowerShell 7 + PSScriptAnalyzer", "pwsh", "PowerShell scripts and their analyzer", "MIT",
             {LINUX: "sudo snap install powershell --classic", MACOS: "brew install --cask powershell",
              WINDOWS: "winget install Microsoft.PowerShell; then Install-Module PSScriptAnalyzer -Scope CurrentUser"},
             "https://github.com/PowerShell/PSScriptAnalyzer"),
    ),
    "dart": (
        _dep("dart", "Dart SDK (or Flutter)", "dart|flutter", "analyzes, formats and tests Dart / Flutter", "BSD-3-Clause",
             {LINUX: "sudo apt install dart", WINDOWS: "choco install dart-sdk",
              MACOS: "brew tap dart-lang/dart && brew install dart"}, "https://dart.dev/get-dart"),
    ),
    "r": (
        _dep("rscript", "R", "Rscript", "runs R code and its checks", "GPL-2.0 / GPL-3.0",
             {LINUX: "sudo apt install r-base", WINDOWS: "winget install RProject.R", MACOS: "brew install --cask r"},
             "https://www.r-project.org"),
        _dep("lintr", "lintr", "lintr", "R linter", "MIT", _same("Rscript -e \"install.packages('lintr')\""),
             kind=R_PACKAGE),
        _dep("styler", "styler", "styler", "R formatter", "MIT", _same("Rscript -e \"install.packages('styler')\""),
             kind=R_PACKAGE),
        _dep("testthat", "testthat", "testthat", "R unit tests", "MIT", _same("Rscript -e \"install.packages('testthat')\""),
             kind=R_PACKAGE),
    ),
    "sql": (
        _dep("sqlfluff", "SQLFluff", "sqlfluff", "SQL linter / formatter (many dialects)", "MIT",
             _same("pip install sqlfluff (in the agent's environment)"), "https://sqlfluff.com"),
        _dep("duckdb", "DuckDB (Python module)", "duckdb", "reads DuckDB databases and Parquet / CSV with SQL", "MIT",
             _same("pip install duckdb (in the agent's environment)"), "https://duckdb.org", kind=PYTHON),
        _dep("sqlite3", "SQLite command line", "sqlite3", "SQLite shell (CarlEgid reads .sqlite files itself)",
             "public domain", {LINUX: "sudo apt install sqlite3", WINDOWS: "winget install SQLite.SQLite",
                               MACOS: "brew install sqlite"}, "https://sqlite.org"),
        _dep("psql", "PostgreSQL client (psql)", "psql", "PostgreSQL client (EXPLAIN on a server the user runs)",
             "PostgreSQL License", {LINUX: "sudo apt install postgresql-client",
                                    WINDOWS: "winget install PostgreSQL.PostgreSQL", MACOS: "brew install libpq"},
             "https://www.postgresql.org"),
        _dep("mysql", "MariaDB / MySQL client", "mariadb|mysql", "MySQL / MariaDB client", "GPL-2.0",
             {LINUX: "sudo apt install mariadb-client", WINDOWS: "winget install MariaDB.Server",
              MACOS: "brew install mysql-client"}, "https://mariadb.org"),
    ),
}


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Check:
    label: str                                  # "ESLint"
    program: str                                # "local:eslint|eslint", "./mvnw|mvn" (first found)
    args: tuple[str, ...]                       # "@files" = the project's files of `extensions`; "@dialect"
    extensions: tuple[str, ...] = ()            # files of "@files"
    when: Callable[[Path], bool] | None = None  # the project uses this tool (its config exists...)
    dependency: str = ""                        # DEPENDENCIES key reported when the program is missing
    online: bool = False                        # needs the network (declared, the user's OK first)


@dataclass(frozen=True)
class Resolved:
    check: Check | None
    argv: list[str]
    reason: str = ""                            # why nothing runs ("" when check is set)
    skipped: str = ""                           # preferred tools of this project that are missing (check is a fallback)


def _has(*names: str) -> Callable[[Path], bool]:
    return lambda root: any((root / name).exists() for name in names)


def _package_json(root: Path) -> dict:
    import json
    try:
        data = json.loads((root / "package.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _uses_package(*names: str) -> Callable[[Path], bool]:
    def check(root: Path) -> bool:
        data = _package_json(root)
        deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
        return any(name in deps for name in names)
    return check


def _any(*conditions: Callable[[Path], bool]) -> Callable[[Path], bool]:
    return lambda root: any(condition(root) for condition in conditions)


def _eslint(root: Path) -> bool:
    from engine.coding.verification.static_checks import eslint_configured
    return eslint_configured(root)


JS_CODE = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte")
C_CODE = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx")

CHECKS: dict[str, dict[str, tuple[Check, ...]]] = {
    "javascript": {
        "lint": (Check("Biome", "local:biome|biome", ("lint", "."), when=_has("biome.json", "biome.jsonc"),
                       dependency="biome"),
                 Check("ESLint", "local:eslint", ("--format", "unix", "."), when=_eslint, dependency="eslint")),
        "format_check": (Check("Biome", "local:biome|biome", ("format", "."), when=_has("biome.json", "biome.jsonc"),
                               dependency="biome"),
                         Check("Prettier", "local:prettier", ("--check", "."),
                               when=_any(_uses_package("prettier"), _has(".prettierrc", ".prettierrc.json",
                                                                          "prettier.config.js", ".prettierrc.yaml")),
                               dependency="prettier")),
        "build": (Check("vue-tsc", "local:vue-tsc", ("--noEmit",), when=_uses_package("vue-tsc"), dependency="typescript"),
                  Check("svelte-check", "local:svelte-check", ("--output", "machine"), when=_uses_package("svelte-check"),
                        dependency="typescript"),
                  Check("TypeScript (tsc --noEmit)", "local:tsc|tsc", ("--noEmit", "--pretty", "false", "-p", "."),
                        when=_has("tsconfig.json"), dependency="typescript"),
                  Check("node --check", "node", ("--check", "@files"), extensions=(".js", ".mjs", ".cjs"),
                        dependency="node")),
        "audit": (Check("pnpm audit", "pnpm", ("audit",), when=_has("pnpm-lock.yaml"), dependency="pnpm", online=True),
                  Check("yarn npm audit", "yarn", ("npm", "audit"), when=_has("yarn.lock"), online=True),
                  Check("npm audit", "npm", ("audit", "--omit=dev"), when=_has("package-lock.json", "package.json"),
                        dependency="node", online=True)),
    },
    "jvm": {
        "lint": (Check("ktlint", "ktlint", ("@files",), extensions=(".kt", ".kts"), dependency="ktlint"),
                 Check("PMD", "pmd", ("check", "-d", ".", "-R", "rulesets/java/quickstart.xml", "-f", "text",
                                      "--no-progress"), extensions=(".java",), dependency="pmd")),
        "format_check": (Check("google-java-format", "google-java-format",
                               ("--dry-run", "--set-exit-if-changed", "@files"), extensions=(".java",),
                               dependency="google_java_format"),
                         Check("ktlint", "ktlint", ("@files",), extensions=(".kt", ".kts"), dependency="ktlint")),
        "build": (Check("Maven (offline compile)", "./mvnw|mvn", ("-q", "-o", "-B", "test-compile"), when=_has("pom.xml"),
                        dependency="maven"),
                  Check("Gradle (offline compile)", "./gradlew|gradle", ("--offline", "-q", "testClasses"),
                        when=_has("build.gradle", "build.gradle.kts"), dependency="gradle")),
        "audit": (),
    },
    "go": {
        "lint": (Check("golangci-lint", "golangci-lint", ("run", "./..."), dependency="golangci_lint"),
                 Check("go vet", "go", ("vet", "./..."), dependency="go")),
        "format_check": (Check("gofmt", "gofmt", ("-l", "."), dependency="go"),),
        "build": (Check("go build", "go", ("build", "./..."), dependency="go"),),
        "audit": (Check("govulncheck", "govulncheck", ("./...",), dependency="govulncheck", online=True),),
    },
    "rust": {
        "lint": (Check("Clippy", "cargo", ("clippy", "--offline", "--quiet", "--message-format=short"),
                       dependency="clippy"),),
        "format_check": (Check("rustfmt", "cargo", ("fmt", "--check"), dependency="rustfmt"),),
        "build": (Check("cargo check", "cargo", ("check", "--offline", "--message-format=short"), dependency="cargo"),),
        "audit": (Check("cargo-audit", "cargo-audit", ("audit",), when=_has("Cargo.lock"), dependency="cargo_audit",
                        online=True),),
    },
    "cfamily": {
        "lint": (Check("clang-tidy", "clang-tidy", ("-p", ".", "--quiet", "@files"), extensions=(".c", ".cc", ".cpp", ".cxx"),
                       when=_has("compile_commands.json"), dependency="clang_tidy"),
                 Check("clang-tidy", "clang-tidy", ("-p", "build", "--quiet", "@files"),
                       extensions=(".c", ".cc", ".cpp", ".cxx"), when=_has("build/compile_commands.json"),
                       dependency="clang_tidy"),
                 Check("Cppcheck", "cppcheck", ("--enable=warning,style,performance", "--quiet",
                                                "--template=gcc", "."), dependency="cppcheck")),
        "format_check": (Check("clang-format", "clang-format", ("--dry-run", "--Werror", "@files"), extensions=C_CODE,
                               dependency="clang_format"),),
        "build": (Check("compiler syntax check", "clang|gcc|cc", ("-fsyntax-only", "-Iinclude", "-Isrc", "@files"),
                        extensions=(".c",), dependency="cc_linux"),
                  Check("compiler syntax check", "clang++|g++|c++", ("-fsyntax-only", "-Iinclude", "-Isrc", "@files"),
                        extensions=(".cc", ".cpp", ".cxx"), dependency="cc_linux")),
        "audit": (),
    },
    "dotnet": {
        "lint": (Check("dotnet format analyzers", "dotnet", ("format", "analyzers", "--verify-no-changes", "--no-restore"),
                       dependency="dotnet"),),
        "format_check": (Check("dotnet format", "dotnet", ("format", "whitespace", "--verify-no-changes", "--no-restore"),
                               dependency="dotnet"),),
        "build": (Check("dotnet build", "dotnet", ("build", "--no-restore", "-nologo", "-clp:NoSummary"),
                        dependency="dotnet"),),
        "audit": (Check("dotnet list package --vulnerable", "dotnet", ("list", "package", "--vulnerable"),
                        dependency="dotnet", online=True),),
    },
    "php": {
        "lint": (Check("PHPStan", "local:phpstan|phpstan", ("analyse", "--no-progress", "--error-format=raw"),
                       dependency="phpstan"),),
        "format_check": (Check("PHP CS Fixer", "local:php-cs-fixer|php-cs-fixer", ("fix", "--dry-run", "--diff"),
                               dependency="php_cs_fixer"),),
        "build": (Check("php -l", "php", ("-l", "@files"), extensions=(".php",), dependency="php"),),
        "audit": (Check("composer audit", "composer", ("audit", "--no-interaction"), when=_has("composer.lock"),
                        dependency="composer", online=True),),
    },
    "ruby": {
        "lint": (Check("RuboCop", "local:rubocop|rubocop", ("--format", "simple"), dependency="rubocop"),),
        "format_check": (Check("RuboCop (layout)", "local:rubocop|rubocop", ("--format", "simple", "--only", "Layout"),
                               dependency="rubocop"),),
        "build": (Check("ruby -wc", "ruby", ("-wc", "@files"), extensions=(".rb",), dependency="ruby"),),
        "audit": (Check("bundler-audit", "bundle-audit|bundler-audit", ("check",), when=_has("Gemfile.lock"),
                        dependency="bundler_audit"),),
    },
    "shell": {
        "lint": (Check("ShellCheck", "shellcheck", ("--format=gcc", "@files"), extensions=(".sh", ".bash", ".ksh"),
                       dependency="shellcheck"),
                 Check("PSScriptAnalyzer", "pwsh", ("-NoProfile", "-Command", "Invoke-ScriptAnalyzer -Path . -Recurse"),
                       extensions=(".ps1", ".psm1"), dependency="pwsh")),
        "format_check": (Check("shfmt", "shfmt", ("-d", "@files"), extensions=(".sh", ".bash"), dependency="shfmt"),),
        "build": (Check("bash -n", "bash", ("-n", "@files"), extensions=(".sh", ".bash")),),
        "audit": (),
    },
    "dart": {
        "lint": (Check("flutter analyze", "flutter", ("analyze", "--no-pub"), when=lambda root: _flutter(root),
                       dependency="dart"),
                 Check("dart analyze", "dart", ("analyze",), dependency="dart")),
        "format_check": (Check("dart format", "dart", ("format", "--output=none", "--set-exit-if-changed", "."),
                               dependency="dart"),),
        "build": (Check("dart analyze (errors)", "dart", ("analyze", "--fatal-warnings"), dependency="dart"),),
        "audit": (),
    },
    "r": {
        "lint": (Check("lintr", "Rscript", ("-e", "lints <- lintr::lint_dir('.'); print(lints); "
                                                  "quit(status = length(lints) > 0)"), dependency="lintr"),),
        "format_check": (Check("styler (dry run)", "Rscript", ("-e", "styler::style_dir('.', dry = 'fail')"),
                               dependency="styler"),),
        "build": (Check("R parse", "Rscript", ("-e", "for (f in commandArgs(TRUE)) invisible(parse(f))", "--args",
                                               "@files"), extensions=(".r",), dependency="rscript"),),
        "audit": (),
    },
    "sql": {
        "lint": (Check("SQLFluff", "sqlfluff", ("lint", "--dialect", "@dialect", "--format", "github-annotation-native",
                                                "@files"), extensions=(".sql",), dependency="sqlfluff"),),
        "format_check": (Check("SQLFluff (layout)", "sqlfluff", ("lint", "--dialect", "@dialect", "--rules", "LT",
                                                                 "@files"), extensions=(".sql",), dependency="sqlfluff"),),
        "build": (Check("SQLFluff (parse)", "sqlfluff", ("parse", "--dialect", "@dialect", "--format", "none", "@files"),
                        extensions=(".sql",), dependency="sqlfluff"),),
        "audit": (),
    },
}


def _flutter(root: Path) -> bool:
    try:
        return "flutter:" in (root / "pubspec.yaml").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


SQL_DIALECTS = ("postgres", "mysql", "sqlite", "duckdb", "tsql", "bigquery", "snowflake", "oracle", "mariadb", "ansi")


def sql_dialect(root: Path) -> str:
    """The SQL dialect of the project (.sqlfluff, dbt profile, the database files present...; default ansi)."""
    for name in (".sqlfluff", "setup.cfg", "tox.ini", "pyproject.toml"):
        try:
            text = (root / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = re.search(r"^\s*dialect\s*=\s*\"?([a-z_]+)", text, re.MULTILINE)
        if match and match.group(1) in SQL_DIALECTS:
            return match.group(1)
    try:
        names = {entry.name.lower() for entry in os.scandir(root)}
    except OSError:
        names = set()
    if any(name.endswith((".duckdb", ".ddb")) for name in names):
        return "duckdb"
    if any(name.endswith((".sqlite", ".sqlite3", ".db")) for name in names):
        return "sqlite"
    return "ansi"


def project_files(root: Path, extensions: tuple[str, ...], limit: int = MAX_FILES) -> list[str]:
    """Relative paths of the project's files with these extensions (dependency / build folders skipped; bounded)."""
    from engine.coding.language_packs.census import GENERATED_SUFFIXES, SKIPPED_DIRS

    found: list[str] = []
    for folder, dirs, files in foreign_dirs.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and not d.startswith("."))
        for name in sorted(files):
            lower = name.lower()
            if lower.endswith(extensions) and not lower.endswith(GENERATED_SUFFIXES):
                found.append(os.path.relpath(os.path.join(folder, name), root))
                if len(found) >= limit:
                    return found
    return found


def find_program(spec: str, root: Path, local: bool = True) -> str:
    """
    The first program of "a|b|local:c|./wrapper" found for this project ("" = none).
    local=False: never a program inside the project (local: tools, wrappers at its root, a PATH entry pointing into
    it): the project looks cloned or downloaded and the user did not trust it (engine/coding/workspace/project_trust.py).
    """
    from engine.coding.workspace.project_trust import is_project_local
    from engine.core.platform.program_paths import which

    for name in (part.strip() for part in spec.split("|")):
        if not name:
            continue
        if not local and (name.startswith("local:") or name.startswith("./")):
            continue
        if name.startswith("local:"):
            tool = name[len("local:"):]
            for folder in ("node_modules/.bin", "vendor/bin", "bin"):
                for candidate in (root / folder / tool, root / folder / f"{tool}.cmd", root / folder / f"{tool}.bat"):
                    if candidate.is_file():
                        return str(candidate)
            continue
        if name.startswith("./"):
            for candidate in (root / name[2:], root / f"{name[2:]}.cmd", root / f"{name[2:]}.bat"):
                if candidate.is_file():
                    return str(candidate)
            continue
        found = which(name)
        if found and (local or not is_project_local(found, root)):
            return found
    return ""


def dependency(language: str, key: str) -> Dependency | None:
    return next((dep for dep in DEPENDENCIES.get(language, ()) if dep.key == key), None)


def resolve(language: str, action: str, root: Path, files: list[str] | None = None, local: bool = True) -> Resolved:
    """
    The command of an action for this project: the first applicable candidate whose program is installed.
    local=False: programs inside the project are skipped (find_program).
    """
    from engine.domains.framework.dependencies import applies, missing_message

    candidates = CHECKS.get(language, {}).get(action)
    if candidates is None:
        return Resolved(None, [], f"unknown action {action!r} for {language}")
    if not candidates:
        return Resolved(None, [], f"no {action} tool for this language in the pack")
    missing: list[str] = []
    applicable = False
    for check in candidates:
        if check.when is not None and not check.when(root):
            continue
        targets: list[str] = []
        if "@files" in check.args:
            targets = [f for f in (files if files is not None else project_files(root, check.extensions))
                       if f.lower().endswith(check.extensions)] if check.extensions else list(files or [])
            # only files of the project: a path given by the model never reaches a tool outside it (review 2026-10-29)
            inside = Path(root).resolve()
            targets = [f for f in targets if (inside / f).resolve().is_relative_to(inside)]
            if not targets:
                continue
            # a file named "-x" / "--config=..." (in the project or given by the model) is never read as an option
            targets = [f"./{target}" if target.startswith("-") else target for target in targets]
        applicable = True
        program = find_program(check.program, root) if local else find_program(check.program, root, local=False)
        if not program:
            dep = dependency(language, check.dependency) if check.dependency else None
            if dep is not None and not applies(dep):
                # an OS-specific tool: the one this OS uses for the same job (e.g. the C compiler)
                dep = next((other for other in DEPENDENCIES.get(language, ())
                            if other.purpose == dep.purpose and applies(other)), dep)
            missing.append(missing_message(dep) if dep is not None else f"{check.label} is not installed")
            continue
        dialect = sql_dialect(root) if "@dialect" in check.args else ""
        argv = [program]
        for arg in check.args:
            argv += targets if arg == "@files" else [dialect] if arg == "@dialect" else [arg]
        return Resolved(check, argv, skipped="\n".join(dict.fromkeys(missing)))
    if missing:
        return Resolved(None, [], "\n".join(dict.fromkeys(missing)))
    if not applicable:
        return Resolved(None, [], f"no {action} tool is configured for this project (or no files to check)")
    return Resolved(None, [], f"no {action} tool available")
