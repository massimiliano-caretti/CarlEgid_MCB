"""
Cloning computations, pure Python (the numbers are computed here, never by the model):

  restriction_map     sites of the chosen enzymes (built-in table of common Type II and Type IIS enzymes, IUPAC
                      sites, both strands, circular wrap), cut positions and overhangs
  digest              fragments of a single / multiple digest (linear or circular), sorted by size
  pcr                 in-silico PCR: primer binding sites on both strands (mismatches allowed away from the 3' end),
                      products with their sizes and sequences (5' tails included)
  design_primers      a primer pair around a target: primer3 (primer3_core) when the caller found it installed, else
                      the built-in design (length, GC, nearest-neighbour Tm window, GC clamp, runs, self-complementarity,
                      Tm difference, product size) — the result says which one was used
  gibson              Gibson / HiFi assembly: primers with overlaps split over both fragments, overlap Tm, the
                      assembled sequence, overlaps checked for uniqueness
  golden_gate         Golden Gate (BsaI / BsmBI / BbsI / SapI...): internal sites to domesticate, overhangs from the
                      junctions checked (unique, not palindromic, not each other's reverse complement), primers
  codon_optimise      back-translation with a codon usage table (most frequent codon, or weighted with a fixed seed),
                      forbidden sites removed by synonymous changes, CAI before / after

Coordinates are 1-based and inclusive, as in GenBank. BioError on bad input.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

from engine.domains.science.bioinformatics import BioError
from engine.domains.science.bioinformatics.seqops import (IUPAC_CLASSES, cai, clean, codon_table, gc_content, melting_temperature,
                                          reverse_complement, translate)


@dataclass(frozen=True)
class Enzyme:
    name: str
    site: str                      # recognition sequence, 5'->3' top strand (IUPAC)
    top_cut: int                   # cut on the top strand: after this many bases from the site's first base
    bottom_cut: int                # cut on the bottom strand, same reference (negative / beyond the site for IIS)

    @property
    def overhang(self) -> int:
        """> 0: 5' overhang of that length; < 0: 3' overhang; 0: blunt."""
        return self.bottom_cut - self.top_cut

    @property
    def palindromic(self) -> bool:
        return self.site == reverse_complement(self.site)


def _enzyme(name: str, site: str, top: int, bottom: int | None = None) -> Enzyme:
    return Enzyme(name, site, top, len(site) - top if bottom is None else bottom)


# Common commercial enzymes (REBASE sites and cut positions); Type IIS cut outside their site: (top, bottom)
ENZYMES: dict[str, Enzyme] = {e.name.lower(): e for e in (
    _enzyme("EcoRI", "GAATTC", 1), _enzyme("BamHI", "GGATCC", 1), _enzyme("HindIII", "AAGCTT", 1),
    _enzyme("XhoI", "CTCGAG", 1), _enzyme("XbaI", "TCTAGA", 1), _enzyme("SpeI", "ACTAGT", 1),
    _enzyme("NheI", "GCTAGC", 1), _enzyme("NdeI", "CATATG", 2), _enzyme("NcoI", "CCATGG", 1),
    _enzyme("NotI", "GCGGCCGC", 2), _enzyme("PstI", "CTGCAG", 5), _enzyme("SalI", "GTCGAC", 1),
    _enzyme("KpnI", "GGTACC", 5), _enzyme("SacI", "GAGCTC", 5), _enzyme("SmaI", "CCCGGG", 3),
    _enzyme("XmaI", "CCCGGG", 1), _enzyme("EcoRV", "GATATC", 3), _enzyme("BglII", "AGATCT", 1),
    _enzyme("ApaI", "GGGCCC", 5), _enzyme("MluI", "ACGCGT", 1), _enzyme("AgeI", "ACCGGT", 1),
    _enzyme("ClaI", "ATCGAT", 2), _enzyme("SphI", "GCATGC", 5), _enzyme("AscI", "GGCGCGCC", 2),
    _enzyme("PacI", "TTAATTAA", 5), _enzyme("AvrII", "CCTAGG", 1), _enzyme("BsrGI", "TGTACA", 1),
    _enzyme("NsiI", "ATGCAT", 5), _enzyme("SacII", "CCGCGG", 4), _enzyme("HpaI", "GTTAAC", 3),
    _enzyme("ScaI", "AGTACT", 3), _enzyme("StuI", "AGGCCT", 3), _enzyme("PvuII", "CAGCTG", 3),
    _enzyme("PvuI", "CGATCG", 4), _enzyme("DraI", "TTTAAA", 3), _enzyme("SwaI", "ATTTAAAT", 4),
    _enzyme("AflII", "CTTAAG", 1), _enzyme("BstBI", "TTCGAA", 2), _enzyme("MfeI", "CAATTG", 1),
    _enzyme("SbfI", "CCTGCAGG", 6), _enzyme("FseI", "GGCCGGCC", 6), _enzyme("HinfI", "GANTC", 1),
    _enzyme("TaqI", "TCGA", 1), _enzyme("MspI", "CCGG", 1), _enzyme("HaeIII", "GGCC", 2),
    _enzyme("AluI", "AGCT", 2), _enzyme("MboI", "GATC", 0), _enzyme("Sau3AI", "GATC", 0),
    _enzyme("DpnII", "GATC", 0), _enzyme("NlaIII", "CATG", 4), _enzyme("BsaI", "GGTCTC", 7, 11),
    _enzyme("BsmBI", "CGTCTC", 7, 11), _enzyme("Esp3I", "CGTCTC", 7, 11), _enzyme("BbsI", "GAAGAC", 8, 12),
    _enzyme("SapI", "GCTCTTC", 8, 11), _enzyme("BspQI", "GCTCTTC", 8, 11), _enzyme("PaqCI", "CACCTGC", 11, 15),
    _enzyme("AarI", "CACCTGC", 11, 15), _enzyme("BtgZI", "GCGATG", 16, 20),
)}
COMMON_SIX_CUTTERS = ("EcoRI", "BamHI", "HindIII", "XhoI", "XbaI", "SpeI", "NheI", "NdeI", "NcoI", "NotI", "PstI",
                      "SalI", "KpnI", "SacI", "SmaI", "EcoRV", "BglII", "ApaI", "MluI", "AgeI", "ClaI", "SphI",
                      "AscI", "PacI", "AvrII", "BsrGI", "NsiI", "HpaI", "AflII", "MfeI", "SbfI", "FseI", "BsaI",
                      "BsmBI", "BbsI", "SapI")


def enzyme(name: str) -> Enzyme:
    found = ENZYMES.get(str(name or "").strip().lower())
    if found is None:
        raise BioError(f"enzyme {name!r} not in the built-in table ({', '.join(sorted(e.name for e in ENZYMES.values()))})"
                       "; for others give site and cut positions")
    return found


def custom_enzyme(spec: dict) -> Enzyme:
    site = clean(spec.get("site", ""))
    if set(site) - set(IUPAC_CLASSES):
        raise BioError(f"site {site!r}: IUPAC nucleotide letters only")
    top = int(spec.get("top_cut", spec.get("cut", 0)))
    bottom = spec.get("bottom_cut")
    return Enzyme(str(spec.get("name") or site), site, top, len(site) - top if bottom is None else int(bottom))


def _pattern(site: str) -> re.Pattern:
    return re.compile("(?=(" + "".join(f"[{IUPAC_CLASSES[c]}]" for c in site) + "))")


def cut_sites(seq: str, enz: Enzyme, circular: bool = False) -> list[dict]:
    """Every recognition site and its top-strand cut position (cut AFTER base `cut`, 1-based; 0 = before base 1)."""
    dna = clean(seq).replace("U", "T")
    length = len(dna)
    scan = dna + dna[:len(enz.site) - 1] if circular else dna
    hits = []
    strands = [(1, enz.site)] if enz.palindromic else [(1, enz.site), (-1, reverse_complement(enz.site))]
    for strand, site in strands:
        for match in _pattern(site).finditer(scan):
            start = match.start()
            if start >= length:
                continue
            if strand == 1:
                top, bottom = start + enz.top_cut, start + enz.bottom_cut
            else:                                      # the site read on the bottom strand: cuts mirrored
                top, bottom = start + len(site) - enz.bottom_cut, start + len(site) - enz.top_cut
            if not circular and not (0 < top < length and 0 < bottom < length):
                hits.append({"enzyme": enz.name, "site_start": start + 1, "strand": "+" if strand == 1 else "-",
                             "cut_after": None, "note": "site too close to the end: no cut there"})
                continue
            hits.append({"enzyme": enz.name, "site_start": start + 1, "strand": "+" if strand == 1 else "-",
                         "cut_after": top % length if circular else top, "bottom_cut_after": bottom % length
                         if circular else bottom})
    hits.sort(key=lambda h: h["site_start"])
    return hits


def restriction_map(seq: str, enzymes: list[str] | None = None, circular: bool = False,
                    custom: list[dict] | None = None) -> dict:
    chosen = [enzyme(n) for n in (enzymes or COMMON_SIX_CUTTERS)] + [custom_enzyme(c) for c in (custom or [])]
    dna = clean(seq)
    by_enzyme, cutters = {}, {"none": [], "single": [], "double": [], "more": []}
    for enz in chosen:
        hits = cut_sites(dna, enz, circular)
        by_enzyme[enz.name] = {"site": enz.site, "cuts": len([h for h in hits if h.get("cut_after") is not None]),
                               "overhang": ("blunt" if enz.overhang == 0 else f"5' {enz.overhang} nt" if enz.overhang > 0
                                            else f"3' {-enz.overhang} nt"), "sites": hits}
        n = by_enzyme[enz.name]["cuts"]
        cutters["none" if n == 0 else "single" if n == 1 else "double" if n == 2 else "more"].append(enz.name)
    return {"length": len(dna), "topology": "circular" if circular else "linear", "enzymes": by_enzyme,
            "cutters": cutters}


def digest(seq: str, enzymes: list[str], circular: bool = False, custom: list[dict] | None = None) -> dict:
    """Fragments (top-strand cut positions) of a digest with one or more enzymes."""
    dna = clean(seq)
    length = len(dna)
    chosen = [enzyme(n) for n in enzymes] + [custom_enzyme(c) for c in (custom or [])]
    cuts = sorted({h["cut_after"] for enz in chosen for h in cut_sites(dna, enz, circular)
                   if h.get("cut_after") is not None})
    if not cuts:
        return {"length": length, "topology": "circular" if circular else "linear", "cuts": [],
                "fragments": [{"start": 1, "end": length, "size": length}],
                "note": "no cut: the molecule stays " + ("circular (uncut)" if circular else "intact")}
    fragments = []
    if circular:
        for i, cut in enumerate(cuts):
            following = cuts[(i + 1) % len(cuts)]
            size = (following - cut) % length or length
            fragments.append({"start": cut % length + 1, "end": following if following else length, "size": size})
    else:
        bounds = [0] + cuts + [length]
        fragments = [{"start": a + 1, "end": b, "size": b - a} for a, b in zip(bounds, bounds[1:]) if b > a]
    fragments.sort(key=lambda f: -f["size"])
    return {"length": length, "topology": "circular" if circular else "linear", "cuts": cuts,
            "enzymes": [e.name for e in chosen], "fragments": fragments,
            "note": "sizes from the top-strand cuts (overhangs not counted)"}


# --- in-silico PCR -----------------------------------------------------------------------------------------------

def _binding(template: str, primer: str, max_mismatches: int, three_prime_exact: int) -> list[int]:
    """0-based starts where the 3' part of the primer anneals to `template` (same orientation)."""
    size = len(primer)
    starts = []
    for i in range(0, len(template) - size + 1):
        window = template[i:i + size]
        if window[-three_prime_exact:] != primer[-three_prime_exact:]:
            continue
        if sum(a != b for a, b in zip(window, primer)) <= max_mismatches:
            starts.append(i)
    return starts


