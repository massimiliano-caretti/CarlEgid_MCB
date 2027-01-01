import sys

from billing.core import calc_total


def main(argv):
    items = [(float(p), int(q)) for p, q in (pair.split("x") for pair in argv)]
    print(calc_total(items))


if __name__ == "__main__":
    main(sys.argv[1:])
