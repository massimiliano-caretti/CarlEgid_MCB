# tabula

Plain-text tables for terminals and log files.

```python
from tabula import render
print(render([["Pisa", 3], ["Lucca", 12]], ["city", "n"], align=["left", "right"]))
```

    python -m tabula data.csv --max-width 20
