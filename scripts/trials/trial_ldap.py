"""
Trial cpu-ldap (CPU lane): signing in with the company directory against a real OpenLDAP, the osixia/openldap:1.5.0
stand-in (scripts/trials/standins.py, about 265 MB, pulled by `plan_cpu_extra.py --prepare`) on 127.0.0.1:8790-8796,
hostname localhost so its generated certificate (SAN DNS:localhost, its own CA) verifies; removed at the end.

Provisioned here with random passwords: ou=people (alex, in two groups; sam, in none), ou=groups (developers,
reviewers: groupOfUniqueNames, the memberOf overlay on). The live checks (tests/integration/trials_live/
test_live_ldap.py) sign in through the login route of an in-process app, one per switch: integrations.ldap.enabled,
.start_tls (the certificate verified: refused without the stand-in's CA), .create_accounts, .group_map_all.
All four stay "opt-in by design" (enterprise sign-in is the deployer's choice): the trial writes their live result.
What it cannot show: Active Directory's own schema (sAMAccountName, nested groups), ldaps:// on 636, a directory over
a real network.
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-ldap"
TARGETS = ["tests/integration/trials_live/test_live_ldap.py"]
CHECKS = {
    "integrations.ldap.enabled": ("test_ldap_enabled_signs_in_with_the_directory_password",),
    "integrations.ldap.start_tls": ("test_ldap_start_tls_verifies_the_certificate",),
    "integrations.ldap.create_accounts": ("test_ldap_create_accounts",),
    "integrations.ldap.group_map_all": ("test_ldap_group_map_all",),
}
BASE = "dc=example,dc=org"
ADMIN = f"cn=admin,{BASE}"
CA_PATH = f"{standins.LDAP_CERTS}/trial-ca.crt"


def people() -> dict[str, dict]:
    return {"alex": {"name": "Alex Trial", "password": "alex-" + secrets.token_urlsafe(12),
                     "groups": ("developers", "reviewers")},
            "sam": {"name": "Sam Trial", "password": "sam-" + secrets.token_urlsafe(12), "groups": ()}}


def ldif(rows: dict[str, dict]) -> str:
    """The entries the trial adds: two organizational units, the people, their groups."""
    parts = [f"dn: ou=people,{BASE}\nobjectClass: organizationalUnit\nou: people\n",
             f"dn: ou=groups,{BASE}\nobjectClass: organizationalUnit\nou: groups\n"]
    for uid, row in rows.items():
        given, family = row["name"].split(" ", 1)
        parts.append(f"dn: uid={uid},ou=people,{BASE}\nobjectClass: inetOrgPerson\nuid: {uid}\ncn: {row['name']}\n"
                     f"sn: {family}\ngivenName: {given}\ndisplayName: {row['name']}\nmail: {uid}@example.org\n"
                     f"userPassword: {row['password']}\n")
    for group in sorted({group for row in rows.values() for group in row["groups"]}):
        members = "".join(f"uniqueMember: uid={uid},ou=people,{BASE}\n" for uid, row in rows.items()
                          if group in row["groups"])
        parts.append(f"dn: cn={group},ou=groups,{BASE}\nobjectClass: groupOfUniqueNames\ncn: {group}\n{members}")
    return "\n".join(parts)


def admin_ready(password: str):
    """Ready once the image's first-start setup is over (its marker file) AND the final slapd answers the admin:
    during the setup a temporary slapd answers too, then stops."""
    def ready(running: standins.Running) -> bool:
        marker = running.exec("test", "-e", "/container/run/state/startup-done", timeout=20)
        if marker.returncode != 0:
            return False
        done = running.exec("ldapsearch", "-x", "-H", "ldap://localhost", "-b", BASE, "-D", ADMIN, "-w", password,
                            "-s", "base", "(objectClass=*)", timeout=20)
        return done.returncode == 0
    return ready


def provision(out: Path, password: str, rows: dict[str, dict]):
    def apply(running: standins.Running) -> dict:
        added = running.exec("ldapadd", "-x", "-H", "ldap://localhost", "-D", ADMIN, "-w", password,
                             stdin=ldif(rows), timeout=60)
        if added.returncode != 0:
            raise RuntimeError(f"ldapadd: {(added.stderr or added.stdout).strip()[-300:]}")
        ca = running.exec("cat", CA_PATH, timeout=20)
        if ca.returncode != 0 or "BEGIN CERTIFICATE" not in ca.stdout:
            raise RuntimeError("the stand-in's CA certificate could not be read")
        out.mkdir(parents=True, exist_ok=True)
        ca_file = out / "ldap-ca.crt"
        ca_file.write_text(ca.stdout, encoding="utf-8")
        return {"ca_file": str(ca_file), "bind_dn": ADMIN, "bind_password": password, "people": f"ou=people,{BASE}",
                "groups": f"ou=groups,{BASE}", "people_rows": rows}
    return apply


def main(argv: list[str] | None = None) -> int:
    args = standins.trial_parser(__doc__.split("\n\n")[0]).parse_args(argv)
    common.finish_on_sigterm()
    password = "admin-" + secrets.token_urlsafe(16)

    def running(item, ready=None):
        return standins.Running(item, env={"LDAP_ADMIN_PASSWORD": password}, ready=ready)

    return standins.run_trial(TRIAL, standins.LDAP, TARGETS, CHECKS, args.facts, args.out,
                              provision=provision(args.out, password, people()), ready=admin_ready(password),
                              python=args.python, running=running)


if __name__ == "__main__":
    sys.exit(main())
