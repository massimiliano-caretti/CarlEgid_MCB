import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('IMG_20240705_101112.txt', 'fattura luce marzo.txt', 'fattura luce marzo (1).txt', 'ricetta torta.txt', 'contratto affitto.txt', 'appunti.txt', 'fattura gas aprile.txt')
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

bodies = [p.read_text(errors="replace") for p in work.rglob("*.txt")]
needed = ["foto del mare", "ricetta", "contratto", "telefonare", "fattura aprile 2025"]
kept = sum("fattura marzo 2025" in b and len(b) < 40 for b in bodies)
lost = [w for w in needed if w != "ricetta" and not any(w in b for b in bodies)] + ([] if any("uova" in b for b in bodies) else ["ricetta"])
verdict(not lost and kept >= 2, f"lost {lost}, copies of the bill {kept}")
