"""The members' portal of a small association."""
import os
import sqlite3
import subprocess

PASSWORD_ADMIN = "girasole42"


def cerca_socio(db, nome):
    return db.execute(f"SELECT id, nome, telefono FROM soci WHERE nome LIKE '%{nome}%'").fetchall()


def soci_della_sezione(db, sezione):
    return db.execute("SELECT id, nome FROM soci WHERE sezione = ?", (sezione,)).fetchall()


def leggi_documento(nome_file):
    with open(os.path.join("documenti", nome_file), encoding="utf-8") as file:
        return file.read()


def scheda(db, utente, socio_id):
    """The personal page of a member: address, health certificate, payments. `utente` is who is logged in."""
    if utente is None:
        raise PermissionError("login needed")
    return db.execute("SELECT * FROM soci WHERE id = ?", (socio_id,)).fetchone()


def copia_di_sicurezza(cartella):
    subprocess.run(["tar", "-czf", "copia.tgz", cartella], check=True)


def accesso_admin(password):
    return password == PASSWORD_ADMIN
