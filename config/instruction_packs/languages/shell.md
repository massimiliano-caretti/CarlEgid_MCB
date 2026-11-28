---
name: lang-shell
description: Bash / sh / zsh and PowerShell scripts (ShellCheck, shfmt, PSScriptAnalyzer, safe scripting)
triggers: shellcheck|shfmt|\bbats\b|powershell|\bpwsh\b|\.ps1|psscriptanalyzer|pester|cron|\bsed\b|\bawk\b|\bgrep\b|\bfind\b|xargs|pipefail|quoting|quote|variabil|variable
---
Procedure for shell scripts:
1. Bash header: `#!/usr/bin/env bash` and `set -euo pipefail`; POSIX sh when the script must run everywhere (no
   arrays, no [[ ]]).
2. Quote every expansion ("$var", "$@"); arrays for lists of arguments; `$(...)` not backticks; never parse ls (use
   globs or find -print0 | xargs -0).
3. Destructive commands (rm, mv over existing files, truncation by redirection) only on paths the script created or
   the user named; guard empty variables (`${dir:?}`); a dry-run option for scripts that delete or move.
4. Verify with programs: lang_check action=lint (ShellCheck; PSScriptAnalyzer for PowerShell), action=format_check
   (shfmt -d), action=build (bash -n); tests with Bats / Pester when the project has them.
5. PowerShell: approved verbs (Get-, Set-, New-...), [CmdletBinding(SupportsShouldProcess)] with -WhatIf for
   changes, $ErrorActionPreference = 'Stop', no aliases in scripts.
6. Portability: GNU vs BSD tools differ (sed -i, date, readlink): say which one the script targets or write portable
   code; Windows: PowerShell scripts, not bash.
7. Asked to search online: solution_search (shellcheck.net wiki, the Bash manual, Stack Overflow, PowerShell docs); verify by running
   the script on test data, never on the user's files first.
