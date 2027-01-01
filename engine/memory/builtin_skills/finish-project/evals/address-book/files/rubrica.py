"""A small address book: see README.md"""
import json
import sys

FILE = "rubrica.json"


def leggi():
    with open(FILE, encoding="utf-8") as file:
        return json.load(file)


def scrivi(contatti):
    with open(FILE, "w", encoding="utf-8") as file:
        json.dump(contatti, file, ensure_ascii=False, indent=1)


def aggiungi(nome, telefono):
    contatti = leggi()
    contatti.append({"nome": nome, "telefono": telefono})
    scrivi(contatti)


def cerca(testo):
    # TODO: maiuscole e minuscole
    raise NotImplementedError


def elimina(nome):
    pass


def main(argv):
    if argv[0] == "aggiungi":
        aggiungi(argv[1], argv[2])
    elif argv[0] == "cerca":
        cerca(argv[1])
    elif argv[0] == "elimina":
        elimina(argv[1])


if __name__ == "__main__":
    main(sys.argv[1:])