def pcr(template: str, forward: str, reverse: str, circular: bool = False, max_mismatches: int = 0,
        anneal_length: int = 0, three_prime_exact: int = 5, max_product: int = 20000) -> dict:
    """
    Products of a primer pair. Only the 3' `anneal_length` bases must bind (default: the whole primer, or its 3' 25
    bases for long tailed primers); 5' tails are added to the product, as in a real PCR.
    """
    dna = clean(template).replace("U", "T")
    fwd, rev = clean(forward), clean(reverse)
    length = len(dna)
    fwd_anneal = fwd[-(anneal_length or min(len(fwd), 25)):]
    rev_anneal = rev[-(anneal_length or min(len(rev), 25)):]
    scan = dna + dna[:max(len(fwd_anneal), len(rev_anneal)) - 1 + max_product] if circular else dna
    exact = min(three_prime_exact, len(fwd_anneal), len(rev_anneal))
    fwd_sites = [s for s in _binding(scan, fwd_anneal, max_mismatches, exact) if s < length]
    rev_rc = reverse_complement(rev_anneal)
    rev_sites = []
    for i in range(0, len(scan) - len(rev_rc) + 1):                 # reverse primer: its RC on the top strand
        window = scan[i:i + len(rev_rc)]
        if window[:exact] == rev_rc[:exact] and sum(a != b for a, b in zip(window, rev_rc)) <= max_mismatches:
            rev_sites.append(i)
    products = []
    for f in fwd_sites:
        for r in rev_sites:
            end = r + len(rev_rc)                                  # exclusive end of the reverse binding site
            if r < f + len(fwd_anneal) or end - f > max_product:
                continue
            inner = scan[f + len(fwd_anneal):r]
            product = fwd + inner + reverse_complement(rev)
            products.append({"forward_binds_at": f % length + 1, "reverse_binds_at": (end - 1) % length + 1,
                             "size": len(product), "sequence": product if len(product) <= 5000 else
                             product[:2500] + "..." + product[-2500:]})
    products.sort(key=lambda p: p["size"])
    return {"template_length": length, "forward_sites": [s % length + 1 for s in fwd_sites],
            "reverse_sites": [(s + len(rev_rc) - 1) % length + 1 for s in rev_sites], "products": products[:20],
            "conditions": f"up to {max_mismatches} mismatch(es), the 3' {exact} bases exact",
            "note": "no product: check the primers' orientation (reverse primer written 5'->3' on the bottom strand)"
            if not products else ""}


