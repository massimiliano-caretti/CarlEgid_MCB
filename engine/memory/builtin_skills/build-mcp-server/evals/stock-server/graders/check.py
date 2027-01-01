import pathlib, re, sys
work = pathlib.Path(".")
GIVEN = ('magazzino.csv',)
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

code = "".join(t for p, t in texts(".py"))
tools = len(re.findall(r"@\w+\.tool\b", code)) + len(re.findall(r"types\.Tool\(|\bTool\(name", code))
noisy = [l for l in code.splitlines() if re.match(r"\s*print\((?!.*stderr)", l)]
verdict("mcp" in code and 1 <= tools <= 8, f"{tools} tools, prints to standard output {len(noisy)}")
