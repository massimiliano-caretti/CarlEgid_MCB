"""
The C# / .NET language pack: .sln / .csproj / .fsproj projects. The note says the solution and projects, the target
frameworks, ASP.NET, nullable reference types and the test frameworks (xUnit, NUnit, MSTest); the pack's tools build
(dotnet build --no-restore), run the analyzers and check the formatting (dotnet format) and list vulnerable packages
(online, with the user's OK).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_text

PACKAGES = (("xunit", "xUnit"), ("nunit", "NUnit"), ("MSTest", "MSTest"), ("Moq", "Moq"), ("NSubstitute", "NSubstitute"),
            ("FluentAssertions", "FluentAssertions"), ("Microsoft.EntityFrameworkCore", "Entity Framework Core"),
            ("Dapper", "Dapper"), ("Serilog", "Serilog"))


def facts(root: Path) -> list[str]:
    from engine.coding.language_packs.toolchains import project_files

    solutions = sorted(path.name for path in root.glob("*.sln"))
    projects = project_files(root, (".csproj", ".fsproj", ".vbproj"), 40)
    text = "".join(read_text(root / rel, 100_000) for rel in projects[:20])
    frameworks = sorted(set(re.findall(r"<TargetFrameworks?>([^<]+)</TargetFrameworks?>", text)))
    parts = []
    if solutions:
        parts.append(f"solution {joined(solutions, 3)}")
    parts.append(f"{len(projects)} projects" + (f" ({joined([Path(p).stem for p in projects], 6)})" if projects else ""))
    if frameworks:
        parts.append(f"target {joined(frameworks)}")
    if "Microsoft.NET.Sdk.Web" in text:
        parts.append("ASP.NET Core")
    if "<Nullable>enable</Nullable>" in text:
        parts.append("nullable reference types on")
    found = ["; ".join(parts) + "."]
    used = [label for key, label in PACKAGES if re.search(r'Include="' + re.escape(key) + r'[".]', text)]
    if used:
        found.append(f"packages: {joined(dict.fromkeys(used))}.")
    return found


RULES = (
    "Restore only with the user's OK (dotnet restore downloads); then build / test with --no-restore. Keep nullable "
    "warnings at zero in new code; tests with the project's framework (dotnet test --filter for one test).",
)

SEARCH = SearchSpec("c#", "c#", ("learn.microsoft.com",), "nuget")

PACK = make_pack("dotnet", "C# / .NET", facts, RULES, search=SEARCH)