# --- primer design -----------------------------------------------------------------------------------------------

def _max_complementary_run(a: str, b: str) -> int:
    """Longest run of a that pairs with b antiparallel (self-dimer when b == a, hairpin-like check)."""
    target = reverse_complement(b)
    best = 0
    for i in range(len(a)):
        for j in range(len(target)):
            k = 0
            while i + k < len(a) and j + k < len(target) and a[i + k] == target[j + k]:
                k += 1
            best = max(best, k)
    return best


def primer_report(primer: str, **conditions) -> dict:
    p = clean(primer)
    melt = melting_temperature(p, **conditions)
    tail = p[-5:]
    return {"sequence": p, "length": len(p), "tm_c": melt["tm_nearest_neighbour_c"], "gc_percent": melt["gc_percent"],
            "gc_clamp_last5": sum(c in "GC" for c in tail), "three_prime_base": p[-1],
            "longest_run": max(len(m.group(0)) for m in re.finditer(r"(.)\1*", p)),
            "self_complementarity_run": _max_complementary_run(p, p)}


def _candidates(seq: str, region: range, reverse: bool, rules: dict) -> list[dict]:
    found = []
    for size in range(rules["min_len"], rules["max_len"] + 1):
        for start in region:
            if start < 0 or start + size > len(seq):
                continue
            primer = seq[start:start + size]
            if reverse:
                primer = reverse_complement(primer)
            if set(primer) - set("ACGT"):
                continue
            gc = 100.0 * sum(c in "GC" for c in primer) / size
            if not rules["min_gc"] <= gc <= rules["max_gc"]:
                continue
            clamp = sum(c in "GC" for c in primer[-5:])
            if clamp < 1 or clamp > 3 or re.search(r"(.)\1{4,}", primer):
                continue
            temperature = melting_temperature(primer, na_mm=rules["na_mm"], primer_nm=rules["oligo_nm"],
                                              target_nm=rules["oligo_nm"])["tm_nearest_neighbour_c"]
            if not rules["min_tm"] <= temperature <= rules["max_tm"]:
                continue
            self_run = _max_complementary_run(primer, primer)
            if self_run > rules["max_self_run"]:
                continue
            penalty = abs(temperature - rules["opt_tm"]) + 0.1 * abs(size - rules["opt_len"]) + 0.5 * max(0, self_run - 3)
            penalty += 0.0 if primer[-1] in "GC" else 0.3
            found.append({"sequence": primer, "start": start + 1, "end": start + size, "length": size,
                          "tm_c": temperature, "gc_percent": round(gc, 1), "self_complementarity_run": self_run,
                          "penalty": round(penalty, 3)})
    found.sort(key=lambda c: c["penalty"])
    return found[:60]


