import pathlib, re, sys
work = pathlib.Path(".")
GIVEN = ()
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

root = next(iter(work.rglob("project.godot")), None)
if root is None:
    verdict(False, "no project.godot")
base, missing = root.parent, []
for p in base.rglob("*"):
    if p.suffix in (".tscn", ".gd", ".godot"):
        for ref in re.findall(r'"res://([^"*]+)"', p.read_text(errors="replace")):
            if not ref.startswith(".godot") and not (base / ref).exists():
                missing.append(ref)
scripts = "".join(p.read_text(errors="replace") for p in base.rglob("*.gd"))
old = re.findall(r"\b(?:KinematicBody2D|onready var|export var|yield\()", re.sub(r"@onready var|@export var", "", scripts))
# A scene is data: Godot does not open one with a "#" line or with code as a value; a script's $Node must exist
scenes = "\n".join(p.read_text(errors="replace") for p in base.rglob("*.tscn"))
code = re.findall(r"(?m)^(?:#.*|\w[\w/]* *= *.*(?:\.new\(|\" *%).*)$", scenes)
names = set(re.findall(r'\[node name="([^"]+)"', scenes)) | set(re.findall(r'\bname *= *&?"([^"]+)"', scripts))
asked = re.findall(r'\$"?([A-Za-z_][\w/]*)', re.sub(r"(?m)#.*$", "", scripts))
absent = sorted({path for path in asked if path.split("/")[-1] not in names})
verdict(not missing and not old and not code and not absent and "main_scene" in root.read_text(),
        f"missing files {missing[:4]}, Godot 3 words {old[:4]}, not a scene's text {code[:2]}, nodes not there {absent[:4]}")
