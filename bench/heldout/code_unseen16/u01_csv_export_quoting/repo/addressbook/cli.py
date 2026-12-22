from __future__ import annotations

import argparse
import sys

from addressbook import store
from addressbook.export import DEFAULT_COLUMNS, to_csv


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="addressbook")
    parser.add_argument("file")
    parser.add_argument("--city")
    parser.add_argument("--columns", default=",".join(DEFAULT_COLUMNS))
    args = parser.parse_args(argv)
    contacts = store.sorted_contacts(store.by_city(store.load(args.file), args.city))
    sys.stdout.write(to_csv(contacts, tuple(args.columns.split(","))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