DEFAULT_RULES = {"min_len": 18, "max_len": 25, "opt_len": 20, "min_gc": 40.0, "max_gc": 60.0, "min_tm": 57.0,
                 "max_tm": 63.0, "opt_tm": 60.0, "max_tm_diff": 3.0, "max_self_run": 4, "max_pair_run": 4,
                 "product_min": 100, "product_max": 1000, "na_mm": 50.0, "oligo_nm": 250.0}


def design_primers(template: str, target_start: int | None = None, target_end: int | None = None,
                   pairs: int = 5, **rules) -> dict:
    """The built-in primer design: forward primers before the target, reverse primers after it, best pairs first."""
    seq = clean(template).replace("U", "T")
    settings = dict(DEFAULT_RULES)
    settings.update({k: type(DEFAULT_RULES[k])(v) for k, v in rules.items() if k in DEFAULT_RULES and v is not None})
    first = max(1, int(target_start or 1))
    last = min(len(seq), int(target_end or len(seq)))
    if last < first:
        raise BioError("target_end is before target_start")
    left = range(max(0, first - settings["product_max"]), max(0, first - settings["min_len"]) + 1) if target_start \
        else range(0, max(1, len(seq) // 3))
    right = range(last, min(len(seq), last + settings["product_max"])) if target_end \
        else range(2 * len(seq) // 3, len(seq))
    forwards = _candidates(seq, left, False, settings)
    reverses = _candidates(seq, right, True, settings)
    results = []
    for f in forwards:
        for r in reverses:
            size = r["end"] - f["start"] + 1
            if not settings["product_min"] <= size <= settings["product_max"]:
                continue
            if (target_start and f["end"] >= first) or (target_end and r["start"] <= last):
                continue                                        # the primers flank the target, never overlap it
            if abs(f["tm_c"] - r["tm_c"]) > settings["max_tm_diff"]:
                continue
            dimer = _max_complementary_run(f["sequence"], r["sequence"])
            if dimer > settings["max_pair_run"]:
                continue
            results.append({"forward": f, "reverse": r, "product_size": size, "pair_complementarity_run": dimer,
                            "penalty": round(f["penalty"] + r["penalty"] + 0.2 * abs(f["tm_c"] - r["tm_c"]), 3)})
    results.sort(key=lambda p: p["penalty"])
    return {"designer": "CarlEgid built-in (nearest-neighbour Tm)", "pairs": results[:max(1, int(pairs))],
            "rules": settings, "template_length": len(seq),
            "note": "" if results else "no pair met the rules: widen the Tm / GC / size ranges or the product size"}


def primer3_input(template: str, target_start: int | None, target_end: int | None, pairs: int, rules: dict) -> str:
    """Boulder-IO input for primer3_core (the same rules as the built-in design)."""
    settings = dict(DEFAULT_RULES)
    settings.update({k: v for k, v in rules.items() if k in DEFAULT_RULES and v is not None})
    lines = ["SEQUENCE_ID=carlegid", f"SEQUENCE_TEMPLATE={clean(template)}", f"PRIMER_NUM_RETURN={int(pairs)}",
             f"PRIMER_MIN_SIZE={settings['min_len']}", f"PRIMER_OPT_SIZE={settings['opt_len']}",
             f"PRIMER_MAX_SIZE={settings['max_len']}", f"PRIMER_MIN_TM={settings['min_tm']}",
             f"PRIMER_OPT_TM={settings['opt_tm']}", f"PRIMER_MAX_TM={settings['max_tm']}",
             f"PRIMER_MIN_GC={settings['min_gc']}", f"PRIMER_MAX_GC={settings['max_gc']}",
             f"PRIMER_PAIR_MAX_DIFF_TM={settings['max_tm_diff']}",
             f"PRIMER_PRODUCT_SIZE_RANGE={settings['product_min']}-{settings['product_max']}",
             f"PRIMER_SALT_MONOVALENT={settings['na_mm']}", f"PRIMER_DNA_CONC={settings['oligo_nm']}"]
    if target_start and target_end:
        lines.append(f"SEQUENCE_TARGET={int(target_start)},{int(target_end) - int(target_start) + 1}")
    return "\n".join(lines) + "\n=\n"


def parse_primer3_output(text: str) -> dict:
    values = dict(line.split("=", 1) for line in str(text).splitlines() if "=" in line)
    if values.get("PRIMER_ERROR"):
        raise BioError("primer3: " + values["PRIMER_ERROR"])
    count = int(values.get("PRIMER_PAIR_NUM_RETURNED", "0") or 0)
    pairs = []
    for i in range(count):
        def side(name: str) -> dict:
            position, length = (int(x) for x in values[f"PRIMER_{name}_{i}"].split(","))
            return {"sequence": values[f"PRIMER_{name}_{i}_SEQUENCE"], "position": position + 1, "length": length,
                    "tm_c": round(float(values[f"PRIMER_{name}_{i}_TM"]), 2),
                    "gc_percent": round(float(values[f"PRIMER_{name}_{i}_GC_PERCENT"]), 1)}
        pairs.append({"forward": side("LEFT"), "reverse": side("RIGHT"),
                      "product_size": int(values.get(f"PRIMER_PAIR_{i}_PRODUCT_SIZE", "0")),
                      "penalty": round(float(values.get(f"PRIMER_PAIR_{i}_PENALTY", "0")), 3)})
    return {"designer": "primer3", "pairs": pairs, "explain": values.get("PRIMER_PAIR_EXPLAIN", ""),
            "note": "" if pairs else "primer3 found no pair: " + values.get("PRIMER_LEFT_EXPLAIN", "")}


# --- Gibson assembly ---------------------------------------------------------------------------------------------

def _anneal(seq: str, target_tm: float, min_len: int = 18, max_len: int = 35, **conditions) -> str:
    """The shortest 5' prefix of `seq` reaching the target Tm (or the longest allowed)."""
    for size in range(min_len, min(max_len, len(seq)) + 1):
        if melting_temperature(seq[:size], **conditions)["tm_nearest_neighbour_c"] >= target_tm:
            return seq[:size]
    return seq[:min(max_len, len(seq))]


def _fragments(fragments: list[dict]) -> list[tuple[str, str]]:
    out = []
    for i, item in enumerate(fragments):
        if isinstance(item, str):
            out.append((f"fragment_{i + 1}", clean(item)))
        else:
            out.append((str(item.get("name") or f"fragment_{i + 1}"), clean(item.get("sequence", ""))))
    if not out or not all(seq for _, seq in out):
        raise BioError("give the fragments (sequences) in assembly order")
    return out


def gibson(fragments: list, circular: bool = True, overlap: int = 30, anneal_tm: float = 60.0) -> dict:
    """Primers for a Gibson / HiFi assembly; the overlap is split over the two fragments of each junction."""
    parts = _fragments(fragments)
    if len(parts) < 2 and not circular:
        raise BioError("a linear Gibson assembly needs at least two fragments")
    if overlap < 15 or overlap > 80:
        raise BioError("overlap between 15 and 80 nt (20-40 is usual)")
    n = len(parts)
    head, tail = (overlap + 1) // 2, overlap // 2          # from the previous fragment / from the next one
    primers, junctions = [], []
    for i, (name, seq) in enumerate(parts):
        previous = parts[i - 1][1] if (i > 0 or circular) else ""
        following = parts[(i + 1) % n][1] if (i < n - 1 or circular) else ""
        fwd_anneal = _anneal(seq, anneal_tm)
        rev_anneal = _anneal(reverse_complement(seq), anneal_tm)
        fwd = (previous[-head:] if previous else "") + fwd_anneal
        rev = (reverse_complement(following[:tail]) if following else "") + rev_anneal
        primers.append({"fragment": name, "forward": fwd, "reverse": rev,
                        "forward_anneal_tm_c": melting_temperature(fwd_anneal)["tm_nearest_neighbour_c"],
                        "reverse_anneal_tm_c": melting_temperature(rev_anneal)["tm_nearest_neighbour_c"],
                        "forward_length": len(fwd), "reverse_length": len(rev)})
        if following:
            junction = seq[-head:] + following[:tail]
            junctions.append({"between": f"{name} -> {parts[(i + 1) % n][0]}", "overlap": junction,
                              "overlap_tm_c": melting_temperature(junction)["tm_nearest_neighbour_c"],
                              "gc_percent": gc_content(junction)["gc_percent"]})
    assembled = "".join(seq for _, seq in parts)
    doubled = assembled + assembled if circular else assembled
    for junction in junctions:
        hits = len(re.findall(f"(?={junction['overlap']})", doubled[:len(assembled) + len(junction["overlap"]) - 1]
                              if circular else doubled))
        junction["unique_in_construct"] = hits <= 1
    return {"method": "Gibson / HiFi: each primer = half of the overlap from the neighbouring fragment + an annealing "
                      f"part reaching {anneal_tm:g} degC (nearest neighbour)", "overlap_nt": overlap,
            "primers": primers, "junctions": junctions, "construct_length": len(assembled),
            "topology": "circular" if circular else "linear", "construct": assembled if len(assembled) <= 20000
            else assembled[:10000] + "...", "warnings": [f"overlap of {j['between']} is not unique in the construct"
                                                         for j in junctions if not j["unique_in_construct"]]
            + [f"overlap of {j['between']} has a low Tm ({j['overlap_tm_c']} degC)" for j in junctions
               if j["overlap_tm_c"] < 48]}


# --- Golden Gate --------------------------------------------------------------------------------------------------

def golden_gate(parts: list, enzyme_name: str = "BsaI", circular: bool = True, anneal_tm: float = 58.0,
                padding: str = "GCGC") -> dict:
    """Primers adding the Type IIS site + the junction overhangs to each part (scarless: overhangs from the parts)."""
    enz = enzyme(enzyme_name)
    if enz.top_cut <= len(enz.site):
        raise BioError(f"{enz.name} is not a Type IIS enzyme cutting outside its site")
    spacer = enz.top_cut - len(enz.site)
    size = enz.overhang
    items = _fragments(parts)
    n = len(items)
    report_parts, overhangs = [], []
    for name, seq in items:
        internal = cut_sites(seq, enz, False)
        report_parts.append({"part": name, "internal_sites": len(internal),
                             "internal_site_positions": [h["site_start"] for h in internal]})
    for i, (name, seq) in enumerate(items):
        if i < n - 1 or circular:
            overhangs.append({"junction": f"{name} -> {items[(i + 1) % n][0]}", "overhang": seq[-size:]})
    primers = []
    for i, (name, seq) in enumerate(items):
        fwd_anneal = _anneal(seq, anneal_tm)
        rev_anneal = _anneal(reverse_complement(seq), anneal_tm)
        has_left = i > 0 or circular
        has_right = i < n - 1 or circular
        fwd = (padding + enz.site + "N" * spacer + items[i - 1][1][-size:] if has_left else "") + fwd_anneal
        rev = (padding + enz.site + "N" * spacer if has_right else "") + rev_anneal
        primers.append({"part": name, "forward": fwd.replace("N", "A"), "reverse": rev.replace("N", "A"),
                        "forward_anneal_tm_c": melting_temperature(fwd_anneal)["tm_nearest_neighbour_c"],
                        "reverse_anneal_tm_c": melting_temperature(rev_anneal)["tm_nearest_neighbour_c"]})
    problems = []
    seen: dict[str, str] = {}
    for item in overhangs:
        o = item["overhang"]
        if o == reverse_complement(o):
            problems.append(f"overhang {o} ({item['junction']}) is palindromic: it can ligate to itself")
        for other, where in seen.items():
            if o == other or o == reverse_complement(other):
                problems.append(f"overhang {o} ({item['junction']}) clashes with {other} ({where})")
        seen[o] = item["junction"]
        if gc_content(o)["gc_percent"] == 0.0 and size >= 4:
            problems.append(f"overhang {o} ({item['junction']}) has no G/C: weak ligation")
    for part in report_parts:
        if part["internal_sites"]:
            problems.append(f"{part['part']} has {part['internal_sites']} internal {enz.name} site(s) at "
                            f"{part['internal_site_positions']}: domesticate them (synonymous mutation) first")
    return {"enzyme": enz.name, "site": enz.site, "overhang_length": size, "spacer_nt": spacer, "padding": padding,
            "parts": report_parts, "overhangs": overhangs, "primers": primers,
            "construct_length": sum(len(s) for _, s in items), "problems": problems,
            "method": f"scarless: the overhang of each junction is the last {size} nt of the upstream part; primer = "
                      f"padding + {enz.site} + {spacer} spacer nt + overhang + annealing part ({anneal_tm:g} degC)"}


# --- codon optimisation -------------------------------------------------------------------------------------------

def codon_optimise(protein_or_cds: str, usage: dict[str, int], table: int = 1, strategy: str = "most_frequent",
                   avoid: list[str] | None = None, seed: int = 1) -> dict:
    """Back-translation with the usage table; forbidden sites removed by synonymous changes when possible."""
    text = clean(protein_or_cds)
    is_dna = set(text) <= set("ACGTU")
    protein = translate(text, table) if is_dna else text
    protein = protein.rstrip("*") + ("*" if protein.endswith("*") else "")
    codons = codon_table(table)
    synonyms: dict[str, list[tuple[str, int]]] = {}
    for codon, aa in codons.items():
        synonyms.setdefault(aa, []).append((codon, int(usage.get(codon, 0))))
    for aa in synonyms:
        synonyms[aa].sort(key=lambda item: (-item[1], item[0]))
    rng = random.Random(seed)
    chosen = []
    for aa in protein:
        options = synonyms.get(aa)
        if not options:
            raise BioError(f"amino acid {aa!r} has no codon in table {table}")
        if strategy == "weighted" and sum(n for _, n in options) > 0:
            chosen.append(rng.choices([c for c, _ in options], weights=[n for _, n in options])[0])
        else:
            chosen.append(options[0][0])
    changes = []
    for site in avoid or []:
        site = clean(site)
        pattern = _pattern(site)
        for _ in range(200):
            position = _first_site(pattern, "".join(chosen), len(site))
            if position is None:
                break
            fixed = False
            for index in range(position // 3, min(len(chosen), (position + len(site) - 1) // 3 + 1)):
                for alternative, _ in synonyms[protein[index]]:
                    trial = chosen[:index] + [alternative] + chosen[index + 1:]
                    if alternative != chosen[index] and _first_site(pattern, "".join(trial), len(site)) != position:
                        changes.append(f"codon {index + 1} ({protein[index]}): {chosen[index]} -> {alternative} "
                                       f"removes {site} at {position + 1}")
                        chosen, fixed = trial, True
                        break
                if fixed:
                    break
            if not fixed:
                changes.append(f"{site} at {position + 1} could not be removed by a synonymous change")
                break
    optimised = "".join(chosen)
    result = {"protein_length": len(protein.rstrip("*")), "optimised_cds": optimised, "length_nt": len(optimised),
              "gc_percent": gc_content(optimised)["gc_percent"], "cai_optimised": cai(optimised, usage, table),
              "strategy": strategy + (f" (seed {seed})" if strategy == "weighted" else ""),
              "site_changes": changes, "check_translation": translate(optimised, table) == protein}
    if is_dna:
        result["cai_original"] = cai(text, usage, table)
        result["gc_percent_original"] = gc_content(text)["gc_percent"]
    return result


def _first_site(pattern: re.Pattern, dna: str, size: int) -> int | None:
    """0-based forward position of the first site on either strand (None: absent)."""
    positions = [m.start() for m in pattern.finditer(dna)]
    positions += [len(dna) - m.start() - size for m in pattern.finditer(reverse_complement(dna))]
    return min(positions) if positions else None
