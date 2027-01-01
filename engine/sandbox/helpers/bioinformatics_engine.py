"""
Helper run in the agent's Python environment (not in the engine): the library analyses of the Bioinformatics agent
(engine/domains/science/bioinformatics/tools/ bio_analysis). Biopython, scanpy, pyDESeq2, gseapy, biotite and matplotlib live
in the agent environment, so the engine runs this script in the task sandbox (network OFF, nothing of the user's
readable except the files named in the request and the local databases folder) with one JSON request and reads one
JSON answer back.

Request: {"operation": ..., "args": {...}, "outputs": folder for the files, "seed": int}
Answer (last stdout line): "CARLEGID_BIO_RESULT {json}" = {"ok", "result", "notes", "files", "versions", "error",
          "missing"}

Operations:
  pairwise_align    a / b sequences: global (Needleman-Wunsch) or local (Smith-Waterman), BLOSUM62 for proteins
  msa_convert       an alignment file to another format (clustal, stockholm, phylip, nexus, fasta)
  tree              a distance tree (NJ / UPGMA, identity distances) from an alignment: Newick + PNG
  tree_draw         a Newick tree drawn to PNG / SVG
  plasmid_map       a circular (or linear) map of a GenBank / EMBL / SnapGene file: PNG / SVG
  deseq2            bulk RNA-seq differential expression (pyDESeq2): results CSV, volcano and MA plots
  volcano           a volcano plot from a results table
  heatmap           a heatmap of a numeric table (row z-scores optional)
  enrichment        over-representation (gseapy enrich) or preranked GSEA on LOCAL .gmt gene sets only
  singlecell        scanpy: QC, normalisation, HVG, PCA, neighbours, Leiden, UMAP, markers; new .h5ad + plots
  structure_compare biotite: superposition of two structures on their CA atoms, RMSD
  survival_plot     Kaplan-Meier curves computed by the engine, drawn

Files are written only into "outputs" and never overwrite (a free name). Seeds are fixed and reported.

Usage:
    python bioinformatics_engine.py '<json request>'
"""

from __future__ import annotations

import json
import os
import re
import sys

MARKER = "CARLEGID_BIO_RESULT "


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


class Missing(Exception):
    """A library of the agent environment is not installed."""


def need(module: str):
    import importlib
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise Missing(module.split(".")[0]) from exc


def free_path(folder: str, stem: str, suffix: str) -> str:
    os.makedirs(folder, exist_ok=True)
    stem = re.sub(r"[^\w\-]+", "_", stem).strip("_")[:60] or "bio"
    candidate, number = os.path.join(folder, stem + suffix), 2
    while os.path.exists(candidate):
        candidate, number = os.path.join(folder, f"{stem}_{number}{suffix}"), number + 1
    return candidate


def version(name: str) -> str:
    try:
        from importlib.metadata import version as get
        return get(name)
    except Exception:
        return "unknown"


def figure_format(args: dict) -> str:
    fmt = str(args.get("format") or "png").lower()
    return fmt if fmt in ("png", "svg", "pdf") else "png"


def plt():
    matplotlib = need("matplotlib")
    matplotlib.use("Agg")
    import matplotlib.pyplot as pyplot
    return pyplot


# --------------------------------------------------------------------------- #
# Sequences, alignments, trees
# --------------------------------------------------------------------------- #

