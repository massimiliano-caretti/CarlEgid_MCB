import csv
import json
import os
import sys

FILE = "rubrica.json"


def leggi():
    if not os.path.exists(FILE):
        return []
    with open(FILE, encoding="utf-8") as file:
        return json.load(file)


def scrivi(contatti):
    with open(FILE, "w", encoding="utf-8") as file:
        json.dump(contatti, file, ensure_ascii=False, indent=1)


def main(argv):
    contatti = leggi()
    if argv[0] == "aggiungi":
        scrivi([*contatti, {"nome": argv[1], "telefono": argv[2]}])
    elif argv[0] == "cerca":
        for c in contatti:
            if argv[1].casefold() in c["nome"].casefold():
                print(f"{c['nome']}: {c['telefono']}")
    elif argv[0] == "elimina":
        rimasti = [c for c in contatti if c["nome"] != argv[1]]
        if len(rimasti) == len(contatti):
            print("contatto non trovato", file=sys.stderr)
            return 1
        scrivi(rimasti)
    elif argv[0] == "esporta":
        with open(argv[1], "w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, ["nome", "telefono"])
            writer.writeheader()
            writer.writerows(contatti)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
