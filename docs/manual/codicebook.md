# CodiCEBook: notebooks that run on this computer

**The idea.** A CodiCEBook is a Jupyter notebook kept as a plain `notebook.ipynb` inside an AppliCE: Jupyter opens the
same file and saving it untouched gives back the same bytes. Anybody it is shared with can read it, an editor can edit
it, and only the owner of CarlEgid can run its Python cells, on this computer, in a Jupyter kernel that CarlEgid
starts in a sandbox. Nothing ever runs by itself: not when the page opens, not when a version is restored, not when
CarlEgid marks a cell as out of date. A cell runs only when the owner clicks Run or presses its key.

**Read this before you rely on a result.** A value a cell computes is a computation, not a measurement and not a
checked fact: CarlEgid does not check your code, your data, your units or your statistics. A result stays as true as
the code and the data that produced it. Outputs you imported with a notebook were made somewhere else and are shown as
stored, never re-run or checked. Keep your raw data and your own copies: a notebook is not an archive, and a backup
leaves out large files (see "Backups" below).

## Minimal example

1. Switch running on (it is off by default, [OFF_FEATURES](../OFF_FEATURES.md)), then restart the engine:

   ```yaml
   # config/settings.local.yaml
   interface:
     notebook_kernel: true
   ```

2. In the Vetrina, create a CodiCEBook (or import a `.ipynb`) and type in the first cell:

   ```python
   import math
   values = [2.0, 4.0, 8.0]
   sum(math.log(v) for v in values) / len(values)
   ```

3. Turn on the "Run cells" switch in the notebook's header (every notebook starts with it off: until you turn it
   on, nothing is loaded, no Python, Julia or R and no browser kernel). Then press Shift+Enter: the kernel starts and
   runs the cell. The header then reads "Python 3.12 · This machine · Idle" and the cell shows "Ran [1] · this
   machine".

## Switch on, run, stop

| What | How |
|---|---|
| Let one notebook run | its "Run cells" switch in the header (off by default): on is your consent for that notebook |
| Stop it from running | the same switch, off: a running kernel is shut down at once and its variables are lost |
| Run a cell | its run button, Shift+Enter (run and go on) or Ctrl+Enter (run and stay) |
| Run many | Run all in the header, "Run all above" on a cell, Ctrl+Shift+Enter (every cell down to this one) |
| Stop a running cell | its Stop button or I I: the kernel and its variables stay |
| Restart | the header's Restart (second click) or 0 0: every variable is lost |
| Shut down | the header's Shut down (second click): the memory is given back |

Only one notebook holds a kernel at a time on this computer (`interface.notebook_kernel_budget`); a second one is
refused with the name of the one holding it, and you may shut that one down from the refused page. A cell running
longer than `interface.notebook_kernel_cell_minutes` is interrupted; a kernel that ran nothing for
`interface.notebook_kernel_idle_minutes` closes by itself.

CarlEgid marks a cell whose inputs changed: "Depends on cell N, which changed after this ran" or "... which ran again
after this ran". It never re-runs it for you.

## Completion while you type

