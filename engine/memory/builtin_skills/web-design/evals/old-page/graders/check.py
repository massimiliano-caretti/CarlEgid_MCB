import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('index.html',)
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

page = "".join(p.read_text(errors="replace") for p in work.rglob("*") if p.suffix in (".html", ".css"))
kept = [t for t in ("Falegnameria Rovere", "Mobili su misura dal 1987.", "preventivo.html", "lavori.html", "Via dei Tigli 4, Borgoverde") if t not in page]
looks = {"variables": "--" in page and "var(" in page, "focus": ":focus" in page, "phone": "viewport" in page, "old tags": "<font" not in page and "bgcolor" not in page}
verdict(not kept and all(looks.values()), f"lost {kept}; {looks}")
