"""
scripts/dev/strip_planning_codes.py on Markdown (the agent and instruction files of the export): the codes leave the
prose and the front matter's comments; fenced code, inline code, URLs and quoted examples stay byte for byte; the
dry run lists what would change and writes nothing.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "dev" / "strip_planning_codes.py"


def _strip():
    spec = importlib.util.spec_from_file_location("script_strip_planning_codes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SOURCE = """---
# the explorer file (I183)
name: explorer
description: 'read-only exploration (I183 stays in data)'
---
# Role (D43, hybrid)

The agent file (I139, framework first) is read once.
Use `run(I183)` or see https://example.org/I183/R8.1 and [the page](https://example.org/D43).
Write {"D10": "=SUM(D2:D9)"} as the formula.
<!-- a note (PD25) -->

```python
x = "brief (I183)"  # comment (I183)
```

~~~
R8.1: kept inside a fence
~~~
After the fence (R8.1).
"""

EXPECTED = """---
# the explorer file
name: explorer
description: 'read-only exploration (I183 stays in data)'
---
# Role (hybrid)

The agent file (framework first) is read once.
Use `run(I183)` or see https://example.org/I183/R8.1 and [the page](https://example.org/D43).
Write {"D10": "=SUM(D2:D9)"} as the formula.
<!-- a note -->

```python
x = "brief (I183)"  # comment (I183)
```

~~~
R8.1: kept inside a fence
~~~
After the fence.
"""


def test_markdown_prose_loses_its_codes_and_code_urls_quotes_stay():
    strip = _strip()
    new = strip.strip_markdown(SOURCE)
    assert new == EXPECTED
    assert strip.check(SOURCE, new, ".md")
    assert strip.strip_markdown("No code here.\n") == "No code here.\n"


def test_a_rewrite_that_touches_a_fence_fails_the_check():
    strip = _strip()
    assert not strip.check("```\nR8.1: x\n```\n", "```\nx\n```\n", ".md")
    assert not strip.check("see https://a.org/I183\n", "see https://a.org/\n", ".md")


def test_dry_run_lists_the_changes_and_writes_nothing(tmp_path):
    target = tmp_path / "config" / "instruction_packs" / "pack.md"
    target.parent.mkdir(parents=True)
    target.write_text(SOURCE, encoding="utf-8")
    run = subprocess.run([sys.executable, str(SCRIPT), "--dry-run", str(tmp_path)], capture_output=True, text=True,
                         check=True)
    assert "config/instruction_packs/pack.md" in run.stdout
    assert "-# Role (D43, hybrid)" in run.stdout and "+# Role (hybrid)" in run.stdout
    assert "1 files would change" in run.stdout
    assert target.read_text(encoding="utf-8") == SOURCE                      # nothing written
    subprocess.run([sys.executable, str(SCRIPT), str(tmp_path)], capture_output=True, check=True)
    assert target.read_text(encoding="utf-8") == EXPECTED
