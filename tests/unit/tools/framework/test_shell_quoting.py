"""Known folders with spaces written without quotes are quoted before the shell runs them."""

from __future__ import annotations

import pytest

from engine.tools.framework.shell_quoting import quote_known_paths

FOLDERS = ["/home/me/SOME PROJECTS/GARDEN_APP", "/home/me/SOME PROJECTS/CarlEgid/data", None]


@pytest.mark.parametrize("command, expected", [
    ("cp downloads/x.onnx /home/me/SOME PROJECTS/GARDEN_APP/models/",
     'cp downloads/x.onnx "/home/me/SOME PROJECTS/GARDEN_APP/models/"'),
    ("python3 /home/me/SOME PROJECTS/CarlEgid/data/a.py && cat /home/me/SOME PROJECTS/b.txt",
     'python3 "/home/me/SOME PROJECTS/CarlEgid/data/a.py" && cat "/home/me/SOME PROJECTS/b.txt"'),
    ("cmd --out=/home/me/SOME PROJECTS/out.txt", 'cmd --out="/home/me/SOME PROJECTS/out.txt"'),
    ("cp '/home/me/SOME PROJECTS/x' /tmp", "cp '/home/me/SOME PROJECTS/x' /tmp"),
    ("ls /home/me/MY\\ CODE/", "ls /home/me/MY\\ CODE/"),
    ('echo "/home/me/SOME PROJECTS/x"', 'echo "/home/me/SOME PROJECTS/x"'),
    ("echo /home/me/SOME PROJECTS/$HOME", "echo /home/me/SOME PROJECTS/$HOME"),
])
def test_quoting(command, expected):
    assert quote_known_paths(command, FOLDERS)[0] == expected


HERE = "/home/me/SOME PROJECTS/GARDEN_APP"


@pytest.mark.parametrize("command, expected", [
    (f"cat > README.md <<'EOF'\nData in {HERE}/data, it's local.\nEOF\nls {HERE}/data",
     f"cat > README.md <<'EOF'\nData in {HERE}/data, it's local.\nEOF\nls \"{HERE}/data\""),
    (f"cat > {HERE}/a.txt <<-\"END\"\n\t{HERE}/x\n\tEND\ncp a.txt {HERE}/b",
     f"cat > \"{HERE}/a.txt\" <<-\"END\"\n\t{HERE}/x\n\tEND\ncp a.txt \"{HERE}/b\""),
    (f"python3 - <<PY\nprint(1) # {HERE}/x\nPY", f"python3 - <<PY\nprint(1) # {HERE}/x\nPY"),
    (f"bash -e <<'EOF'\nls {HERE}/x\nEOF", f"bash -e <<'EOF'\nls \"{HERE}/x\"\nEOF"),       # a shell reads it
    (f"cat <<< {HERE}/x", f"cat <<< \"{HERE}/x\""),                                            # a here-string is a word
    (f"echo '<<EOF'\nls {HERE}/x", f"echo '<<EOF'\nls \"{HERE}/x\""),
    (f"echo $((1 << 2))\nls {HERE}/x", f"echo $((1 << 2))\nls \"{HERE}/x\""),
])
def test_the_text_of_a_here_document_is_not_the_command(command, expected):
    assert quote_known_paths(command, FOLDERS)[0] == expected
