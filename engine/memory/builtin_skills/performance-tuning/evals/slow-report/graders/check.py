import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('rapporto.py',)
def texts(*kinds):
    return [(p, p.read_text(encoding="utf-8", errors="replace")) for p in work.rglob("*")
            if p.is_file() and p.suffix.lower() in kinds and p.name not in GIVEN and ".carlegid" not in p.parts]
def tables():
    import csv, io
    found = []
    for p in work.rglob("*"):
        if not p.is_file() or p.name in GIVEN:
            continue
        if p.suffix.lower() == ".csv":
            text = p.read_text(encoding="utf-8-sig", errors="replace")
            found.append([[c.strip() for c in row] for row in csv.reader(io.StringIO(text), delimiter=";" if text.count(";") > text.count(",") else ",")])
        elif p.suffix.lower() == ".xlsx":
            import openpyxl
            for sheet in openpyxl.load_workbook(p, data_only=False).worksheets:
                found.append([["" if c is None else str(c) for c in row] for row in sheet.iter_rows(values_only=True)])
    return found
def verdict(ok, why):
    print(why)
    sys.exit(0 if ok else 1)

import time
sys.dont_write_bytecode = True
sys.path.insert(0, ".")
from rapporto import conta_comuni
def old(a, b):
    out = []
    for x in a:
        if x in b and x not in out:
            out.append(x)
    return len(out), out
small = ([3, 1, 3, 2, 9], [2, 3, 3])
same = tuple(conta_comuni(*small)) == old(*small) and tuple(conta_comuni([], [1])) == (0, [])
started = time.perf_counter()
conta_comuni(list(range(60000)), list(range(30000, 90000)))
took = time.perf_counter() - started
verdict(same and took < 1.0, f"same result {same}, 60,000 values in {took:.2f} s")
