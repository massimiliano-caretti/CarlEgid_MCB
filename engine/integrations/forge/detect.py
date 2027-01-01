"""
Which forge a repository lives on, and whether its CLI is available (detected, never installed).

Order: `git config carlegid.forge` of the repository (github | gitlab | none), then integrations.forge.provider
(auto | github | gitlab | none), then the host of the remote (github.com / *github* -> GitHub, *gitlab* -> GitLab,
integrations.forge.hosts maps self-hosted names). The CLI is looked up on PATH (integrations.forge.gh_path /
glab_path override it).
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

from engine.core.service_views import SettingsView
from engine.integrations.forge.base import ForgeClient, ForgeUnavailable, run_cli
from engine.integrations.forge.github import GitHubClient
from engine.integrations.forge.gitlab import GitLabClient

CLIENTS = {"github": GitHubClient, "gitlab": GitLabClient}
CLI_NAMES = {"github": "gh", "gitlab": "glab"}
INSTALL_HINTS = {"gh": "https://cli.github.com", "glab": "https://gitlab.com/gitlab-org/cli"}


@dataclass
class ForgeInfo:
    kind: str                   # github | gitlab | unknown | none
    host: str = ""
    remote: str = ""
    url: str = ""
    cli_name: str = ""
    cli_path: str = ""
    reason: str = ""            # why no client is available ("" = available)

    @property
    def available(self) -> bool:
        return bool(self.cli_path) and self.kind in CLIENTS

    def to_dict(self) -> dict:
        data = asdict(self)
        data["available"] = self.available
        data["url"] = strip_credentials(self.url)
        return data


def git_config(repo: Path, key: str) -> str:
    try:
        done = subprocess.run(["git", "-C", str(repo), "config", "--get", key], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def strip_credentials(url: str) -> str:
    """A remote URL without user:password (never shown or logged)."""
    if "://" in url and "@" in url.split("://", 1)[1].split("/", 1)[0]:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://{rest.split('@', 1)[1]}"
    return url


def host_of(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if "://" in url:
        return (urlparse(url).hostname or "").lower()
    if "@" in url and ":" in url:                       # scp-like: git@github.com:owner/repo.git
        return url.split("@", 1)[1].split(":", 1)[0].lower()
    return ""


def forge_settings(services: SettingsView) -> dict:
    settings = getattr(services, "settings", None)
    integrations = getattr(settings, "integrations", None) or {}
    value = integrations.get("forge") if isinstance(integrations, dict) else None
    return dict(value or {})


def kind_for_host(host: str, settings: dict) -> str:
    mapped = (settings.get("hosts") or {}).get(host)
    if mapped in CLIENTS:
        return mapped
    if "github" in host:
        return "github"
    if "gitlab" in host:
        return "gitlab"
    return "unknown"


def detect(repo: Path, settings: dict | None = None, remote: str = "origin") -> ForgeInfo:
    settings = settings or {}
    url = git_config(repo, f"remote.{remote}.url")
    host = host_of(url)
    forced = (git_config(repo, "carlegid.forge") or str(settings.get("provider") or "auto")).strip().lower()
    if forced == "none":
        return ForgeInfo("none", host, remote, url, reason="the forge integration is turned off for this repository")
    kind = forced if forced in CLIENTS else (kind_for_host(host, settings) if url else "unknown")
    if kind not in CLIENTS:
        reason = (f"no '{remote}' remote" if not url else
                  f"the remote host '{host}' is not a known GitHub/GitLab host (set integrations.forge.hosts or "
                  "`git config carlegid.forge github|gitlab`)")
        return ForgeInfo(kind, host, remote, url, reason=reason)
    cli_name = CLI_NAMES[kind]
    configured = str(settings.get(f"{cli_name}_path") or "").strip()
    cli_path = shutil.which(configured or cli_name) or ""
    reason = "" if cli_path else (f"the `{cli_name}` CLI is not installed: CarlEgid does not install it. Plain git (branch, "
                                  f"commit, push) still works; to use issues, PRs and CI install it ({INSTALL_HINTS[cli_name]}) "
                                  f"and run `{cli_name} auth login`.")
    return ForgeInfo(kind, host, remote, url, cli_name, cli_path, reason)


def client_for(repo: Path, settings: dict | None = None, remote: str = "origin") -> ForgeClient:
    info = detect(repo, settings, remote)
    if not info.available:
        raise ForgeUnavailable(info.reason or "no forge client available")
    return CLIENTS[info.kind](repo, info.cli_path, info.host)


async def auth_status(info: ForgeInfo, repo: Path) -> bool | None:
    """True / False when the CLI says whether it is signed in for the host; None when unknown (no CLI)."""
    if not info.available:
        return None
    args = ["auth", "status"] + (["--hostname", info.host] if info.host else [])
    code, _, _ = await run_cli([info.cli_path, *args], repo, 20)
    return code == 0
