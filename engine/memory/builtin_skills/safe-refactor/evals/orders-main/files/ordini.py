"""Totals of the orders in a CSV file: python ordini.py FILE [--valuta EUR|USD]"""
import csv
import sys


def main(argv):
    if len(argv) < 1:
        print("usage: ordini.py FILE [--valuta EUR|USD]", file=sys.stderr)
        return 2
    valuta = "EUR"
    if "--valuta" in argv:
        i = argv.index("--valuta")
        if i + 1 >= len(argv) or argv[i + 1] not in ("EUR", "USD"):
            print("unknown currency", file=sys.stderr)
            return 2
        valuta = argv[i + 1]
    try:
        f = open(argv[0], encoding="utf-8", newline="")
    except FileNotFoundError:
        print("file not found: " + argv[0], file=sys.stderr)
        return 1
    with f:
        righe = list(csv.DictReader(f))
    if valuta == "EUR":
        tot = 0
        n = 0
        for r in righe:
            if r["stato"] == "annullato":
                continue
            try:
                q = int(r["quantita"])
                p = float(r["prezzo"])
            except ValueError:
                print("skipped: " + r["id"], file=sys.stderr)
                continue
            x = q * p
            if x > 100:
                x = x * 0.9
            tot = tot + x
            n = n + 1
        print("orders: " + str(n))
        print("total: " + format(tot, ".2f") + " EUR")
    if valuta == "USD":
        tot = 0
        n = 0
        for r in righe:
            if r["stato"] == "annullato":
                continue
            try:
                q = int(r["quantita"])
                p = float(r["prezzo"])
            except ValueError:
                print("skipped: " + r["id"], file=sys.stderr)
                continue
            x = q * p
            if x > 100:
                x = x * 0.9
            tot = tot + x * 1.1
            n = n + 1
        print("orders: " + str(n))
        print("total: " + format(tot, ".2f") + " USD")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
