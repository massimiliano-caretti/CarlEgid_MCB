"""Ecosystems: Python, Node, the other runtimes, locked packages and the test runner of a project."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from engine.coding.workspace.environment.facts import (
    EnvironmentFacts, MAX_DEPENDENCIES, PY_MANIFESTS, parse_version, satisfies, _compare, _json, _read, _relative,
    _run, _toml, _version_text,
)


# --------------------------------------------------------------------------- #
# Ecosystems
# --------------------------------------------------------------------------- #

def _python(root: Path, default_python: str, facts: EnvironmentFacts) -> None:
    present = any((root / name).exists() for name in PY_MANIFESTS) or next(root.glob("*.py"), None) is not None
    if not present:
        return
    from engine.coding.strategies.test_runner import project_python
    interpreter = project_python(root, default_python)
    source = "project venv" if interpreter != default_python else "no project venv: the agent's interpreter"
    if interpreter == default_python and (root / "poetry.lock").is_file() and shutil.which("poetry"):
        poetry_env = _run(["poetry", "env", "info", "-p"], 15, cwd=root).splitlines()   # the project's env, not ours
        candidate = Path(poetry_env[-1].strip()) / "bin" / "python" if poetry_env else None
        if candidate and candidate.is_file():
            interpreter, source = str(candidate), "poetry venv"
    script = ("import json, platform, sys\nfrom importlib import metadata\nnames = json.loads(sys.argv[1])\nfound = {}\n"
              "for name in names:\n    try:\n        found[name] = metadata.version(name)\n    except Exception:\n        pass\n"
              "print(json.dumps({'version': platform.python_version(), 'packages': found}))")
    wanted = _python_direct_dependencies(root)
    output = _run([interpreter, "-c", script, json.dumps(wanted)], 20)
    data = {}
    for line in reversed(output.splitlines()):
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                pass
            break
    version = data.get("version") or ""
    if not version:
        facts.runtimes["Python"] = f"not runnable ({interpreter})"
        return
    shown = _relative(interpreter, root)
    facts.runtimes["Python"] = f"{version} ({shown}, {source})"
    facts.versions["python"] = parse_version(version) or ()
    installed = data.get("packages") or {}
    locked = _python_locked_versions(root)
    packages = []
    for name in wanted:
        if name in installed:
            packages.append(f"{name} {installed[name]}")
        elif name.lower() in locked:
            packages.append(f"{name} {locked[name.lower()]} (locked, not installed)")
        else:
            packages.append(f"{name} (not installed)")
    if packages:
        facts.dependencies["Python"] = packages[:MAX_DEPENDENCIES]
    pyproject = _toml(root / "pyproject.toml")
    requires = (pyproject.get("project") or {}).get("requires-python") or \
        ((((pyproject.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}).get("python"))
    pinned = _read(root / ".python-version", 200).strip().splitlines()
    if requires:
        facts.constraints["python"] = f"requires-python {requires}"
        if satisfies(facts.versions["python"], str(requires)) is False:
            facts.warnings.append(f"requires-python is {requires} but the project's Python is {version}")
    elif pinned:
        facts.constraints["python"] = f".python-version {pinned[0]}"
    if pinned and parse_version(pinned[0]) and facts.versions["python"][:2] != parse_version(pinned[0])[:2]:
        facts.warnings.append(f".python-version asks for {pinned[0]} but the project's Python is {version}")
    for lock, manager in (("uv.lock", "uv"), ("poetry.lock", "poetry"), ("Pipfile.lock", "pipenv"), ("pdm.lock", "pdm")):
        if (root / lock).is_file():
            facts.managers.append(f"{manager} ({lock})")
            break
    else:
        if any(root.glob("requirements*.txt")):
            facts.managers.append("pip (requirements.txt)")
    from engine.coding.verification.build_adapters import python_workspace_members
    members = python_workspace_members(root)
    if members:
        facts.managers.append(f"uv workspace ({len(members)} members: {', '.join(members[:4])})")


def _python_direct_dependencies(root: Path) -> list[str]:
    names: list[str] = []
    pyproject = _toml(root / "pyproject.toml")
    for entry in (pyproject.get("project") or {}).get("dependencies") or []:
        names.append(str(entry))
    poetry = ((pyproject.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
    names += [n for n in poetry if n.lower() != "python"]
    for requirements in sorted(root.glob("requirements*.txt"))[:3]:
        for line in _read(requirements).splitlines():
            line = line.split("#")[0].strip()
            if line and not line.startswith(("-", "git+", "http")):
                names.append(line)
    clean = []
    for entry in names:
        match = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)", entry)
        if match and match.group(1).lower() not in [c.lower() for c in clean]:
            clean.append(match.group(1))
    return clean[:40]


def _python_locked_versions(root: Path) -> dict[str, str]:
    result = {}
    for lock in ("uv.lock", "poetry.lock"):
        data = _toml(root / lock)
        for package in data.get("package") or []:
            if isinstance(package, dict) and package.get("name") and package.get("version"):
                result[str(package["name"]).lower()] = str(package["version"])
    return result


def _node(root: Path, facts: EnvironmentFacts) -> None:
    package = _json(root / "package.json")
    if not package and not (root / "deno.json").is_file():
        return
    if package:
        version = _run(["node", "--version"]).splitlines()[:1]
        if version and parse_version(version[0]):
            facts.runtimes["Node"] = version[0].strip()
            facts.versions["node"] = parse_version(version[0]) or ()
        else:
            facts.runtimes["Node"] = "not installed"
        engines = (package.get("engines") or {}).get("node")
        pinned = (_read(root / ".nvmrc", 200) or _read(root / ".node-version", 200)).strip().splitlines()
        volta = (package.get("volta") or {}).get("node")
        if engines:
            facts.constraints["node"] = f"engines.node {engines}"
            if facts.versions.get("node") and satisfies(facts.versions["node"], str(engines)) is False:
                facts.warnings.append(f"package.json engines.node is \"{engines}\" but Node {version[0].strip()} is "
                                      "installed: do not use newer Node APIs")
        for label, wanted in ((".nvmrc/.node-version", pinned[0] if pinned else ""), ("volta.node", volta or "")):
            wanted_version = parse_version(str(wanted).lstrip("v"))
            if wanted_version and facts.versions.get("node") and facts.versions["node"][0] != wanted_version[0]:
                facts.warnings.append(f"{label} asks for Node {wanted} but {version[0].strip()} is installed")
        from engine.coding.verification.build_adapters import js_package_manager, js_workspace_packages
        manager = js_package_manager(root)
        lock = next((name for name in ("pnpm-lock.yaml", "yarn.lock", "package-lock.json", "bun.lock", "bun.lockb")
                     if (root / name).is_file()), "no lockfile")
        manager_version = _run([manager, "--version"]).splitlines()[:1] if shutil.which(manager) else []
        facts.managers.append(f"{manager} {manager_version[0].strip() if manager_version else '(not installed)'} ({lock})")
        workspace = js_workspace_packages(root)
        if workspace:
            tools = [t for t in ("nx", "turbo", "lerna") if (root / f"{t}.json").is_file()]
            facts.managers.append(f"JS workspace ({len(workspace)} packages{', ' + '/'.join(tools) if tools else ''})")
        dependencies = {**(package.get("dependencies") or {}), **(package.get("devDependencies") or {})}
        lock_data = _json(root / "package-lock.json").get("packages") or {}
        shown = []
        for name, wanted in list(dependencies.items())[:60]:
            installed = _json(root / "node_modules" / name / "package.json").get("version")
            if not installed:
                installed = (lock_data.get(f"node_modules/{name}") or {}).get("version")
                installed = f"{installed} (locked, not installed)" if installed else f"(not installed, wants {wanted})"
            shown.append(f"{name} {installed}")
            if len(shown) >= MAX_DEPENDENCIES:
                break
        if shown:
            facts.dependencies["Node"] = shown
        frontend = {"react", "vue", "svelte", "@angular/core", "solid-js", "preact", "lit"}
        facts.node_runtime_code = not (frontend & set(dependencies)) or bool(
            {"express", "fastify", "koa", "@nestjs/core", "next", "nuxt", "hono"} & set(dependencies))
    for tool, label in (("deno", "Deno"), ("bun", "Bun")):
        markers = {"deno": ("deno.json", "deno.jsonc", "deno.lock"), "bun": ("bun.lock", "bun.lockb", "bunfig.toml")}[tool]
        if any((root / m).is_file() for m in markers):
            version = parse_version(_run([tool, "--version"]))
            facts.runtimes[label] = _version_text(version) if version else "not installed"


def _simple_runtimes(root: Path, facts: EnvironmentFacts) -> None:
    def present(*names: str) -> bool:
        return any((root / n).exists() for n in names) or any(next(root.glob(n), None) for n in names if "*" in n)

    if present("go.mod", "go.work"):
        version = parse_version(_run(["go", "env", "GOVERSION"]))
        facts.runtimes["Go"] = _version_text(version) if version else "not installed"
        if version:
            facts.versions["go"] = version
        directive = re.search(r"^go\s+(\d+\.\d+(?:\.\d+)?)", _read(root / "go.mod"), re.MULTILINE)
        if directive:
            facts.go_language = parse_version(directive.group(1))
            facts.constraints["go"] = f"go.mod go {directive.group(1)}"
            if version and _compare(version, facts.go_language) < 0:
                facts.warnings.append(f"go.mod says go {directive.group(1)} but Go {_version_text(version)} is installed")
        requires = re.findall(r"^\s*(?:require\s+)?([\w./-]+\.[\w./-]+)\s+(v[\w.+-]+)\s*$", _read(root / "go.mod"), re.MULTILINE)
        if requires:
            facts.dependencies["Go"] = [f"{n} {v}" for n, v in requires[:MAX_DEPENDENCIES]]
        facts.managers.append("go modules" + (" (go.sum)" if (root / "go.sum").is_file() else "")
                              + (" + go.work" if (root / "go.work").is_file() else ""))
    if present("Cargo.toml"):
        version = parse_version(_run(["rustc", "--version"]))
        facts.runtimes["Rust"] = _version_text(version) if version else "not installed"
        cargo = _toml(root / "Cargo.toml")
        minimum = (cargo.get("package") or {}).get("rust-version") or \
            (((cargo.get("workspace") or {}).get("package") or {}).get("rust-version"))
        if minimum:
            facts.constraints["rust"] = f"rust-version {minimum}"
            if version and satisfies(version, f">={minimum}") is False:
                facts.warnings.append(f"Cargo.toml rust-version is {minimum} but rustc {_version_text(version)} is installed")
        locked = {p.get("name"): p.get("version") for p in _toml(root / "Cargo.lock").get("package") or [] if isinstance(p, dict)}
        names = list((cargo.get("dependencies") or {}).keys()) + list(((cargo.get("workspace") or {}).get("dependencies") or {}).keys())
        if names:
            facts.dependencies["Rust"] = [f"{n} {locked.get(n, '(not locked)')}" for n in names[:MAX_DEPENDENCIES]]
        facts.managers.append("cargo" + (" (Cargo.lock)" if (root / "Cargo.lock").is_file() else ""))
    if present("pom.xml", "build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts"):
        version = parse_version(re.search(r'version "([^"]+)"', _run(["java", "-version"])).group(1)
                                if re.search(r'version "([^"]+)"', _run(["java", "-version"])) else "")
        facts.runtimes["Java"] = _version_text(version) if version else "not installed"
        text = _read(root / "pom.xml") + _read(root / "build.gradle") + _read(root / "build.gradle.kts")
        wanted = re.search(r"<(?:maven\.compiler\.(?:release|source)|java\.version|release)>\s*(\d+)", text) or \
            re.search(r"JavaLanguageVersion\.of\(\s*(\d+)\s*\)|sourceCompatibility\s*=\s*['\"]?(?:JavaVersion\.VERSION_)?(\d+)", text)
        if wanted:
            target = next(g for g in wanted.groups() if g)
            facts.constraints["java"] = f"Java {target}"
            if version and version[0] < int(target):
                facts.warnings.append(f"the build targets Java {target} but the installed JDK is {_version_text(version)}")
        tools = [t for t, marker in (("maven", "pom.xml"), ("gradle", "build.gradle")) if present(marker, marker + ".kts")]
        wrapper = re.search(r"gradle-([\d.]+)-", _read(root / "gradle" / "wrapper" / "gradle-wrapper.properties"))
        facts.managers.append(", ".join(tools) + (f" (wrapper gradle {wrapper.group(1)})" if wrapper else ""))
    if present("*.sln", "*.csproj", "*.fsproj", "global.json", "*/*.csproj"):
        version = parse_version(_run(["dotnet", "--version"]))
        facts.runtimes[".NET SDK"] = _version_text(version) if version else "not installed"
        if version:
            facts.versions["dotnet"] = version
        projects = list(root.glob("*.csproj")) + list(root.glob("*/*.csproj")) + list(root.glob("*.fsproj"))
        targets = sorted({t for p in projects[:20] for t in re.findall(r"<TargetFrameworks?>([^<]+)<", _read(p))})
        if targets:
            facts.constraints[".net sdk"] = "target " + ", ".join(targets)
            for target in targets:
                for single in target.split(";"):
                    wanted = parse_version(single.replace("net", "").replace("coreapp", ""))
                    if version and wanted and single.startswith("net") and wanted[0] >= 5 and version[0] < wanted[0]:
                        facts.warnings.append(f"a project targets {single} but the .NET SDK is {_version_text(version)}")
        sdk = (_json(root / "global.json").get("sdk") or {}).get("version")
        if sdk and version and parse_version(sdk) and parse_version(sdk)[0] != version[0]:
            facts.warnings.append(f"global.json pins SDK {sdk} but {_version_text(version)} is installed")
        references = []
        for project in projects[:20]:
            references += re.findall(r'<PackageReference\s+Include="([^"]+)"\s+Version="([^"]+)"', _read(project))
        if references:
            facts.dependencies[".NET SDK"] = [f"{n} {v}" for n, v in dict(references).items()][:MAX_DEPENDENCIES]
        facts.managers.append("nuget" + (" (packages.lock.json)" if any(root.rglob("packages.lock.json")) else ""))
    for markers, label, command, lock, manager in (
            (("Gemfile",), "Ruby", ["ruby", "--version"], "Gemfile.lock", "bundler"),
            (("composer.json",), "PHP", ["php", "--version"], "composer.lock", "composer"),
            (("mix.exs",), "Elixir", ["elixir", "--version"], "mix.lock", "mix"),
            (("Package.swift",), "Swift", ["swift", "--version"], "Package.resolved", "swiftpm"),
            (("pubspec.yaml",), "Dart", ["dart", "--version"], "pubspec.lock", "pub")):
        if not present(*markers):
            continue
        output = _run(command, 15)
        if label == "Elixir":
            match = re.search(r"Elixir (\d+\.\d+(?:\.\d+)?)", output)
            output = match.group(1) if match else ""
        version = parse_version(output)
        facts.runtimes[label] = _version_text(version) if version else "not installed"
        facts.managers.append(f"{manager}" + (f" ({lock})" if (root / lock).is_file() else " (no lockfile)"))
        packages = _locked_packages(root, label)
        if packages:
            facts.dependencies[label] = packages[:MAX_DEPENDENCIES]
    if present("CMakeLists.txt"):
        version = parse_version(_run(["cmake", "--version"]))
        compiler = _run(["cc", "--version"]).splitlines()[:1]
        facts.runtimes["C/C++"] = (f"cmake {_version_text(version)}" if version else "cmake not installed") + \
            (f", {compiler[0].strip()}" if compiler else "")


def _locked_packages(root: Path, label: str) -> list[str]:
    if label == "Ruby":
        gems = re.findall(r"^\s*gem\s+['\"]([\w-]+)['\"]", _read(root / "Gemfile"), re.MULTILINE)
        locked = dict(re.findall(r"^    ([\w-]+) \(([^)]+)\)$", _read(root / "Gemfile.lock"), re.MULTILINE))
        return [f"{g} {locked.get(g, '(not locked)')}" for g in gems]
    if label == "PHP":
        required = list((_json(root / "composer.json").get("require") or {}).keys())
        locked = {p.get("name"): p.get("version") for p in _json(root / "composer.lock").get("packages") or []}
        return [f"{n} {locked.get(n, '(not locked)')}" for n in required if n != "php" and not n.startswith("ext-")]
    if label == "Dart":
        text = _read(root / "pubspec.lock")
        return [f"{n} {v}" for n, v in re.findall(r"^  ([\w-]+):\n(?:    .*\n)*?    version: \"([^\"]+)\"", text, re.MULTILINE)
                if re.search(rf"^\s+{re.escape(n)}:", _read(root / "pubspec.yaml"), re.MULTILINE)]
    if label == "Elixir":
        return [f"{n} {v}" for n, v in re.findall(r"\{:(\w+),\s*\"([^\"]+)\"", _read(root / "mix.exs"))]
    return []


def _tests(root: Path, default_python: str, facts: EnvironmentFacts) -> None:
    try:
        from engine.coding.verification.frameworks import configured_command, detect
        detection = detect(root, default_python, configured_command(root))
    except Exception:
        return
    parts = []
    if detection.framework is not None:
        framework = detection.framework
        tool = f" via {_relative(framework.tool, root)}" if framework.tool and framework.name not in ("make",) else ""
        parts.append(f"{framework.name}{tool} (run them with run_tests)")
    extra = detection.explain()
    if extra:
        parts.append(extra)
    facts.tests = " ".join(parts)
