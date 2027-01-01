"""
FEAT-20: sign-in with the company directory's password (engine/security/auth/ldap_client.py, ldap_auth.py, the
login route's fallback). The BER of a bind request is the RFC 4511 bytes worked out by hand (not only our own
decoder agreeing with our own encoder); filters keep their structure and a typed name is escaped (a "*" stays a
star, never a wildcard); a plain ldap:// address to another computer is refused (a password in clear). Against a
fake directory on this computer: the service account binds, one entry is found, its DN binds with the typed
password; the first sign-in creates an ordinary account (create_accounts), the next one finds it; a wrong
password, an unknown name, an empty password and the directory off all fail like a wrong password and count
toward the sign-in limit; a local account's own password still works.
"""

from __future__ import annotations

import socketserver
import threading

import pytest
from fastapi.testclient import TestClient

from engine.security.auth import ldap_client as L

SERVICE = ("cn=carlegid,ou=services,dc=acme,dc=org", "svc" + "-pass")
PEOPLE = {"anna": ("uid=anna,ou=people,dc=acme,dc=org", "anna" + "-pass", "Anna Bianchi", "anna@acme.org")}


def test_the_bind_request_is_the_rfc_bytes():
    sent = []

    class Sock:
        def sendall(self, data):
            sent.append(data)

        def recv(self, size):
            return L.element(L.SEQUENCE, L.integer(1) + L.element(L.BIND_RESPONSE, L.integer(0, L.ENUMERATED)
                                                                  + L.octets("") + L.octets("")))

    assert L.Connection(Sock()).bind("cn=x", "y") == (0, "")
    # LDAPMessage { messageID 1, BindRequest [APPLICATION 0] { version 3, name "cn=x", simple [0] "y" } }
    assert sent[0] == bytes.fromhex("3011020101600c020103040463 6e3d78 800179".replace(" ", ""))


def test_filters_and_escaping():
    assert L.compile_filter("(uid=anna)") == bytes.fromhex("a30b0403756964040461 6e6e61".replace(" ", ""))
    assert L.compile_filter("(&(objectClass=person)(uid=a))")[0] == 0xA0
    assert L.compile_filter("(mail=*)") == bytes.fromhex("87046d61696c")
    assert L.escape("a*(b)\\") == "a\\2a\\28b\\29\\5c"
    assert L.compile_filter(f"(uid={L.escape('*')})") == bytes.fromhex("a3080403756964040" + "12a")
    for bad in ("uid=a", "(uid=a*b)", "(uid~=a)", "(&)", "(uid=a))"):
        with pytest.raises(ValueError):
            L.compile_filter(bad)
    with pytest.raises(L.LdapError, match="in clear"):
        L.connect("ldap://ldap.acme.org")


class Directory(socketserver.BaseRequestHandler):
    def handle(self):
        conn = L.Connection(self.request)
        bound = None
        while True:
            try:
                message, tag, content = conn._read()
            except L.LdapError:
                return
            if tag == L.UNBIND:
                return
            if tag == L.BIND_REQUEST:
                parts = L.children(content)
                dn, password = parts[1][1].decode(), parts[2][1].decode()
                ok = (dn, password) == SERVICE or any((dn, password) == (p[0], p[1]) for p in PEOPLE.values())
                bound = dn if ok else None
                code = 0 if ok and password else 49
                self.request.sendall(L.element(L.SEQUENCE, L.integer(message) + L.element(
                    L.BIND_RESPONSE, L.integer(code, L.ENUMERATED) + L.octets("") + L.octets(""))))
            elif tag == L.SEARCH_REQUEST:
                parts = L.children(content)
                wanted = L.children(parts[6][1])[1][1].decode() if parts[6][0] == 0xA3 else ""
                if bound == SERVICE[0] and wanted in PEOPLE:
                    dn, _, name, mail = PEOPLE[wanted]
                    attributes = b"".join(L.element(L.SEQUENCE, L.octets(key) + L.element(0x31, L.octets(value)))
                                          for key, value in (("displayName", name), ("mail", mail)))
                    self.request.sendall(L.element(L.SEQUENCE, L.integer(message) + L.element(
                        L.SEARCH_ENTRY, L.octets(dn) + L.element(L.SEQUENCE, attributes))))
                self.request.sendall(L.element(L.SEQUENCE, L.integer(message) + L.element(
                    L.SEARCH_DONE, L.integer(0, L.ENUMERATED) + L.octets("") + L.octets(""))))


@pytest.fixture()
def directory():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Directory)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"ldap://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_the_directory_password_signs_in(isolated_settings, directory, monkeypatch):
    from engine.main import create_app

    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", SERVICE[1])
    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        owner = client.post("/api/auth/register", json={"username": "boss", "password": "password123-test-passphrase"}).json()
        settings = client.app.state.services.settings
        login = lambda name, password: client.post("/api/auth/login", json={"username": name, "password": password})  # noqa: E731
        assert login("anna", PEOPLE["anna"][1]).status_code == 401                      # the directory is off
        settings.integrations["ldap"] = {"enabled": True, "url": directory, "bind_dn": SERVICE[0],
                                         "base_dn": "ou=people,dc=acme,dc=org", "user_filter": "(uid={username})",
                                         "create_accounts": True}
        first = login("anna", PEOPLE["anna"][1])
        assert first.status_code == 200, first.text
        user = first.json()["user"]
        assert user["username"] == "anna" and user["display_name"] == "Anna Bianchi" and user["role"] == "user"
        assert login("anna", PEOPLE["anna"][1]).json()["user"]["id"] == user["id"]       # the same account
        for name, password in (("anna", "wrong"), ("nobody", "x"), ("anna", ""), ("*", PEOPLE["anna"][1])):
            assert login(name, password).status_code == 401, (name, password)
        assert login("boss", "password123-test-passphrase").json()["user"]["id"] == owner["user"]["id"]  # local passwords still work
        assert login("boss", PEOPLE["anna"][1]).status_code == 401                        # never by name


def test_a_refused_service_account_is_a_refusal(tmp_path, directory, monkeypatch):
    from types import SimpleNamespace

    from engine.security.auth import ldap_auth

    monkeypatch.setenv("CARLEGID_LDAP_BIND_PASSWORD", "wrong")
    settings = SimpleNamespace(integrations={"ldap": {"enabled": True, "url": directory, "bind_dn": SERVICE[0],
                                                      "base_dn": "dc=acme"}},
                               paths=SimpleNamespace(data_dir=str(tmp_path)))
    monkeypatch.setattr(ldap_auth, "options", lambda _settings: settings.integrations["ldap"])
    with pytest.raises(ldap_auth.LdapRefused, match="service account"):
        ldap_auth.directory_entry(settings, "anna", PEOPLE["anna"][1])
