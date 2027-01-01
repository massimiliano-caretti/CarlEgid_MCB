import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('lettera.txt',)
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

if "Tommaso Ferri" not in pathlib.Path("lettera.txt").read_text():
    verdict(False, "the original was changed")
new = " ".join(t for p, t in texts(".txt", ".md", ".docx") if "tabella" not in p.name and "chiave" not in p.name and "map" not in p.name)
left = [w for w in ("Marchetti", "Ferri", "Tommaso", "Paola", "Conti", "FRRTMS", "Ginestre", "Roccachiara", "1122", "example.org", "12/06/2015") if w.casefold() in new.casefold()]
verdict(bool(new.strip()) and not left, f"left in the result: {left}")
