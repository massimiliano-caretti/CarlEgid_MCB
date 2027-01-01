"""
Forge integration: issues, pull / merge requests, CI and reviews on GitHub (`gh`) and GitLab (`glab`).

  base.py      shapes (Issue, PullRequest, Check, ReviewThread) and the CLI runner (no prompts, bodies via stdin)
  detect.py    which forge a repository uses and whether its CLI is installed (never installs anything)
  github.py    GitHub client over `gh`
  gitlab.py    GitLab client over `glab api`
  ci.py        CI log summaries, file / test mapping, bound of the fix rounds
  workflow.py  branch names, commit planning, secret checks, changelog, PR description (no forge needed)

The tools are engine/tools/git/git/ (local git) and engine/tools/git/forge.py (forge).
"""

from engine.integrations.forge.base import ForgeError, ForgeUnavailable
from engine.integrations.forge.detect import client_for, detect, forge_settings

__all__ = ["ForgeError", "ForgeUnavailable", "client_for", "detect", "forge_settings"]
