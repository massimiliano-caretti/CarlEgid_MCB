import sys
from importlib.resources import files


def main():
    text = files("saluti").joinpath("modelli", "saluto.txt").read_text(encoding="utf-8")
    print(text.strip().format(nome=sys.argv[1]))
