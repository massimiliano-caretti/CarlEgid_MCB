"""
The R engine of the social-science agent: fixed R scripts (parameters in a JSON file, never pasted into the code),
a fixed seed, run with Rscript in the sandbox (network off), results written by R as JSON and read back here.

  REINERT_SCRIPT      IRaMuTeQ-like Reinert classification with rainette (quanteda): segments, dfm, descending
                      hierarchical classification, the chi2 of the terms of each class; with `double` a double
                      classification (rainette2) on two minimum segment sizes = the stability check
  FACTOMINER_SCRIPT   SPAD-like MCA / PCA / CA with FactoMineR + HCPC (Ward + k-means consolidation): eigenvalues,
                      coordinates, contributions, cos2, v-tests, classes and their description (catdes)
  user scripts        the model's / user's own R (lavaan, pwr, jmv...), saved in the outputs folder with set.seed()

Every script is also saved next to its results so the user can run it again in R / RStudio (reproducibility).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from engine.domains.humanities.social_science.runner import r_library_dirs, run_program, settings_of

REINERT_SCRIPT = r"""
# CarlEgid - Reinert classification (rainette). Parameters: the JSON file given as first argument.
suppressPackageStartupMessages({library(jsonlite); library(quanteda); library(rainette)})
args <- commandArgs(TRUE)
p <- fromJSON(args[1])
set.seed(p$seed)
corpus <- import_corpus_iramuteq(p$corpus, thematics = "remove")
seg <- split_segments(corpus, segment_size = p$segment_size)
tok <- tokens(seg, remove_punct = TRUE, remove_numbers = TRUE, remove_symbols = TRUE)
tok <- tokens_tolower(tok)
if (length(p$stopwords_language) && nzchar(p$stopwords_language)) {
  tok <- tokens_remove(tok, stopwords(p$stopwords_language))
}
tok <- tokens_select(tok, min_nchar = p$min_chars)
dtm <- dfm(tok)
dtm <- dfm_trim(dtm, min_docfreq = p$min_docfreq)
res <- rainette(dtm, k = p$k, min_segment_size = p$min_segment_size)
groups <- cutree(res, k = p$k)
out <- list(rainette_version = as.character(packageVersion("rainette")),
            quanteda_version = as.character(packageVersion("quanteda")),
            segments = ndoc(dtm), features = nfeat(dtm), k = p$k, groups = groups,
            segment_text = as.character(seg), docvars = as.list(docvars(dtm)))
stats <- rainette_stats(groups, dtm, n_terms = p$n_terms, measure = "chi2")
out$terms <- lapply(stats, function(t) as.data.frame(t))
if (isTRUE(p$double)) {
  # the first classification is `res` itself (same dfm, k and segment size): not computed twice
  res2 <- rainette(dtm, k = p$k, min_segment_size = p$second_min_segment_size)
  res_d <- rainette2(res, res2, max_k = p$k)
  double_groups <- cutree(res_d, k = p$k)
  out$double <- list(groups = double_groups, assigned = sum(!is.na(double_groups)))
}
write_json(out, args[2], auto_unbox = TRUE, digits = NA, na = "null")
cat("done\n")
"""

FACTOMINER_SCRIPT = r"""
# CarlEgid - exploratory analysis (FactoMineR). Parameters: the JSON file given as first argument.
suppressPackageStartupMessages({library(jsonlite); library(FactoMineR)})
args <- commandArgs(TRUE)
p <- fromJSON(args[1])
set.seed(p$seed)
d <- read.csv(p$data, sep = ";", stringsAsFactors = TRUE, na.strings = "", check.names = FALSE)
keep <- c(p$active, p$supplementary)
d <- d[, keep, drop = FALSE]
sup <- if (length(p$supplementary)) seq(length(p$active) + 1, length(keep)) else NULL
table_of <- function(m) { if (is.null(m)) return(NULL); m <- as.matrix(m); cbind(label = rownames(m), as.data.frame(m)) }
if (p$method == "MCA") {
  for (v in names(d)) d[[v]] <- as.factor(d[[v]])
  res <- MCA(d, ncp = p$dims, quali.sup = sup, graph = FALSE)
  vars <- list(coord = table_of(res$var$coord), contrib = table_of(res$var$contrib), cos2 = table_of(res$var$cos2),
               v_test = table_of(res$var$v.test))
  if (!is.null(sup)) vars$supplementary <- list(coord = table_of(res$quali.sup$coord), v_test = table_of(res$quali.sup$v.test))
} else {
  res <- PCA(d, ncp = p$dims, quanti.sup = sup, scale.unit = p$scale, graph = FALSE)
  vars <- list(coord = table_of(res$var$coord), contrib = table_of(res$var$contrib), cos2 = table_of(res$var$cos2))
}
out <- list(factominer_version = as.character(packageVersion("FactoMineR")), method = p$method,
            individuals = nrow(d), eig = table_of(res$eig), variables = vars)
