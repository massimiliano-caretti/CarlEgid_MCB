"""
The package installs of a permission dialog (agent.confirm_installs, permission_manager.py): what the dialog's
"package_install" field names and the caution shown above its summary.
"""

from __future__ import annotations

from engine.core.i18n import msg


def install_details(installs: list[str]) -> dict[str, list[str]]:
    """{"managers": [...], "packages": [...]} of "manager:name" items (the dialog's "package_install" field)."""
    managers: list[str] = []
    packages: list[str] = []
    for item in installs:
        manager, _, name = item.partition(":")
        if manager and manager not in managers:
            managers.append(manager)
        if name and name not in packages:
            packages.append(name)
    return {"managers": managers, "packages": packages[:20]}


def install_warning(installs: list[str]) -> str:
    """The caution of the dialog: what would be installed and with which manager."""
    details = install_details(installs)
    return msg("Package install: {packages} (with {managers}). Installing programs or libraries always needs your "
               "explicit OK.", packages=", ".join(details["packages"]) or "?",
               managers=", ".join(details["managers"]) or "?")
