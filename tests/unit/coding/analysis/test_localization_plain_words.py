"""
CA-1, the signals a request in plain words carries (engine/coding/analysis/localization/ranking.py; measured by
scripts/bench/localization_bench.py): a file the request says not to change is context, never the first place to
edit; the code reading a CONSTANT the request names is found (git grep, or a bounded read without git; a search cut
short adds nothing); a package named as a word brings its files; a file named with two words of the request is
found; without the repository index the words of the request match definitions as the index's own word match does.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from engine.coding.analysis.localization import ranking
from engine.coding.analysis.localization.ranking import ProjectFacts, rank_files


def project(root: Path, files: dict[str, str], git: bool = False) -> Path:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if git:
        subprocess.run(["git", "init", "-q", str(root)], check=True)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    return root


PRICING = {
    "pricing/settings.py": "CACHE_TTL_MINUTES = 5\n",
    "pricing/cache.py": "class TTLCache:\n    def get(self, key):\n        return None\n",
    "pricing/service.py": ("from pricing import settings\nfrom pricing.cache import TTLCache\n\n"
                           "class Service:\n    def __init__(self):\n"
                           "        self.cache = TTLCache(settings.CACHE_TTL_MINUTES)\n"),
    "pricing/report.py": "def report():\n    return ''\n",
}


def ranked(root: Path, request: str) -> list[str]:
    return [candidate.path for candidate in rank_files(root, request, ProjectFacts(root, None)).files]


def test_a_file_not_to_change_is_never_the_first_place(tmp_path):
    root = project(tmp_path, PRICING, git=True)
    request = ("The service calls the supplier every few seconds instead of caching for CACHE_TTL_MINUTES. "
               "Do not change pricing/settings.py: the deploy uses it.")
    files = rank_files(root, request, ProjectFacts(root, None)).files
    assert files[0].path == "pricing/service.py"                     # it reads the constant
    settings = next(c for c in files if c.path == "pricing/settings.py")
    assert settings.reasons[0] == ranking.PROTECTED_REASON
    # the same file named as the place to work is not protected
    assert ranked(root, "Fix pricing/settings.py: the TTL is wrong")[0] == "pricing/settings.py"


def test_constant_readers_with_and_without_git(tmp_path):
    with_git = project(tmp_path / "a", PRICING, git=True)
    without = project(tmp_path / "b", PRICING)
    for root in (with_git, without):
        found = ranking._constant_readers(root, ProjectFacts(root, None), "CACHE_TTL_MINUTES is ignored")
        assert [path for path, _, _ in found] == ["pricing/service.py"], root      # settings.py only defines it
    assert ranking._constant_readers(without, ProjectFacts(without, None), "no constant here") == []


def test_a_search_cut_short_adds_nothing(tmp_path, monkeypatch):
    root = project(tmp_path, PRICING)
    monkeypatch.setattr(ranking, "READER_MAX_FILES", 2)                  # too many files to read without git
    assert ranking._constant_readers(root, ProjectFacts(root, None), "CACHE_TTL_MINUTES") == []


def test_a_package_named_as_a_word(tmp_path):
    root = project(tmp_path, {"warehouse/stock.py": "def available(sku):\n    return 0\n",
                              "warehouse/__init__.py": "", "shop/cart.py": "def total():\n    return 0\n",
                              "src/app.py": "def main():\n    pass\n"})
    files = ranked(root, "La disponibilità è sbagliata: trova la causa senza cambiare l'API del pacchetto warehouse")
    assert files and all(path.startswith("warehouse/") for path in files)
    assert ranked(root, "the src folder is a mess") == []             # a generic folder name says nothing


def test_a_file_named_with_two_words(tmp_path):
    root = project(tmp_path, {"auth/ldap_client.py": "def bind():\n    pass\n", "auth/oidc.py": "def start():\n    pass\n",
                              "report.py": "def render():\n    pass\n"})
    assert ranked(root, "Add a retry when the ldap client times out")[0] == "auth/ldap_client.py"
    assert "report.py" not in ranked(root, "the monthly report is wrong")   # one word is not a file's name


def test_words_match_definitions_without_the_index(tmp_path):
    root = project(tmp_path, {"ledger/parsing.py": "def parse_date(text):\n    return text\n",
                              "ledger/totals.py": "def monthly_totals(rows):\n    return {}\n"})
    assert ranked(root, "the monthly_totals are fine but parse date is wrong")[:1] == ["ledger/totals.py"]
    assert ranked(root, "the parseDate of the bank rows swaps day and month")[0] == "ledger/parsing.py"
