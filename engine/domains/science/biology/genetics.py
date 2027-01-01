"""
Classical and population genetics, computed exactly:

  cross             Mendelian cross of two genotypes ("AaBb x Aabb"): gametes by independent assortment, offspring
                    genotype and phenotype ratios as exact fractions (complete or incomplete dominance)
  chi_square        goodness of fit of observed counts to expected ratios (Pearson chi-square, p-value)
  hardy_weinberg    allele frequencies from genotype counts, expected counts, chi-square test (1 df) and the exact
                    test of Wigginton, Cutler & Abecasis (2005)
  map_distance      recombination frequency -> map distance (Haldane, Kosambi) in cM
  drift             Wright-Fisher drift: binomial sampling of 2N gene copies per generation (seeded: reproducible)
  selection         deterministic allele-frequency change under genotype fitnesses wAA, wAa, waa
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from fractions import Fraction

import numpy as np

from engine.domains.science.biology.numeric import BiologyError, Report, Series, chi2_sf

MAX_GENES = 6


def parse_genotype(text: str) -> list[tuple[str, str]]:
    """"AaBb" -> [("A", "a"), ("B", "b")]; spaces, "/" and ";" are allowed between the genes."""
    letters = re.sub(r"[\s/;,]", "", str(text or ""))
    if not letters or len(letters) % 2 or not letters.isalpha():
        raise BiologyError(f"genotype {text!r}: two letters per gene, e.g. AaBb")
    genes = [(letters[i], letters[i + 1]) for i in range(0, len(letters), 2)]
    for a, b in genes:
        if a.lower() != b.lower():
            raise BiologyError(f"genotype {text!r}: the two alleles of a gene use the same letter (Aa, BB, cc)")
    if len(genes) > MAX_GENES:
        raise BiologyError(f"at most {MAX_GENES} genes")
    return genes


def _pair(a: str, b: str) -> str:
    return "".join(sorted((a, b), key=lambda c: (c.islower(), c)))


def cross(parent1: str, parent2: str, dominance: str = "complete") -> Report:
    genes1, genes2 = parse_genotype(parent1), parse_genotype(parent2)
    if [a.lower() for a, _ in genes1] != [a.lower() for a, _ in genes2]:
        raise BiologyError("the two parents must have the same genes in the same order")
    per_gene_genotypes, per_gene_phenotypes = [], []
    for (a1, b1), (a2, b2) in zip(genes1, genes2):
        genotypes = Counter(_pair(x, y) for x in (a1, b1) for y in (a2, b2))
        per_gene_genotypes.append({g: Fraction(c, 4) for g, c in genotypes.items()})
        phenotypes: Counter = Counter()
        for genotype, count in genotypes.items():
            if dominance == "incomplete" or dominance == "codominant":
                label = genotype
            else:
                label = genotype[0].upper() + "_" if any(c.isupper() for c in genotype) else genotype
            phenotypes[label] += Fraction(count, 4)
        per_gene_phenotypes.append(phenotypes)

    def combine(parts):
        combined = {}
        for combo in itertools.product(*(list(p.items()) for p in parts)):
            label = "".join(name for name, _ in combo)
            combined[label] = combined.get(label, Fraction(0)) + math.prod((f for _, f in combo), start=Fraction(1))
        return dict(sorted(combined.items(), key=lambda item: (-item[1], item[0])))

    genotypes, phenotypes = combine(per_gene_genotypes), combine(per_gene_phenotypes)
    report = Report()
    gametes = sorted({"".join(c) for c in itertools.product(*genes1)})
    report.lines.append(f"Cross {parent1} x {parent2} ({dominance} dominance, independent assortment, no linkage):")
    report.lines.append(f"gametes of {parent1}: {', '.join(gametes)}")
    report.lines.append("Genotypes: " + ", ".join(f"{g} {f}" for g, f in genotypes.items()))
    report.lines.append("Phenotypes: " + ", ".join(f"{p} {f}" for p, f in phenotypes.items()))
    smallest = min(phenotypes.values())
    ratio = ":".join(str(int(f / smallest)) if (f / smallest).denominator == 1 else str(f / smallest)
                     for f in phenotypes.values())
    report.lines.append(f"Phenotypic ratio {ratio}" + (" (A_ = at least one dominant allele)"
                                                        if dominance == "complete" else ""))
    report.rows = [{"kind": "genotype", "class": g, "fraction": str(f), "probability": float(f)}
                   for g, f in genotypes.items()]
    report.rows += [{"kind": "phenotype", "class": p, "fraction": str(f), "probability": float(f)}
                    for p, f in phenotypes.items()]
    return report


def parse_ratio(text) -> list[float]:
    if isinstance(text, (list, tuple)):
        return [float(v) for v in text]
    return [float(Fraction(part)) for part in re.split(r"[:,\s]+", str(text).strip()) if part]


def chi_square(observed, expected_ratio, labels: list[str] | None = None, estimated_params: int = 0) -> Report:
    observed = [float(v) for v in observed]
    ratio = parse_ratio(expected_ratio)
    if len(observed) != len(ratio):
        raise BiologyError(f"{len(observed)} observed classes but {len(ratio)} terms in the expected ratio")
    if any(v < 0 for v in observed) or sum(ratio) <= 0:
        raise BiologyError("counts cannot be negative and the ratio must be positive")
    total = sum(observed)
    expected = [total * r / sum(ratio) for r in ratio]
    if any(e == 0 for e in expected):
        raise BiologyError("an expected class has zero count: remove it from the ratio")
    terms = [(o - e) ** 2 / e for o, e in zip(observed, expected)]
    statistic = sum(terms)
    df = len(observed) - 1 - int(estimated_params)
    p = chi2_sf(statistic, df)
    labels = labels or [f"class {i + 1}" for i in range(len(observed))]
    report = Report(rows=[{"class": lab, "observed": o, "expected": e, "contribution": t}
                          for lab, o, e, t in zip(labels, observed, expected, terms)])
    report.lines.append(f"Chi-square goodness of fit to {':'.join(f'{r:g}' for r in ratio)} (n = {total:g}): "
                        f"X² = {statistic:.4f}, df = {df}, p = {p:.4g}")
    report.lines.append("  " + "; ".join(f"{lab}: observed {o:g}, expected {e:.2f}"
                                         for lab, o, e in zip(labels, observed, expected)))
    report.lines.append("  p >= 0.05: the data are consistent with the expected ratio (not proven); p < 0.05: they "
                        "deviate from it." if p >= 0.05 else "  p < 0.05: the data deviate from the expected ratio.")
    if min(expected) < 5:
        report.lines.append("  WARNING: an expected count is below 5: the chi-square approximation is poor (pool "
                            "classes or use an exact test).")
    return report


def hwe_exact_p(hets: int, hom1: int, hom2: int) -> float:
    """Exact Hardy-Weinberg test (Wigginton et al. 2005), two-sided p-value."""
    homc, homr = max(hom1, hom2), min(hom1, hom2)
    rare = 2 * homr + hets
    genotypes = hets + homc + homr
    if genotypes == 0:
        raise BiologyError("no genotypes counted")
    if rare == 0:
        return 1.0
    probs = [0.0] * (rare + 1)
    mid = rare * (2 * genotypes - rare) // (2 * genotypes)
    if (rare & 1) ^ (mid & 1):
        mid += 1
    cur_het, cur_homr = mid, (rare - mid) // 2
    cur_homc = genotypes - cur_het - cur_homr
    probs[mid] = 1.0
    total = 1.0
    while cur_het > 1:
        probs[cur_het - 2] = probs[cur_het] * cur_het * (cur_het - 1) / (4.0 * (cur_homr + 1) * (cur_homc + 1))
        total += probs[cur_het - 2]
        cur_het, cur_homr, cur_homc = cur_het - 2, cur_homr + 1, cur_homc + 1
    cur_het, cur_homr = mid, (rare - mid) // 2
    cur_homc = genotypes - cur_het - cur_homr
    while cur_het <= rare - 2:
        probs[cur_het + 2] = probs[cur_het] * 4.0 * cur_homr * cur_homc / ((cur_het + 2.0) * (cur_het + 1.0))
        total += probs[cur_het + 2]
        cur_het, cur_homr, cur_homc = cur_het + 2, cur_homr - 1, cur_homc - 1
    observed = probs[hets] / total
    return min(1.0, sum(p / total for p in probs if p / total <= observed * (1 + 1e-9)))


def hardy_weinberg(aa_dominant: int, heterozygous: int, aa_recessive: int) -> Report:
    counts = [int(aa_dominant), int(heterozygous), int(aa_recessive)]
    if any(c < 0 for c in counts) or sum(counts) == 0:
        raise BiologyError("give non-negative genotype counts AA, Aa, aa")
    n = sum(counts)
    p = (2 * counts[0] + counts[1]) / (2 * n)
    q = 1 - p
    expected = [p * p * n, 2 * p * q * n, q * q * n]
    report = Report(rows=[{"genotype": g, "observed": o, "expected": e}
                          for g, o, e in zip(("AA", "Aa", "aa"), counts, expected)])
    report.lines.append(f"n = {n} individuals; allele frequencies p(A) = {p:.4f}, q(a) = {q:.4f}")
    report.lines.append("expected under Hardy-Weinberg: " + ", ".join(
        f"{g} {e:.2f}" for g, e in zip(("AA", "Aa", "aa"), expected)))
    report.lines.append(f"observed heterozygosity {counts[1] / n:.4f}, expected 2pq = {2 * p * q:.4f}; inbreeding "
                        f"coefficient F = {1 - (counts[1] / n) / (2 * p * q):.4f}" if p * q > 0 else
                        "monomorphic locus: no test")
    if p * q > 0:
        statistic = sum((o - e) ** 2 / e for o, e in zip(counts, expected) if e > 0)
        report.lines.append(f"chi-square test (1 df): X² = {statistic:.4f}, p = {chi2_sf(statistic, 1):.4g}")
        report.lines.append(f"exact test (Wigginton 2005): p = {hwe_exact_p(counts[1], counts[0], counts[2]):.4g}"
                            " (preferred for small samples or rare alleles)")
    return report


def map_distance(recombination: float | None = None, recombinants: int | None = None,
                 total: int | None = None) -> Report:
    if recombination is None:
        if not total:
            raise BiologyError("give the recombination frequency, or recombinants and total offspring")
        recombination = float(recombinants or 0) / float(total)
    r = float(recombination)
    if not 0 <= r <= 0.5:
        raise BiologyError("a recombination frequency is between 0 and 0.5")
    report = Report()
    report.lines.append(f"recombination frequency r = {r:.4f} -> {100 * r:.2f} cM if taken directly (valid only for "
                        "short distances)")
    if r >= 0.5:
        report.lines.append("r = 0.5: the loci assort independently (unlinked or far apart on the chromosome).")
        return report
    haldane = -50.0 * math.log(1 - 2 * r)
    kosambi = 25.0 * math.log((1 + 2 * r) / (1 - 2 * r))
    report.lines.append(f"Haldane map function (no interference): d = {haldane:.3f} cM")
    report.lines.append(f"Kosambi map function (with interference): d = {kosambi:.3f} cM")
    return report


def drift(population: int, p0: float, generations: int, replicates: int = 10, seed: int = 1) -> Report:
    if population < 1 or not 0 <= p0 <= 1 or generations < 1:
        raise BiologyError("N >= 1, 0 <= p0 <= 1 and at least one generation")
    if replicates * generations > 5_000_000:
        raise BiologyError("too many replicates x generations: reduce them")
    rng = np.random.default_rng(int(seed))
    copies = 2 * int(population)
    freq = np.full(int(replicates), float(p0))
    history = [freq.copy()]
    for _ in range(int(generations)):
        freq = rng.binomial(copies, freq) / copies
        history.append(freq.copy())
    history = np.asarray(history)
    fixed, lost = int((freq == 1).sum()), int((freq == 0).sum())
    report = Report(x_label="generation", y_label="frequency of A", title="Wright-Fisher genetic drift")
    report.lines.append(f"Wright-Fisher model, N = {population} (2N = {copies} gene copies), p0 = {p0}, "
                        f"{generations} generations, {replicates} replicate populations, random seed {seed} "
                        "(rerun with the same seed to reproduce it).")
    report.lines.append(f"after {generations} generations: fixed {fixed}, lost {lost}, still polymorphic "
                        f"{replicates - fixed - lost}; mean p = {freq.mean():.4f}, variance {freq.var():.4g}")
    expected_h = 2 * p0 * (1 - p0) * (1 - 1 / copies) ** generations
    report.lines.append(f"theory: expected heterozygosity H_t = H_0 (1 - 1/2N)^t = {expected_h:.4f}; the probability "
                        f"of eventual fixation of A equals p0 = {p0}")
    generations_axis = list(range(int(generations) + 1))
    for index in range(min(int(replicates), 20)):
        report.series.append(Series(f"population {index + 1}", generations_axis, history[:, index].tolist()))
    report.rows = [{"generation": g, **{f"pop{i + 1}": float(history[g, i]) for i in range(int(replicates))}}
                   for g in generations_axis]
    return report


def selection(p0: float, w_aa: float, w_ab: float, w_bb: float, generations: int) -> Report:
    if not 0 <= p0 <= 1 or min(w_aa, w_ab, w_bb) < 0 or generations < 1:
        raise BiologyError("0 <= p0 <= 1, fitnesses >= 0, at least one generation")
    p, values = float(p0), [float(p0)]
    for _ in range(int(generations)):
        q = 1 - p
        mean = p * p * w_aa + 2 * p * q * w_ab + q * q * w_bb
        if mean <= 0:
            raise BiologyError("mean fitness reached zero")
        p = (p * p * w_aa + p * q * w_ab) / mean
        values.append(p)
    report = Report(x_label="generation", y_label="frequency of A", title="Selection")
    report.lines.append(f"Deterministic selection (infinite population, random mating): wAA = {w_aa}, wAa = {w_ab}, "
                        f"waa = {w_bb}; p goes from {p0} to {values[-1]:.4f} in {generations} generations.")
    # interior equilibrium p* = t / (s + t) with s = 1 - wAA/wAa, t = 1 - waa/wAa, written without dividing by wAa
    # (wAa = 0, a lethal heterozygote, is a valid underdominance case)
    if w_ab > max(w_aa, w_bb) or w_ab < min(w_aa, w_bb):
        equilibrium = (w_ab - w_bb) / (2 * w_ab - w_aa - w_bb)
        if w_ab > max(w_aa, w_bb):
            report.lines.append(f"heterozygote advantage: stable equilibrium p* = t / (s + t) = {equilibrium:.4f}")
        else:
            report.lines.append(f"underdominance: UNSTABLE equilibrium at p* = {equilibrium:.4f}")
    report.series.append(Series("p(A)", list(range(int(generations) + 1)), values))
    report.rows = [{"generation": g, "p": v} for g, v in enumerate(values)]
    return report
