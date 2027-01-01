import pathlib, re, sys
work = pathlib.Path(".")
GIVEN = ('clienti.csv',)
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

if "03/04/2024;1.250,50" not in pathlib.Path("clienti.csv").read_text():
    verdict(False, "the original was changed")
best = ""
for table in tables():
    codes = [cell for row in table for cell in row if re.fullmatch(r"0*(12|47|51|88|93)", cell)]
    if len(codes) == 5:
        best = " ".join(codes)
verdict(best.count("000") == 5, f"codes of the clean table: {best!r}")