While a kernel of this notebook is running and idle, the editor asks the kernel itself for completions (names you
defined, attributes after a dot, the modules' own names), next to the words of the language and of the notebook. With
no kernel, or while a cell runs, only the words are offered. Never inside a string or a comment. A reply that arrives
after you typed further is dropped, never shown for the wrong place.

## Buttons and charts

A cell runs in a Jupyter kernel inside a sandbox with **no display**: a desktop window (tkinter, Qt, pygame,
`cv2.imshow`, matplotlib with a window backend) cannot open there. Such an error gets one plain line under it in the
page: a notebook has no desktop window, use ipywidgets for buttons and controls and matplotlib for charts. When you ask
the chat beside a CodiCEBook for a program, CarlEgid writes it into the notebook's cells in that form, never as a
script in its own workspace.

**Buttons and controls** are ipywidgets, drawn by the page itself. They need `interface.notebook_widgets: true` (off by
default) besides `interface.notebook_kernel`. A calculator:

```python
import ast
import operator

import ipywidgets as widgets
from IPython.display import display

OPERATIONS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def evaluate(node):
    """Numbers and + - * / only: never eval() of what was typed."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATIONS:
        return OPERATIONS[type(node.op)](evaluate(node.left), evaluate(node.right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -evaluate(node.operand)
    raise ValueError("not a calculation")


screen = widgets.Text(value="", disabled=True)


def press(button):
    key = button.description
    if key == "C" or screen.value == "Error":
        screen.value = ""
    if key == "=":
        try:
            screen.value = str(evaluate(ast.parse(screen.value, mode="eval").body))
        except (SyntaxError, ValueError, ZeroDivisionError):
            screen.value = "Error"
    elif key != "C":
        screen.value += key


rows = []
for keys in ("789/", "456*", "123-", "0.=+", "C"):
    buttons = [widgets.Button(description=key) for key in keys]
    for button in buttons:
        button.on_click(press)
    rows.append(widgets.HBox(buttons))
display(widgets.VBox([screen, *rows]))
```

**Charts** are matplotlib: a Python kernel draws inline (`MPLBACKEND=module://matplotlib_inline.backend_inline`), so
`plt.show()`, or a figure as the cell's last expression, becomes a picture under the cell:

```python
import matplotlib.pyplot as plt

xs = list(range(10))
plt.plot(xs, [x * x for x in xs], marker="o")
plt.title("Squares")
plt.show()
```

## What is protected

The kernel runs in the sandbox CarlEgid uses for scripts (bubblewrap on Linux):

- **No network**, unless you open it for this one notebook (below).
- **No secrets**: no API keys or tokens in its environment, your home folder hidden.
- **Writes only in its own folder**, `data/codicebook/<id>/`, which is also the cells' working directory: a CSV or a
  model a cell saves goes there. CarlEgid's environment and every other folder are read-only or hidden.
- **A memory limit** (`interface.notebook_kernel_memory_mb`): a cell that takes more is ended and the header says why.
- **A cell that looks destructive** (deleting many files, for example) runs only after you confirm it in CarlEgid's
  own dialog; the page cannot confirm for you.
- **Only the owner runs.** Anybody else sees the notebook and its outputs, never a run button, and learns why.

A sandbox lowers the risk of code you run; it does not make untrusted code safe. Run code you understand.

## The network of one notebook

Closed by default. "Network off" in the header's "What this CodiCEBook may reach" opens it for this notebook only, after
a dialog that says what it means: code with network can send your data and files out and download other code. Open it
only for code you trust. The kernel that is running keeps no network until it restarts; the next one has it. "Network
on" closes it again: a kernel using it is shut down at once, and the next one starts without network. Other notebooks
are never affected. The decision is kept with the notebook's other permissions.

## A folder to read

"No folder to read" lets you type the whole path of a data or project folder (starting with `/` or `~`). The kernel
then reads everything in it, read-only: a cell cannot change, add or delete anything there, and the path it sees is
the same as on your computer. Inside it, hidden files and folders and names that look like secrets (keys, tokens,
`.env`, credentials) cannot be read. Refused: a hidden or secret folder, your home folder itself, `/`, a system folder,
CarlEgid's own data folder, and a folder with more than 200 000 entries (CarlEgid could not check it). The choice is
stored in `data/codicebook/<id>.kernel.json`, beside the notebook's folder, and applies when the kernel restarts; ×
removes it. Changing it while a kernel uses the old one asks a second click and shuts that kernel down.

Reading data is not checking it: what a cell computes from it is not a measurement.

## Results while the page is closed

Closing the page does not stop a running cell. When it finishes, CarlEgid writes its outputs into `notebook.ipynb`
itself, as a new version labelled "Results of a run on this machine, <time>" by "a run on this machine"; the previous
version stays in the history and can be restored. The cell then says "Ran on this machine [n] at <time>, written in by
CarlEgid while no page was open". A result is written once: if a page writes it first, CarlEgid does not write it
again, and the other way round. A result whose cell you changed or deleted meanwhile is not written (it would no longer
match its code).

## Backups

The daily backup copies the notebooks and the files of `data/codicebook/` up to `interface.notebook_backup_max_mb`
(100 MB) each. A larger file is listed by name and size in the backup's manifest and not copied: keep your own copy of
it. Restoring a backup never deletes such a file from the computer.

## Reference

| Setting | Default | Meaning |
|---|---|---|
| `interface.notebook` | `true` | the CodiCEBook kind exists (reading and editing; it runs nothing) |
| `interface.notebook_kernel` | `false` | cells run on this computer, only on the owner's click, per notebook he allowed |
| `interface.notebook_kernel_memory_mb` | `4096` | the kernel's memory limit |
| `interface.notebook_kernel_cell_minutes` | `120` | a cell running longer is interrupted (0: no limit) |
| `interface.notebook_kernel_idle_minutes` | `30` | an idle kernel closes by itself (24 h while it holds results not yet written) |
| `interface.notebook_kernel_budget` | `1` | notebooks holding a kernel at once |
| `interface.notebook_widgets` | `false` | ipywidgets (buttons, sliders, text, boxes) drawn in the page, with `notebook_kernel` |
| `interface.notebook_output_mb` | `1.0` | a larger output leaves the `.ipynb` and becomes an asset of the CodiCEBook |
| `interface.notebook_backup_max_mb` | `100` | files of `data/codicebook/` larger than this are listed in the backup, not copied |

Routes: `/api/artifacts/{id}/runtime/kernel...` ([ARTIFACTS](../ARTIFACTS.md) §4 "kernel"). Code:
`engine/tools/code/notebook_kernel.py`, `engine/tools/code/notebook_sandbox.py`,
`engine/assistant/artifacts/runtime/kernel.py`, `engine/assistant/artifacts/kinds/notebook.py`. Julia and R notebooks
are read and edited; running them is a later phase.