if (isTRUE(p$classify)) {
  hc <- HCPC(res, nb.clust = if (p$k > 0) p$k else -1, consol = TRUE, graph = FALSE)
  out$classes <- as.integer(hc$data.clust$clust)
  out$k <- length(unique(out$classes))
  if (!is.null(hc$desc.var$category)) out$category_description <- lapply(hc$desc.var$category, table_of)
  if (!is.null(hc$desc.var$quanti)) out$quanti_description <- lapply(hc$desc.var$quanti, table_of)
}
write_json(out, args[2], auto_unbox = TRUE, digits = NA, na = "null")
cat("done\n")
"""

REINERT_PACKAGES = ("rainette", "quanteda", "jsonlite")
FACTOMINER_PACKAGES = ("FactoMineR", "jsonlite")


class REngineError(RuntimeError):
    pass


def rscript_path() -> str:
    from engine.core.platform.program_paths import which

    return str(which("Rscript") or shutil.which("Rscript") or "")


def seeded(script: str, seed: int) -> str:
    """A user's R script with the fixed seed first (unless it sets one itself)."""
    if "set.seed(" in script:
        return script
    return f"set.seed({int(seed)})  # CarlEgid: fixed seed (reproducible results)\n{script}"


async def run_script(context, script_path: Path, arguments: list[str], readable: list[Path], label: str) -> str:
    """Runs an R script with Rscript in the sandbox; its console output, or REngineError."""
    rscript = rscript_path()
    if not rscript:
        raise REngineError("R (Rscript) is not installed")
    run = await run_program(context, [rscript, "--vanilla", str(script_path), *arguments],
                            readable=[script_path, *readable, *r_library_dirs()], label=label)
    if run.timed_out:
        raise REngineError(f"R took longer than {settings_of(context).timeout_s} s (socialscience.timeout_s)")
    if run.code != 0:
        raise REngineError(f"R stopped with an error (exit {run.code}):\n{run.output.strip()[-3000:]}"
                           + (f"\n{run.note}" if run.note else ""))
    return run.output


async def run_fixed(context, script: str, parameters: dict, folder: Path, stem: str, readable: list[Path],
                    label: str) -> tuple[dict, Path]:
    """Writes the script + its parameters in `folder` (new names), runs it, returns (R's JSON, script path)."""
    from engine.tools.media.subtitles import unique_output

    script_path = unique_output(folder, stem, ".R")
    script_path.write_text(script.lstrip(), encoding="utf-8")
    params_path = script_path.with_name(script_path.stem + "_parameters.json")
    params_path.write_text(json.dumps(parameters, ensure_ascii=False, indent=1), encoding="utf-8")
    result_path = script_path.with_name(script_path.stem + "_results.json")
    await run_script(context, script_path, [str(params_path), str(result_path)], [params_path, *readable], label)
    try:
        return json.loads(result_path.read_text(encoding="utf-8")), script_path
    except (OSError, ValueError) as exc:
        raise REngineError(f"R did not write its results ({exc})") from exc
