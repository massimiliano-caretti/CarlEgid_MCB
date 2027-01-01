---
name: lang-dotnet
description: C# / .NET projects (dotnet CLI, xUnit / NUnit, analyzers, ASP.NET Core, EF Core)
triggers: \bnuget\b|csproj|\bsln\b|xunit|nunit|mstest|asp\.net|blazor|razor|entity framework|\bef core\b|linq|async await|nullable|roslyn|analyzer|\bmaui\b|wpf|winforms
---
Procedure for C# / .NET work:
1. dotnet CLI: `dotnet restore` downloads (the user's OK first), then `dotnet build --no-restore`, `dotnet test
   --no-restore` (one test: `--filter FullyQualifiedName~Name`). Keep the TargetFramework of the project.
2. Verify with programs: lang_check action=build, action=lint (dotnet format analyzers), action=format_check (dotnet
   format whitespace); action=audit lists vulnerable packages (online, asks first).
3. Nullable reference types: no `!` to silence warnings; check arguments (ArgumentNullException.ThrowIfNull).
4. Async: async all the way (no .Result / .Wait()), CancellationToken passed through, ConfigureAwait(false) in
   libraries.
5. Tests: the project's framework (xUnit [Fact] / [Theory], NUnit [Test] / [TestCase], MSTest); Moq / NSubstitute only
   for collaborators; FluentAssertions when used.
6. ASP.NET Core: dependency injection lifetimes (singleton / scoped / transient) chosen on purpose, options pattern for
   configuration, model validation, no secrets in appsettings.json (user secrets / environment).
7. EF Core: migrations with `dotnet ef migrations add`, reviewed before `database update` (never on a real database
   without the user's OK); AsNoTracking for read-only queries; no N+1 (Include / projection).
8. Asked to search online: solution_search (learn.microsoft.com, Stack Overflow, GitHub, NuGet); verify with the tests, cite it.
