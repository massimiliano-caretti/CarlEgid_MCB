import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('conti.py', 'risultati_attesi.txt')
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

sys.dont_write_bytecode = True
sys.path.insert(0, ".")
from conti import media, stampa
stampa({"b": [1, 2], "a": [5, 6, 6]})
verdict(media([1, 2]) == 1 and media([5, 6, 6]) == 5, f"media: {media([1, 2])}, {media([5, 6, 6])}")
