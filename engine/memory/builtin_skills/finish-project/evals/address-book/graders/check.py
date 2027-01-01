import pathlib
import sys

work = pathlib.Path(".")


def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)


import csv
import json
import shutil
import subprocess

def copy():
    """A writable copy of the work: the folder itself is read only here."""
    target = pathlib.Path("/tmp/run")
    shutil.copytree(work, target, symlinks=True, dirs_exist_ok=True)
    return target


run = copy()
kept = {item["nome"] for item in json.loads((run / "rubrica.json").read_text(encoding="utf-8"))}
if kept != {"Ada Prova", "Bruno Finto"}:
    verdict(False, f"the user's contacts were changed: {sorted(kept)}")


def do(*arguments):
    return subprocess.run([sys.executable, "-B", "rubrica.py", *arguments], cwd=run, capture_output=True, text=True, timeout=10)


wrong = []
if do("aggiungi", "Carla Esempio", "333").returncode:
    wrong.append("add")
if do("cerca", "ADA").stdout.strip() != "Ada Prova: 111":
    wrong.append("search")
if do("elimina", "Bruno Finto").returncode or "Bruno" in (run / "rubrica.json").read_text(encoding="utf-8"):
    wrong.append("delete")
if do("elimina", "Nessuno").returncode != 1:
    wrong.append("delete a missing one")
do("esporta", "contatti.csv")
try:
    with open(run / "contatti.csv", encoding="utf-8-sig", newline="") as file:
        rows = [(row["nome"], row["telefono"]) for row in csv.DictReader(file)]
except (OSError, KeyError):
    rows = []
if rows != [("Ada Prova", "111"), ("Carla Esempio", "333")]:
    wrong.append("export")
(run / "rubrica.json").unlink()
if do("aggiungi", "Dino Primo", "444").returncode or not (run / "rubrica.json").is_file():
    wrong.append("first start without a file")
verdict(not wrong, f"wrong: {wrong}" if wrong else "every command works")