def pairwise_align(args: dict, outputs: str, seed: int):
    need("Bio")
    from Bio import Align
    from Bio.Align import substitution_matrices

    a, b = str(args["a"]).upper(), str(args["b"]).upper()
    protein = str(args.get("kind") or "").lower() == "protein" or bool(set(a + b) - set("ACGTUN-"))
    aligner = Align.PairwiseAligner()
    aligner.mode = "local" if str(args.get("mode")) == "local" else "global"
    if protein:
        aligner.substitution_matrix = substitution_matrices.load(str(args.get("matrix") or "BLOSUM62"))
        aligner.open_gap_score, aligner.extend_gap_score = float(args.get("gap_open", -10)), float(args.get("gap_extend", -0.5))
    else:
        aligner.match_score, aligner.mismatch_score = float(args.get("match", 2)), float(args.get("mismatch", -3))
        aligner.open_gap_score, aligner.extend_gap_score = float(args.get("gap_open", -5)), float(args.get("gap_extend", -2))
    alignment = aligner.align(a, b)[0]
    top, bottom = alignment[0], alignment[1]
    columns = len(top)
    identical = sum(1 for x, y in zip(top, bottom) if x == y and x != "-")
    gaps = sum(1 for x, y in zip(top, bottom) if x == "-" or y == "-")
    text = format(alignment)
    files = []
    if args.get("save"):
        path = free_path(outputs, args.get("filename") or "pairwise_alignment", ".txt")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        files.append(path)
    scoring = (f"{args.get('matrix') or 'BLOSUM62'}, gap open {aligner.open_gap_score}, extend {aligner.extend_gap_score}"
               if protein else f"match {aligner.match_score}, mismatch {aligner.mismatch_score}, gap open "
               f"{aligner.open_gap_score}, extend {aligner.extend_gap_score}")
    return {"mode": aligner.mode, "kind": "protein" if protein else "nucleotide", "score": alignment.score,
            "columns": columns, "identities": identical, "identity_percent": round(100.0 * identical / columns, 2),
            "gaps": gaps, "scoring": scoring, "alignment": text[:6000]}, files, ["Biopython PairwiseAligner"]


def msa_convert(args: dict, outputs: str, seed: int):
    need("Bio")
    from Bio import AlignIO

    source, fmt_in, fmt_out = args["path"], str(args["from"]), str(args.get("to") or "fasta")
    alignment = AlignIO.read(source, fmt_in)
    suffix = {"clustal": ".aln", "stockholm": ".sto", "phylip": ".phy", "phylip-relaxed": ".phy", "nexus": ".nex",
              "fasta": ".fasta"}.get(fmt_out, ".txt")
    if fmt_out == "nexus":
        for record in alignment:
            record.annotations["molecule_type"] = str(args.get("molecule_type") or "DNA")
    path = free_path(outputs, args.get("filename") or os.path.splitext(os.path.basename(source))[0], suffix)
    AlignIO.write(alignment, path, fmt_out)
    return {"sequences": len(alignment), "columns": alignment.get_alignment_length(), "written": fmt_out}, [path], []


