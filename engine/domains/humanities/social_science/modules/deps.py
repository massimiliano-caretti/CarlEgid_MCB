"""
The free programs and libraries of the social-science modules (declared once, shared by the modules that use them;
the agent's declaration lists each key once). CarlEgid never installs them: the user does, after being asked.
"""

from __future__ import annotations

from engine.domains.framework.spec import PROGRAM, PYTHON, R_PACKAGE, Dependency

R_INSTALL = {"linux": "sudo apt install r-base", "windows": "winget install RProject.R",
             "macos": "brew install --cask r"}
PIP_AGENT = "pip install {name}   (in the agent's Python environment, agent.python_executable)"


def r_package(key: str, package: str, purpose: str, licence: str, url: str = "") -> Dependency:
    return Dependency(key, f"R package {package}", R_PACKAGE, package, purpose, licence,
                      {"any": f"Rscript -e \"install.packages('{package}', repos = 'https://cloud.r-project.org')\""},
                      url=url or f"https://cran.r-project.org/package={package}")


RSCRIPT = Dependency("rscript", "R (Rscript)", PROGRAM, "Rscript", "the R engine of the analyses (rainette, "
                     "FactoMineR, lavaan, pwr...)", "GPL-2.0 / GPL-3.0", R_INSTALL, url="https://www.r-project.org")
R_JSONLITE = r_package("r_jsonlite", "jsonlite", "R results handed back to CarlEgid as JSON", "MIT")
R_RAINETTE = r_package("r_rainette", "rainette", "Reinert classification (IRaMuTeQ / ALCESTE method)", "GPL-3.0",
                       "https://juba.github.io/rainette/")
R_QUANTEDA = r_package("r_quanteda", "quanteda", "corpus, tokens and document-term matrices for rainette",
                       "GPL-3.0", "https://quanteda.io")
R_FACTOMINER = r_package("r_factominer", "FactoMineR", "MCA / PCA / CA and HCPC (the R counterpart of SPAD)",
                         "GPL-2.0+", "http://factominer.free.fr")
R_FACTOEXTRA = r_package("r_factoextra", "factoextra", "publication-quality factor maps in R scripts", "GPL-2.0")
R_XPLORTEXT = r_package("r_xplortext", "Xplortext", "textual correspondence analysis (Lebart / Bécue's textometry)",
                        "GPL-2.0+")
R_HAVEN = r_package("r_haven", "haven", "SPSS / Stata / SAS files in R scripts (labels kept)", "MIT")
R_LAVAAN = r_package("r_lavaan", "lavaan", "structural equation models, CFA, path models", "GPL-2.0+",
                     "https://lavaan.ugent.be")
R_PWR = r_package("r_pwr", "pwr", "power and sample size (the G*Power computations)", "GPL-3.0+")
R_JMV = r_package("r_jmv", "jmv", "jamovi's analyses run headless from R", "GPL-2.0+", "https://www.jamovi.org/jmv/")
R_SURVEY = r_package("r_survey", "survey", "complex survey designs: weights, strata, clusters, design-based errors",
                     "GPL-2.0 / GPL-3.0", "https://r-survey.r-forge.r-project.org/survey/")
R_IRR = r_package("r_irr", "irr", "inter-rater agreement: Cohen's / Fleiss' kappa, weighted kappa, ICC", "GPL-2.0+")
R_LME4 = r_package("r_lme4", "lme4", "multilevel (mixed-effects) models; nlme, shipped with R, does the linear ones",
                   "GPL-2.0+")
PSPP_INSTALL = {"linux": "sudo apt install pspp", "macos": "brew install pspp",
                "windows": "download the installer from https://caeis.etech.fh-augsburg.de/downloads/windows/ "
                           "(the GNU PSPP Windows builds)"}
PSPP = Dependency("pspp", "GNU PSPP", PROGRAM, "pspp", "runs SPSS syntax headless (pspp file.sps -o out.txt)",
                  "GPL-3.0+", PSPP_INSTALL, url="https://www.gnu.org/software/pspp/")
PSPP_OUTPUT = Dependency("pspp_output", "pspp-output (GNU PSPP)", PROGRAM, "pspp-output",
                         "SPSS viewer files (.spv) converted to text", "GPL-3.0+", PSPP_INSTALL,
                         url="https://www.gnu.org/software/pspp/")
PYREADSTAT = Dependency("pyreadstat", "pyreadstat", PYTHON, "pyreadstat", "writes SPSS .sav / .por and Stata .dta "
                        "with labels (reading has a pure-Python fallback)", "Apache-2.0",
                        {"any": PIP_AGENT.format(name="pyreadstat")}, url="https://github.com/Roche/pyreadstat")
PANDAS = Dependency("pandas", "pandas", PYTHON, "pandas", "Excel / ODS / Stata / SAS tables", "BSD-3-Clause",
                    {"any": PIP_AGENT.format(name="pandas")}, url="https://pandas.pydata.org")
OPENPYXL = Dependency("openpyxl", "openpyxl", PYTHON, "openpyxl", "Excel .xlsx tables (pandas)", "MIT",
                      {"any": PIP_AGENT.format(name="openpyxl")}, url="https://openpyxl.readthedocs.io")
ODFPY = Dependency("odfpy", "odfpy", PYTHON, "odf", "LibreOffice .ods tables (pandas)", "Apache-2.0 / GPL-2.0+",
                   {"any": PIP_AGENT.format(name="odfpy")}, url="https://github.com/eea/odfpy")
PYREADR = Dependency("pyreadr", "pyreadr", PYTHON, "pyreadr", "R .rds / .RData data frames", "AGPL-3.0",
                     {"any": PIP_AGENT.format(name="pyreadr")}, url="https://github.com/ofajardo/pyreadr")
NETWORKX = Dependency("networkx", "NetworkX", PYTHON, "networkx", "communities and layouts of large networks in "
                      "run_python (CarlEgid's own metrics need nothing)", "BSD-3-Clause",
                      {"any": PIP_AGENT.format(name="networkx")}, url="https://networkx.org")
