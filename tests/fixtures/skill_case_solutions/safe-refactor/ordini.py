"""Totals of the orders in a CSV file: python ordini.py FILE [--valuta EUR|USD]"""
import csv
import sys

RATES = {"EUR": 1, "USD": 1.1}


def say(text):
    print(text, file=sys.stderr)


def amount(row):
    value = int(row["quantita"]) * float(row["prezzo"])
    return value * 0.9 if value > 100 else value


def total(rows, rate):
    count, result = 0, 0
    for row in rows:
        if row["stato"] == "annullato":
            continue
        try:
            result += amount(row) * rate
        except ValueError:
            say("skipped: " + row["id"])
            continue
        count += 1
    return count, result


def currency(argv):
    if "--valuta" not in argv:
        return "EUR"
    after = argv[argv.index("--valuta") + 1:]
    return after[0] if after and after[0] in RATES else None


def main(argv):
    if not argv:
        say("usage: ordini.py FILE [--valuta EUR|USD]")
        return 2
    chosen = currency(argv)
    if chosen is None:
        say("unknown currency")
        return 2
    try:
        with open(argv[0], encoding="utf-8", newline="") as file:
            rows = list(csv.DictReader(file))
    except FileNotFoundError:
        say("file not found: " + argv[0])
        return 1
    count, result = total(rows, RATES[chosen])
    print(f"orders: {count}\ntotal: {result:.2f} {chosen}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
