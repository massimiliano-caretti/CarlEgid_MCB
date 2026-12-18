"""Safety and tool policies."""

from __future__ import annotations

from dataclasses import dataclass, field




# Folders of regenerated caches the deletion snapshot never copies (names match a folder anywhere in the tree,
# entries with a "/" match that relative path from any folder): they are rebuilt by the tools that made them
DEFAULT_DELETION_SNAPSHOT_SKIP = [
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis", ".tox", ".nox",
    "node_modules", ".venv", "venv", ".gradle", ".parcel-cache", ".turbo", ".next/cache", ".nuxt", ".dart_tool",
    "target/debug", "target/release", ".eggs", "htmlcov", ".coverage-data",
]


@dataclass
class SafetySettings:
    """
    Deletion guard (engine/security/guards/user_files.py, deletion_net.py, engine/storage/trash.py): CarlEgid never deletes,
    empties or removes a user file or folder without the user's explicit confirmation. No preset, toolbox, custom
    agent, recipe or automation can turn it off: only the owner, by editing this file (logged at start-up).
    """
    deletion_guard: bool = True              # static rules: every delete of a user file asks the explicit confirmation
    # Dynamic safety net: before a command / script runs with write access to the user's folders a hardlink snapshot
    # of them is taken in data/deletion_snapshots/; what disappears without approval is put back afterwards
    deletion_snapshot: bool = True
    deletion_snapshot_max_files: int = 100_000   # more entries than this: the command asks before running unprotected
    deletion_snapshot_max_bytes: int = 256 * 1024 * 1024   # copy budget when hardlinks are impossible (other disk)
    deletion_snapshot_max_seconds: float = 20    # a snapshot taking longer is abandoned (the command asks first)
    deletion_snapshot_skip: list[str] = field(default_factory=lambda: list(DEFAULT_DELETION_SNAPSHOT_SKIP))
    # build/ and dist/ are skipped only when the project's git ignores them (generated output of its tooling)
    deletion_snapshot_skip_ignored_build: bool = True
    trash_days: int = 30                     # approved deletes stay recoverable in data/trash/ this many days
    # A single FILE of the open project that git tracks, with no uncommitted changes and held by the turn's git
    # snapshot, is deleted or moved without the dialog: git gives it back and the undo card lists it
    # (engine/security/guards/reversible_deletes.py). Untracked or modified files, folders, files outside the project
    # and turns without a snapshot still ask. Off = every delete of a project file asks, as before
    reversible_project_deletes: bool = True
    # The credentials of data/secrets sealed at rest (AES-256-GCM, the key outside data/: engine/core/platform/
    # secret_seal.py); off = written in clear as before (owner 2026-11-28: a switch, off by default)
    seal_secrets: bool = False
    # SR26-22 / SR26-37 (engine/maintenance/security_status.py): the sandbox's effective self-test and the audit
    # chain's checkpoint outside data/, once at start in the background, then daily; off = only on the owner's click
    # in Settings > Security
    security_self_checks: bool = True
    # A forked chat gets its own copies of the attachments it carries over (engine/storage/fork_files.py), so deleting
    # the source chat never breaks the fork; off = the fork points at the source chat's files as before
    fork_copies_attachments: bool = True
    # Programs whose input files can carry code (GMAT scripts, slicer profiles; the host-run ASTAP and RIFE), on a
    # computer where no sandbox can isolate them (engine/security/guards/embedded_code.py): every run asks first. Files that
    # do carry code (GMAT Python / MATLAB calls, slicer post_process scripts) are refused there whatever this says
    unsandboxed_programs_ask: bool = True
    # The headless browser (web page captures, app checks) turns Chrome's own sandbox off (--no-sandbox) ONLY inside
    # bubblewrap (Linux); elsewhere Chrome keeps its own sandbox. false = Chrome's own sandbox everywhere
    headless_browser_bwrap: bool = True


@dataclass
class AuthSettings:
    """
    Accounts' sign-in (the `auth:` section; engine/security/auth/). The password policy itself has no switch
    (password_policy.py: checked only when a password is set).
    """
    # SR26-03: new passwords and the re-hash after a successful sign-in use OWASP's scrypt (N=2^17, r=8, p=1, 128 MiB
    # per derivation, format scrypt2$...). Off in this release so that the previous release still reads every stored
    # hash; this release reads both formats either way. Off again = rollback (hashes already upgraded stay readable)
    password_hash_upgrade: bool = False
    # SR26-06: account and role administration, an administrator's password reset, API key creation, connector and
    # secret credential changes and the full backup ask an account signed in from the network for a sign-in of the
    # last 10 minutes, or its password again (POST /api/auth/verify). Never in chat; never the owner at this computer
    step_up: bool = True


@dataclass
class ToolsSettings:
    """
    Where the optional programs are looked for (engine/core/platform/program_paths.py): the PATH first, then these folders,
    then the program folders of the conda environment conda_env when it exists in the usual conda locations.
    """
    extra_program_dirs: list[str] = field(default_factory=list)   # e.g. ["/opt/djvulibre/bin"]
    conda_env: str = "carlegid_tools"        # conda environment holding optional programs; "" = not looked for
