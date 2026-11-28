"""
Result checks of scientific turns (engine/domains/framework/checks.py): each check fires on its pattern, stays silent on
ordinary code, is reported once per turn and only with the switch on; the reproducible notebook is a new file
(never an overwrite) with the turn's scripts and a versions cell.
"""

from __future__ import annotations

import json

from engine.domains.framework.checks import DomainTurn, notebook_json, write_notebook
from engine.domains.framework.playbooks import ASTRO, BIO, DATA


def observe(code, output="", domains=(DATA,), tool="run_python", turn=None):
    turn = turn or DomainTurn(list(domains), checks=True)
    key = "command" if tool == "run_shell" else "code"
    return turn.observe(tool, {key: code}, output, True), turn


ORDINARY = [
    "import pandas as pd\ndf = pd.read_csv('a.csv')\nprint(df.describe())\n",
    "from scipy import stats\nprint(stats.ttest_ind([1, 2, 3], [2, 3, 4]))\n",                       # one test
    "import numpy as np\nrng = np.random.default_rng(42)\nprint(rng.normal(size=3))\n",
    "from sklearn.model_selection import train_test_split\nfrom sklearn.preprocessing import StandardScaler\n"
    "X_tr, X_te, y_tr, y_te = train_test_split(X, y, random_state=0)\nscaler = StandardScaler().fit(X_tr)\n",
    "from sklearn.pipeline import make_pipeline\nfrom sklearn.preprocessing import StandardScaler\n"
    "from sklearn.linear_model import LogisticRegression\nfrom sklearn.model_selection import KFold, cross_val_score\n"
    "print(cross_val_score(make_pipeline(StandardScaler(), LogisticRegression()), X, y, cv=KFold(5)))\n",
    "def broken(:\n",                                                                                    # no parse: silent
    "import matplotlib.pyplot as plt\nimport matplotlib\nprint(matplotlib.__version__)\nplt.savefig('outputs/a.png')\n",
]


def test_ordinary_code_raises_no_alarm():
    for code in ORDINARY:
        note, _ = observe(code, "ok")
        assert note == "", code


def test_tests_in_a_loop_without_correction():
    code = ("from scipy.stats import mannwhitneyu\n"
            "pvals = [mannwhitneyu(a[g], b[g]).pvalue for g in genes]\nprint(pvals)\n")
    note, turn = observe(code, "", (BIO,))
    assert "multiple-testing correction" in note
    corrected = code + "from statsmodels.stats.multitest import multipletests\nprint(multipletests(pvals, method='fdr_bh'))\n"
    assert observe(corrected, "", (BIO,))[0] == ""
    # reported once per turn
    assert turn.observe("run_python", {"code": code}, "", True) == ""


def test_unseeded_stochastic_code_and_global_seed():
    note, _ = observe("from sklearn.ensemble import RandomForestClassifier\nm = RandomForestClassifier()\nm.fit(X, y)\n")
    assert "random seed" in note and "RandomForestClassifier" in note
    assert observe("from sklearn.ensemble import RandomForestClassifier\n"
                   "m = RandomForestClassifier(random_state=1)\n")[0] == ""
    assert observe("import numpy as np\nnp.random.seed(0)\nx = np.random.rand(3)\n")[0] == ""
    assert "np.random.rand" in observe("import numpy as np\nx = np.random.rand(3)\n")[0]
    assert observe("from sklearn.model_selection import KFold\ncv = KFold(5)\n")[0] == ""        # no shuffle
    assert "KFold" in observe("from sklearn.model_selection import KFold\ncv = KFold(5, shuffle=True)\n")[0]


def test_fit_before_split_is_leakage():
    code = ("from sklearn.preprocessing import StandardScaler\nfrom sklearn.model_selection import train_test_split\n"
            "scaler = StandardScaler()\nXs = scaler.fit_transform(X)\n"
            "X_tr, X_te, y_tr, y_te = train_test_split(Xs, y, random_state=0)\n")
    note, _ = observe(code)
    assert "leak" in note and "StandardScaler" in note
    inline = ("from sklearn.decomposition import PCA\nfrom sklearn.model_selection import train_test_split\n"
              "Z = PCA(2).fit_transform(X)\na, b, c, d = train_test_split(Z, y, random_state=0)\n")
    assert "PCA" in observe(inline)[0]


