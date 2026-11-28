"""SPAD-like exploratory analysis: CA, MCA, PCA, Ward classification and the description of the classes."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.modules.deps import R_FACTOEXTRA, R_FACTOMINER, R_JSONLITE, RSCRIPT
from engine.domains.humanities.social_science.tools import SocialFactorAnalysisTool

MODULE = SocialModule(
    key="spad",
    label="SPAD-like exploratory analysis",
    summary=("correspondence analysis, multiple correspondence analysis, PCA, Ward classification on the factor "
             "scores and catdes-style description of the classes with test values (valeurs-test)"),
    programs={
        "SPAD": "partial: commercial GUI; the same methods (MCA, CA, PCA, classification, valeurs-test) computed "
                "here with NumPy and with FactoMineR, data exported for SPAD (CSV + dictionary)",
        "FactoMineR / factoextra": "transparent: R packages run headless (engine=r), with a fixed seed",
        "Orange": "partial: its analyses (PCA, clustering) computed here; the orange3 library is not used",
    },
    tools=(SocialFactorAnalysisTool,),
    triggers=(
        "SPAD", "analisi delle corrispondenze multiple", "multiple correspondence analysis",
        "analisi delle corrispondenze", "correspondence analysis",
        "analisi fattoriale esplorativa", "exploratory factor analysis",
        "analisi dei dati multidimensionale", "multidimensional data analysis", "FactoMineR", "factoextra", "HCPC",
        "valori-test", "valori test", "valore-test", "valeur-test", "valeurs-test", "v-test",
        "classificazione gerarchica ascendente", "hierarchical clustering on principal components",
        "piano fattoriale", "factor map", "modalità illustrative", "supplementary categories",
        "Orange data mining", "Benzécri", "Lebart",
    ),
    examples=(
        "fai un'ACM con le domande del questionario e una classificazione con i valori-test come in SPAD",
        "run a multiple correspondence analysis with age and sex as supplementary variables, then cluster",
    ),
    dependencies=(RSCRIPT, R_JSONLITE, R_FACTOMINER, R_FACTOEXTRA),
    file_formats=("SPAD exports and imports: CSV (semicolon) / Excel + variable dictionary (read / write)",
                  "factor maps SVG (write)", "classes of the individuals CSV (write)"),
    playbook="""### Module SPAD (exploratory analysis)
1. Choose the method from the data: categorical answers -> MCA (method=mca), numeric -> PCA, two categorical
   variables -> CA. Active variables build the axes; socio-demographic variables are usually supplementary.
2. Eigenvalues: report % of inertia (and Benzécri's corrected rates for MCA: raw MCA rates look low, that is normal).
   Interpret an axis from the categories with the highest contributions AND |v-test| >= 2 on it; name the axis by
   the opposition it shows, quoting the categories. Signs are arbitrary.
3. classify=true: Ward classes on the factor scores (the tree suggests k as HCPC does); describe every class with its
   over-represented categories (Cla/Mod, Mod/Cla, Global, v-test). Name the classes from that table only.
4. engine=both cross-checks NumPy against FactoMineR (eigenvalues must match); engine=r adds HCPC's k-means
   consolidation. Rare categories (< 5 %) distort an MCA: say so and suggest grouping them.""",
)
