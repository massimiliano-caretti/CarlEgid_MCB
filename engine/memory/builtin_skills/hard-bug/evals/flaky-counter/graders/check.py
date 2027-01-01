import pathlib, sys
work = pathlib.Path(".")
GIVEN = ('visite.py', 'test_visite.py')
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

import os, subprocess
code = "from visite import ultimi; assert ultimi(['ada','bea','ada','cleo'],2)==['cleo','ada']; assert ultimi(['a','b','c','a'],3)==['a','c','b']; assert ultimi([],2)==[]"
bad = sum(subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONHASHSEED": str(seed), "PYTHONPATH": ".", "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True).returncode != 0 for seed in range(20))
kept = "[\"cleo\", \"ada\"]" in pathlib.Path("test_visite.py").read_text()
verdict(bad == 0 and kept, f"{bad} of 20 runs fail, the test's expectation kept {kept}")