def _draw_tree(tree, outputs: str, stem: str, args: dict) -> str:
    from Bio import Phylo
    pyplot = plt()
    leaves = max(1, len(tree.get_terminals()))
    figure = pyplot.figure(figsize=(9, min(40, 2 + 0.3 * leaves)))
    axes = figure.add_subplot(1, 1, 1)
    Phylo.draw(tree, do_show=False, axes=axes)
    axes.set_title(str(args.get("title") or stem))
    path = free_path(outputs, stem, "." + figure_format(args))
    figure.savefig(path, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    return path


def tree(args: dict, outputs: str, seed: int):
    need("Bio")
    from Bio import AlignIO, Phylo
    from Bio.Phylo.TreeConstruction import DistanceCalculator, DistanceTreeConstructor

    alignment = AlignIO.read(args["path"], str(args.get("format") or "fasta"))
    method = "upgma" if str(args.get("method")).lower() == "upgma" else "nj"
    model = str(args.get("model") or "identity")
    built = DistanceTreeConstructor(DistanceCalculator(model), method).build_tree(alignment)
    if args.get("outgroup"):
        built.root_with_outgroup(str(args["outgroup"]))
    stem = args.get("filename") or f"tree_{method}"
    newick = free_path(outputs, stem, ".nwk")
    Phylo.write(built, newick, "newick")
    picture = _draw_tree(built, outputs, stem, args)
    return {"method": method.upper(), "distance": model, "leaves": len(built.get_terminals()),
            "rooted": bool(args.get("outgroup")), "total_branch_length": round(built.total_branch_length(), 6)}, \
        [newick, picture], ["distance trees are hypotheses: no bootstrap support here (use IQ-TREE for ML + support)"]


def tree_draw(args: dict, outputs: str, seed: int):
    need("Bio")
    from Bio import Phylo
    built = Phylo.read(args["path"], "newick")
    picture = _draw_tree(built, outputs, args.get("filename") or os.path.splitext(os.path.basename(args["path"]))[0], args)
    return {"leaves": len(built.get_terminals())}, [picture], []


def plasmid_map(args: dict, outputs: str, seed: int):
    import math
    need("Bio")
    from Bio import SeqIO

    source = args["path"]
    kind = {".gb": "genbank", ".gbk": "genbank", ".genbank": "genbank", ".embl": "embl",
            ".dna": "snapgene"}.get(os.path.splitext(source)[1].lower(), "genbank")
    record = SeqIO.read(source, kind)
    length = len(record.seq)
    skip = {"source"}
    features = [f for f in record.features if f.type not in skip][:60]
    pyplot = plt()
    figure, axes = pyplot.subplots(figsize=(8, 8))
    axes.set_aspect("equal")
    axes.axis("off")
    palette = {"CDS": "#4C72B0", "gene": "#55A868", "promoter": "#C44E52", "terminator": "#8172B2",
               "rep_origin": "#CCB974", "primer_bind": "#64B5CD", "misc_feature": "#999999"}
    circle = pyplot.Circle((0, 0), 1.0, fill=False, linewidth=2)
    axes.add_patch(circle)
    from matplotlib.patches import Wedge
    for index, feature in enumerate(features):
        start, end = int(feature.location.start), int(feature.location.end)
        theta1 = 90 - 360.0 * end / length
        theta2 = 90 - 360.0 * start / length
        ring = 0.12 + 0.07 * (index % 3)
        axes.add_patch(Wedge((0, 0), 1.0 + ring, theta1, theta2, width=0.06,
                             color=palette.get(feature.type, "#777777")))
        label = (feature.qualifiers.get("label") or feature.qualifiers.get("gene") or feature.qualifiers.get("product")
                 or [feature.type])[0]
        middle = math.radians((theta1 + theta2) / 2)
        radius = 1.0 + ring + 0.15
        axes.text(radius * math.cos(middle), radius * math.sin(middle), str(label)[:24], ha="center", va="center",
                  fontsize=7)
    axes.text(0, 0, f"{record.name}\n{length:,} bp", ha="center", va="center", fontsize=12)
    axes.set_xlim(-1.7, 1.7)
    axes.set_ylim(-1.7, 1.7)
    path = free_path(outputs, args.get("filename") or f"{record.name}_map", "." + figure_format(args))
    figure.savefig(path, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    return {"name": record.name, "length": length, "features_drawn": len(features),
            "topology": record.annotations.get("topology", "unknown")}, [path], []


# --------------------------------------------------------------------------- #
# Expression
# --------------------------------------------------------------------------- #

def _table(path: str, index_col=0):
    pd = need("pandas")
    separator = "\t" if path.lower().endswith((".tsv", ".tab", ".txt")) else ","
    return pd.read_csv(path, sep=separator, index_col=index_col)


def _volcano(frame, lfc: str, padj: str, alpha: float, threshold: float, outputs: str, stem: str, args: dict) -> str:
    import numpy as np
    pyplot = plt()
    data = frame[[lfc, padj]].dropna()
    y = -np.log10(data[padj].clip(lower=1e-300))
    up = (data[padj] < alpha) & (data[lfc] >= threshold)
    down = (data[padj] < alpha) & (data[lfc] <= -threshold)
    figure, axes = pyplot.subplots(figsize=(7, 6))
    axes.scatter(data[lfc][~(up | down)], y[~(up | down)], s=6, c="#AAAAAA", label="not significant")
    axes.scatter(data[lfc][up], y[up], s=8, c="#C44E52", label=f"up ({int(up.sum())})")
    axes.scatter(data[lfc][down], y[down], s=8, c="#4C72B0", label=f"down ({int(down.sum())})")
    axes.axhline(-np.log10(alpha), linestyle="--", linewidth=0.8, c="k")
    for x in (threshold, -threshold):
        axes.axvline(x, linestyle="--", linewidth=0.8, c="k")
    axes.set_xlabel(lfc)
    axes.set_ylabel(f"-log10({padj})")
    axes.legend(frameon=False)
    path = free_path(outputs, stem, "." + figure_format(args))
    figure.savefig(path, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    return path


def deseq2(args: dict, outputs: str, seed: int):
    need("pydeseq2")
    need("pandas")
    from pydeseq2.dds import DeseqDataSet
    from pydeseq2.ds import DeseqStats

    counts = _table(args["counts"])
    metadata = _table(args["metadata"])
    samples = set(metadata.index)
    # Samples as columns (genes in rows): more metadata samples among the columns than among the rows. A metadata
    # sample without counts must not hide the orientation (it is only dropped).
    if args.get("genes_in_rows", True) and len(samples & set(counts.columns)) > len(samples & set(counts.index)):
        counts = counts.T
    counts = counts.loc[[s for s in metadata.index if s in counts.index]]
    if counts.empty:
        raise ValueError("no sample of the metadata is a column / row of the counts table")
    dropped = [str(s) for s in metadata.index if s not in counts.index]
    metadata = metadata.loc[counts.index]               # pyDESeq2 needs the same samples, in the same order
    if (counts.values < 0).any() or not (counts.values == counts.values.round()).all():
        raise ValueError("DESeq2 needs RAW integer counts (not TPM / FPKM / normalised values)")
    counts = counts.astype(int)
    keep = counts.sum(axis=0) >= int(args.get("min_total_count", 10))
    counts = counts.loc[:, keep]
    factor = str(args.get("factor") or "condition")
    contrast = args.get("contrast") or [factor] + sorted(metadata[factor].astype(str).unique().tolist())[::-1][:2]
    dds = DeseqDataSet(counts=counts, metadata=metadata, design=f"~{factor}", quiet=True)
    dds.deseq2()
    stats = DeseqStats(dds, contrast=[str(c) for c in contrast], alpha=float(args.get("alpha", 0.05)), quiet=True)
    stats.summary()
    results = stats.results_df.sort_values("padj")
    alpha = float(args.get("alpha", 0.05))
    threshold = float(args.get("lfc_threshold", 1.0))
    stem = args.get("filename") or f"deseq2_{contrast[1]}_vs_{contrast[2]}"
    table = free_path(outputs, stem, ".csv")
    results.to_csv(table)
    volcano = _volcano(results, "log2FoldChange", "padj", alpha, threshold, outputs, stem + "_volcano", args)
    significant = results[(results["padj"] < alpha)]
    top = significant.head(int(args.get("top", 20)))
    return {"samples": int(counts.shape[0]), "genes_tested": int(counts.shape[1]),
            "genes_filtered_low_counts": int((~keep).sum()), "design": f"~{factor}", "contrast": contrast,
            "alpha": alpha, "significant_padj": int(len(significant)),
            "up": int((significant["log2FoldChange"] > 0).sum()), "down": int((significant["log2FoldChange"] < 0).sum()),
            "top_genes": [{"gene": str(i), "log2FoldChange": round(float(r["log2FoldChange"]), 4),
                           "padj": float(r["padj"])} for i, r in top.iterrows()]}, [table, volcano], \
        ["padj = Benjamini-Hochberg (independent filtering on); log2 fold changes not shrunk"] + (
            [f"metadata samples without counts, left out: {', '.join(dropped[:20])}"] if dropped else [])


def volcano(args: dict, outputs: str, seed: int):
    frame = _table(args["path"])
    lfc = str(args.get("lfc_column") or "log2FoldChange")
    padj = str(args.get("padj_column") or "padj")
    path = _volcano(frame, lfc, padj, float(args.get("alpha", 0.05)), float(args.get("lfc_threshold", 1.0)), outputs,
                    args.get("filename") or "volcano", args)
    return {"rows": int(len(frame))}, [path], []


def heatmap(args: dict, outputs: str, seed: int):
    import numpy as np
    frame = _table(args["path"]).select_dtypes("number")
    if args.get("top"):
        frame = frame.loc[frame.var(axis=1).sort_values(ascending=False).index[:int(args["top"])]]
    values = frame.values.astype(float)
    if args.get("zscore", True):
        values = (values - values.mean(axis=1, keepdims=True)) / np.where(values.std(axis=1, keepdims=True) == 0, 1,
                                                                          values.std(axis=1, keepdims=True))
    pyplot = plt()
    figure, axes = pyplot.subplots(figsize=(min(16, 2 + 0.4 * frame.shape[1]), min(30, 2 + 0.2 * frame.shape[0])))
    image = axes.imshow(values, aspect="auto", cmap="RdBu_r")
    axes.set_xticks(range(frame.shape[1]), frame.columns, rotation=90, fontsize=7)
    if frame.shape[0] <= 80:
        axes.set_yticks(range(frame.shape[0]), frame.index, fontsize=6)
    figure.colorbar(image, ax=axes, label="row z-score" if args.get("zscore", True) else "value")
    path = free_path(outputs, args.get("filename") or "heatmap", "." + figure_format(args))
    figure.savefig(path, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    return {"rows": int(frame.shape[0]), "columns": int(frame.shape[1])}, [path], []


def enrichment(args: dict, outputs: str, seed: int):
    gp = need("gseapy")
    pd = need("pandas")
    gmts = [str(p) for p in (args.get("gene_sets") or [])]
    if not gmts or not all(os.path.isfile(p) and p.lower().endswith(".gmt") for p in gmts):
        raise ValueError("enrichment runs OFFLINE on local .gmt files only (give their paths): library names would "
                         "be fetched from Enrichr online")
    stem = args.get("filename") or "enrichment"
    if args.get("ranked"):
        ranked = _table(args["ranked"], index_col=None)
        ranked = ranked.iloc[:, :2]
        result = gp.prerank(rnk=ranked, gene_sets=gmts, outdir=None, seed=seed, no_plot=True, threads=1,
                            permutation_num=int(args.get("permutations", 1000)),
                            min_size=int(args.get("min_size", 15)), max_size=int(args.get("max_size", 500)))
        table = result.res2d
        method = f"preranked GSEA (gseapy prerank, {args.get('permutations', 1000)} permutations, seed {seed})"
    else:
        genes = [str(g) for g in args.get("genes") or []]
        if not genes:
            raise ValueError("give genes (a list) or ranked (a two-column table of gene and score)")
        background = args.get("background")
        result = gp.enrich(gene_list=genes, gene_sets=gmts, background=background, outdir=None, no_plot=True)
        table = result.results
        method = "over-representation (hypergeometric, gseapy enrich) on the local gene sets"
    path = free_path(outputs, stem, ".csv")
    pd.DataFrame(table).to_csv(path, index=False)
    columns = [c for c in table.columns if c.lower() in ("term", "adjusted p-value", "fdr q-val", "nes", "overlap",
                                                          "p-value", "nom p-val")]
    top = pd.DataFrame(table)[columns].head(15).to_dict("records")
    return {"method": method, "gene_sets": [os.path.basename(p) for p in gmts], "terms": int(len(table)),
            "top": top}, [path], ["gene-set library and version = the .gmt files named; adjusted p-values reported"]


def singlecell(args: dict, outputs: str, seed: int):
    sc = need("scanpy")
    np = need("numpy")
    source = args["path"]
    if os.path.isdir(source):
        adata = sc.read_10x_mtx(source)
    elif source.lower().endswith(".h5"):
        adata = sc.read_10x_h5(source)
    else:
        adata = sc.read_h5ad(source)
    adata.var_names_make_unique()
    cells_in, genes_in = adata.n_obs, adata.n_vars
    prefix = str(args.get("mito_prefix") or ("mt-" if any(n.startswith("mt-") for n in adata.var_names) else "MT-"))
    adata.var["mt"] = adata.var_names.str.startswith(prefix)
    sc.pp.calculate_qc_metrics(adata, qc_vars=["mt"], inplace=True, percent_top=None, log1p=False)
    min_genes, min_cells = int(args.get("min_genes", 200)), int(args.get("min_cells", 3))
    max_mito = float(args.get("max_mito_percent", 20))
    sc.pp.filter_cells(adata, min_genes=min_genes)
    sc.pp.filter_genes(adata, min_cells=min_cells)
    adata = adata[adata.obs["pct_counts_mt"] < max_mito].copy()
    adata.layers["counts"] = adata.X.copy()
    sc.pp.normalize_total(adata, target_sum=1e4)
    sc.pp.log1p(adata)
    n_hvg = int(args.get("n_top_genes", 2000))
    sc.pp.highly_variable_genes(adata, n_top_genes=min(n_hvg, adata.n_vars))
    sc.tl.pca(adata, n_comps=min(50, adata.n_obs - 1, adata.n_vars - 1), random_state=seed)
    sc.pp.neighbors(adata, n_neighbors=int(args.get("n_neighbors", 15)), random_state=seed)
    resolution = float(args.get("resolution", 1.0))
    clustering = "leiden"
    try:
        sc.tl.leiden(adata, resolution=resolution, random_state=seed, flavor="igraph", n_iterations=2,
                     directed=False)
    except Exception:
        sc.tl.louvain(adata, resolution=resolution, random_state=seed)
        clustering = "louvain"
    sc.tl.umap(adata, random_state=seed)
    sc.tl.rank_genes_groups(adata, clustering, method="wilcoxon")
    markers = sc.get.rank_genes_groups_df(adata, group=None)
    stem = args.get("filename") or "singlecell"
    files = []
    table = free_path(outputs, stem + "_markers", ".csv")
    markers.to_csv(table, index=False)
    files.append(table)
    pyplot = plt()
    sc.settings.autoshow = False
    figure = sc.pl.umap(adata, color=[clustering], show=False, return_fig=True)
    picture = free_path(outputs, stem + "_umap", ".png")
    figure.savefig(picture, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    files.append(picture)
    h5ad = free_path(outputs, stem + "_processed", ".h5ad")
    adata.write_h5ad(h5ad)
    files.append(h5ad)
    top = {str(g): markers[markers["group"] == g].head(5)["names"].tolist() for g in markers["group"].unique()}
    sizes = adata.obs[clustering].value_counts().sort_index()
    return {"cells_in": int(cells_in), "genes_in": int(genes_in), "cells_after_qc": int(adata.n_obs),
            "genes_after_qc": int(adata.n_vars), "qc": {"min_genes": min_genes, "min_cells": min_cells,
                                                        "max_mito_percent": max_mito, "mito_prefix": prefix},
            "clustering": clustering, "resolution": resolution, "clusters": {str(k): int(v) for k, v in sizes.items()},
            "top_markers": top, "median_genes_per_cell": float(np.median(adata.obs["n_genes_by_counts"])),
            "seed": seed}, files, \
        ["cell-type names are NOT computed: compare the markers with known marker lists and say they are hypotheses",
         "markers: Wilcoxon rank-sum, adjusted p-values (Benjamini-Hochberg) in the CSV"]


# --------------------------------------------------------------------------- #
# Structures, survival
# --------------------------------------------------------------------------- #

def _structure(path: str):
    need("biotite")
    import biotite.structure.io as strucio
    structure = strucio.load_structure(path)
    return structure[0] if hasattr(structure, "stack_depth") else structure


def structure_compare(args: dict, outputs: str, seed: int):
    need("biotite")
    import biotite.structure as struc
    import numpy as np

    fixed, mobile = _structure(args["path_a"]), _structure(args["path_b"])

    def ca(atoms, chain):
        mask = (atoms.atom_name == "CA") & struc.filter_amino_acids(atoms)
        if chain:
            mask &= atoms.chain_id == chain
        return atoms[mask]

    a, b = ca(fixed, args.get("chain_a")), ca(mobile, args.get("chain_b"))
    if len(a) == 0 or len(b) == 0:
        raise ValueError("no CA atoms of amino acids found (check the chains)")
    ids_a = {(r, i) for r, i in zip(a.res_id, a.res_name)}
    if len(a) != len(b):
        common = sorted(set(a.res_id) & set(b.res_id))
        a = a[np.isin(a.res_id, common)]
        b = b[np.isin(b.res_id, common)]
        pairing = f"matched by residue number ({len(common)} common residues)"
    else:
        pairing = "matched in order (same number of CA atoms)"
    if len(a) < 3 or len(a) != len(b):
        raise ValueError("too few matching residues to superimpose")
    fitted, _ = struc.superimpose(a, b)
    rmsd = float(struc.rmsd(a, fitted))
    return {"rmsd_angstrom": round(rmsd, 3), "atoms_used": int(len(a)), "pairing": pairing,
            "residues_a": len(ids_a)}, [], ["RMSD on CA atoms after optimal superposition (Kabsch, biotite)"]


def survival_plot(args: dict, outputs: str, seed: int):
    pyplot = plt()
    figure, axes = pyplot.subplots(figsize=(7, 5))
    for name, curve in (args.get("curves") or {}).items():
        xs, ys = [0.0], [1.0]
        for row in curve.get("table") or []:
            xs += [row["time"], row["time"]]
            ys += [ys[-1], row["survival"]]
        axes.step(xs, ys, where="post", label=f"{name} (n={curve.get('subjects')})")
    axes.set_ylim(0, 1.05)
    axes.set_xlabel(str(args.get("time_label") or "time"))
    axes.set_ylabel("survival probability")
    if args.get("p_value") is not None:
        axes.set_title(f"log-rank p = {float(args['p_value']):.3g}")
    axes.legend(frameon=False)
    path = free_path(outputs, args.get("filename") or "kaplan_meier", "." + figure_format(args))
    figure.savefig(path, bbox_inches="tight", dpi=150)
    pyplot.close(figure)
    return {"curves": len(args.get("curves") or {})}, [path], []


OPERATIONS = {"pairwise_align": pairwise_align, "msa_convert": msa_convert, "tree": tree, "tree_draw": tree_draw,
              "plasmid_map": plasmid_map, "deseq2": deseq2, "volcano": volcano, "heatmap": heatmap,
              "enrichment": enrichment, "singlecell": singlecell, "structure_compare": structure_compare,
              "survival_plot": survival_plot}
LIBRARIES = {"pairwise_align": ["biopython"], "msa_convert": ["biopython"], "tree": ["biopython", "matplotlib"],
             "tree_draw": ["biopython", "matplotlib"], "plasmid_map": ["biopython", "matplotlib"],
             "deseq2": ["pydeseq2", "pandas", "matplotlib"], "volcano": ["pandas", "matplotlib"],
             "heatmap": ["pandas", "matplotlib"], "enrichment": ["gseapy", "pandas"],
             "singlecell": ["scanpy", "anndata", "leidenalg", "matplotlib"], "structure_compare": ["biotite"],
             "survival_plot": ["matplotlib"]}


def main(raw: str) -> dict:
    request = json.loads(raw)
    operation = request.get("operation")
    if operation not in OPERATIONS:
        return {"ok": False, "error": f"unknown operation {operation!r}"}
    seed = int(request.get("seed") or 0)
    try:
        import random
        random.seed(seed)
        try:
            import numpy
            numpy.random.seed(seed)
        except ImportError:
            pass
        result, files, notes = OPERATIONS[operation](request.get("args") or {}, request["outputs"], seed)
    except Missing as exc:
        return {"ok": False, "missing": str(exc), "error": f"{exc} is not installed"}
    except (KeyError, ValueError, OSError, TypeError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    versions = {name: version(name) for name in LIBRARIES.get(operation, [])}
    return {"ok": True, "result": result, "files": files, "notes": notes, "versions": versions}


if __name__ == "__main__":
    try:
        reply(main(sys.argv[1]))
    except Exception as exc:                          # the engine always gets an answer line
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
