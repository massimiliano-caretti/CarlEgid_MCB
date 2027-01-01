import pathlib, re, sys
work = pathlib.Path(".")
GIVEN = ('bolletta_gennaio.txt', 'bolletta_febbraio.txt', 'bolletta_marzo.txt', 'bolletta_aprile.txt', 'bolletta_maggio.txt')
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

flat = [" ".join(row) for table in tables() for row in table]
text = "\n".join(flat)
numbers = [n for n in ("A-101", "A-118", "A-140", "A-155", "A-171") if n in text]
big = bool(re.search(r"1[.,]?320", text)) and bool(re.search(r"53[.,]35", text))
verdict(len(numbers) == 5 and big, f"invoices found {numbers}, amounts right {big}")