def test_astro_numbers_without_units():
    code = "d = 1.0 / 0.002\nprint('distance:', d)\n"
    note, _ = observe(code, "distance: 500.0\n", (ASTRO,))
    assert "without units" in note and "distance: 500.0" in note
    assert observe(code, "distance: 500.0 pc\n", (ASTRO,))[0] == ""                   # unit printed
    with_units = "import astropy.units as u\nd = (1 / 0.002) * u.pc\nprint('distance:', d.value)\n"
    assert observe(with_units, "distance: 500.0\n", (ASTRO,))[0] == ""                # astropy.units in use
    assert observe(code, "distance: 500.0\n", (DATA,))[0] == ""                       # astrophysics turns only


def test_result_without_versions_and_shell_programs():
    note, turn = observe("import pandas as pd\ndf = pd.DataFrame()\ndf.to_csv('outputs/r.csv')\n")
    assert "versions" in note
    note, _ = observe("samtools sort -o outputs/s.bam in.bam", tool="run_shell", domains=(BIO,))
    assert "versions" in note
    turn = DomainTurn([BIO], checks=True)
    assert turn.observe("run_shell", {"command": "samtools --version"}, "samtools 1.21", True) == ""
    assert turn.observe("run_shell", {"command": "samtools sort -o outputs/s.bam in.bam"}, "", True) == ""
    assert observe("ls -la outputs", tool="run_shell", domains=(BIO,))[0] == ""


def test_switch_off_records_scripts_but_says_nothing():
    turn = DomainTurn([DATA], checks=False)
    code = "from sklearn.ensemble import RandomForestClassifier\nRandomForestClassifier().fit(X, y)\n"
    assert turn.observe("run_python", {"code": code}, "", True) == ""
    assert turn.observe("python_session", {"code": "print(1)"}, "1", True) == ""
    assert turn.observe("run_python", {"code": "boom"}, "ERROR", False) == ""        # failed: not recorded
    assert turn.observe("read_file", {"path": "x"}, "", True) == ""
    assert [s["code"] for s in turn.scripts] == [code, "print(1)"]


def test_notebook_is_new_and_valid(tmp_path):
    turn = DomainTurn([BIO], notebook=True)
    turn.observe("run_python", {"code": "import numpy as np\nfrom sklearn import svm\nprint(np.ones(2))"}, "", True)
    turn.observe("run_shell", {"command": "samtools flagstat in.bam"}, "", True)
    existing = tmp_path / "reproducible_analysis.ipynb"
    existing.write_text("user's own notebook", encoding="utf-8")
    path = write_notebook(tmp_path, turn, "DESeq2 analysis, reproducible notebook please")
    assert path.name == "reproducible_analysis-2.ipynb"
    assert existing.read_text(encoding="utf-8") == "user's own notebook"                  # never overwritten
    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["nbformat"] == 4 and document["nbformat_minor"] == 5
    sources = ["".join(cell["source"]) for cell in document["cells"]]   # nbformat may split the lines
    assert "DESeq2 analysis" in sources[0]
    assert sources[1].startswith("import numpy") and sources[2] == "%%bash\nsamtools flagstat in.bam"
    assert "importlib.metadata.version('numpy')" in sources[3] and "'scikit-learn'" in sources[3]
    assert "samtools --version" in sources[4]
    assert len({cell["id"] for cell in document["cells"]}) == len(document["cells"])
    assert write_notebook(tmp_path, DomainTurn([BIO]), "x") is None                     # no scripts: no file


def test_notebook_json_without_imports_has_only_the_python_version():
    turn = DomainTurn([DATA])
    turn.observe("run_python", {"code": "print(1 + 1)"}, "2", True)
    cells = notebook_json(turn, "")["cells"]
    assert len(cells) == 3 and "platform.python_version()" in cells[-1]["source"]
