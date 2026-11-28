"""
Sequence operations, computed in pure Python (no library needed, so they run on every computer and in the engine):

  clean / kind            letters only, upper case; DNA / RNA / protein guessed from the alphabet
  reverse_complement      IUPAC aware (N, R, Y... complemented), RNA kept as RNA
  translate               NCBI genetic codes 1, 2, 3, 4, 5, 6, 11 (stop as "*"; incomplete codons dropped)
  orfs                    the six frames, ATG (or the table's alternative starts) to stop, longest first
  gc / composition        GC content (ambiguous bases left out of the denominator and counted apart), counts
  find_motif              IUPAC motif on both strands (circular sequences wrap)
  protein_properties      average mass, pI, extinction coefficient at 280 nm, GRAVY, composition; the same
                          constants as Biopython's ProtParam (ExPASy), so the numbers match what biologists check
  dna_mass                single / double-stranded mass with the 5' monophosphate convention of Biopython
  melting_temperature     nearest-neighbour Tm (SantaLucia 1998 unified parameters, Biopython's Tm_NN defaults:
                          50 mM Na+, 25 nM each strand, salt correction 5) and the Wallace rule for short oligos
  codon_usage / cai       codon counts of coding sequences; the Codon Adaptation Index against a usage table

The functions raise BioError with a readable message on bad input. Every number is computed; the callers (the
agent's tools, other agents) report them as they are.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from engine.domains.science.bioinformatics import BioError

DNA_LETTERS = set("ACGTN")
IUPAC_DNA = set("ACGTURYSWKMBDHVN")
PROTEIN_LETTERS = set("ACDEFGHIKLMNPQRSTVWYBZXJUO*")
COMPLEMENT = str.maketrans("ACGTURYSWKMBDHVNacgturyswkmbdhvn", "TGCAAYRSWMKVHDBNtgcaayrswmkvhdbn")
IUPAC_CLASSES = {"A": "A", "C": "C", "G": "G", "T": "T", "U": "T", "R": "AG", "Y": "CT", "S": "CG", "W": "AT",
                 "K": "GT", "M": "AC", "B": "CGT", "D": "AGT", "H": "ACT", "V": "ACG", "N": "ACGT"}

# --- genetic codes (NCBI translation tables) --------------------------------------------------------------------
_BASES = "TCAG"
_STANDARD_AA = "FFLLSSSSYY**CC*WLLLLPPPPHHQQRRRRIIIMTTTTNNKKSSRRVVVVAAAADDEEGGGG"
STANDARD = {a + b + c: _STANDARD_AA[16 * i + 4 * j + k]
            for i, a in enumerate(_BASES) for j, b in enumerate(_BASES) for k, c in enumerate(_BASES)}
TABLE_CHANGES = {
    1: {},
    2: {"AGA": "*", "AGG": "*", "ATA": "M", "TGA": "W"},                       # vertebrate mitochondrial
    3: {"ATA": "M", "CTT": "T", "CTC": "T", "CTA": "T", "CTG": "T", "TGA": "W"},  # yeast mitochondrial
    4: {"TGA": "W"},                                                          # mold, protozoan, Mycoplasma
    5: {"AGA": "S", "AGG": "S", "ATA": "M", "TGA": "W"},                      # invertebrate mitochondrial
    6: {"TAA": "Q", "TAG": "Q"},                                              # ciliate nuclear
    11: {},                                                                   # bacterial, archaeal, plastid
}
TABLE_NAMES = {1: "standard", 2: "vertebrate mitochondrial", 3: "yeast mitochondrial",
               4: "mold / protozoan mitochondrial, Mycoplasma", 5: "invertebrate mitochondrial", 6: "ciliate nuclear",
               11: "bacterial, archaeal and plant plastid"}
# alternative starts of the NCBI tables (11: the three used in practice by gene finders, a subset of NCBI's seven)
START_CODONS = {1: ("ATG",), 2: ("ATG", "ATA", "ATT", "ATC", "GTG"), 3: ("ATG", "ATA"),
                4: ("ATG", "TTA", "TTG", "CTG", "ATT", "ATC", "ATA", "GTG"),
                5: ("ATG", "ATA", "ATT", "ATC", "GTG", "TTG"), 6: ("ATG",), 11: ("ATG", "GTG", "TTG")}

# --- protein constants (ExPASy / Biopython ProtParam) ------------------------------------------------------------
AMINO_ACID_MASS = {"A": 89.0932, "C": 121.1582, "D": 133.1027, "E": 147.1293, "F": 165.1891, "G": 75.0666,
                   "H": 155.1546, "I": 131.1729, "K": 146.1876, "L": 131.1729, "M": 149.2113, "N": 132.1179,
                   "O": 255.3134, "P": 115.1305, "Q": 146.1445, "R": 174.201, "S": 105.0926, "T": 119.1192,
                   "U": 168.0532, "V": 117.1463, "W": 204.2252, "Y": 181.1885}
WATER = 18.0153
DNA_NUCLEOTIDE_MASS = {"A": 331.2218, "C": 307.1971, "G": 347.2212, "T": 322.2085}      # 5'-monophosphates
RNA_NUCLEOTIDE_MASS = {"A": 347.2212, "C": 323.1965, "G": 363.2206, "U": 324.1813}
POSITIVE_PK = {"Nterm": 7.5, "K": 10.0, "R": 12.0, "H": 5.98}
NEGATIVE_PK = {"Cterm": 3.55, "D": 4.05, "E": 4.45, "C": 9.0, "Y": 10.0}
PK_NTERMINAL = {"A": 7.59, "M": 7.0, "S": 6.93, "P": 8.36, "T": 6.82, "V": 7.44, "E": 7.7}
PK_CTERMINAL = {"D": 4.55, "E": 4.75}
KYTE_DOOLITTLE = {"A": 1.8, "R": -4.5, "N": -3.5, "D": -3.5, "C": 2.5, "Q": -3.5, "E": -3.5, "G": -0.4, "H": -3.2,
                  "I": 4.5, "L": 3.8, "K": -3.9, "M": 1.9, "F": 2.8, "P": -1.6, "S": -0.8, "T": -0.7, "W": -0.9,
                  "Y": -1.3, "V": 4.2}

# --- nearest-neighbour parameters (SantaLucia 1998 / Allawi & SantaLucia 1997: dH kcal/mol, dS cal/K/mol) ----------
NN_PAIRS = {"AA/TT": (-7.9, -22.2), "AT/TA": (-7.2, -20.4), "TA/AT": (-7.2, -21.3), "CA/GT": (-8.5, -22.7),
            "GT/CA": (-8.4, -22.4), "CT/GA": (-7.8, -21.0), "GA/CT": (-8.2, -22.2), "CG/GC": (-10.6, -27.2),
            "GC/CG": (-9.8, -24.4), "GG/CC": (-8.0, -19.9)}
NN_INIT_AT, NN_INIT_GC, NN_SYMMETRY = (2.3, 4.1), (0.1, -2.8), (0.0, -1.4)
GAS_CONSTANT = 1.987


@dataclass
class Sequence:
    """A cleaned sequence with its kind (dna | rna | protein) and its name."""
    seq: str
    kind: str
    name: str = ""
    circular: bool = False


def clean(text: str, max_chars: int = 0) -> str:
    """Letters (and '*', '-') only, upper case; FASTA header lines and numbers / spaces dropped."""
    lines = [line for line in str(text or "").splitlines() if not line.lstrip().startswith((">", ";"))]
    seq = re.sub(r"[^A-Za-z*\-]", "", "".join(lines)).upper().replace("-", "")
    if not seq:
        raise BioError("no sequence letters found")
    if max_chars and len(seq) > max_chars:
        raise BioError(f"sequence of {len(seq):,} letters: longer than {max_chars:,} "
                       "(bioinformatics.max_sequence_chars): use the programs (bio_run) for genome-sized data")
    return seq


def kind_of(seq: str) -> str:
    """dna | rna | protein from the alphabet (a nucleotide sequence is at least 90% ACGTUN)."""
    letters = Counter(seq)
    nucleotides = sum(letters[c] for c in "ACGTUN")
    if letters and nucleotides / max(1, sum(letters.values())) >= 0.9 and set(letters) <= IUPAC_DNA:
        return "rna" if letters["U"] and not letters["T"] else "dna"
    if set(letters) <= PROTEIN_LETTERS:
        return "protein"
    raise BioError("unrecognised letters: " + "".join(sorted(set(letters) - PROTEIN_LETTERS - IUPAC_DNA)))


def parse(text: str, kind: str = "", max_chars: int = 0, name: str = "") -> Sequence:
    seq = clean(text, max_chars)
    detected = kind_of(seq)
    wanted = (kind or detected).lower()
    if wanted in ("dna", "rna") and detected == "protein":
        raise BioError("this is not a nucleotide sequence (letters of amino acids found)")
    return Sequence(seq, wanted, name)


def _nucleotides(seq: str) -> str:
    bad = set(seq) - IUPAC_DNA
    if bad:
        raise BioError("not a nucleotide sequence: " + "".join(sorted(bad)))
    return seq


def reverse_complement(seq: str) -> str:
    seq = _nucleotides(seq)
    rna = "U" in seq and "T" not in seq
    out = seq.translate(COMPLEMENT)[::-1]
    return out.replace("T", "U") if rna else out


def complement(seq: str) -> str:
    seq = _nucleotides(seq)
    rna = "U" in seq and "T" not in seq
    out = seq.translate(COMPLEMENT)
    return out.replace("T", "U") if rna else out


def transcribe(seq: str) -> str:
    return _nucleotides(seq).replace("T", "U")


def codon_table(table: int = 1) -> dict[str, str]:
    if table not in TABLE_CHANGES:
        raise BioError(f"genetic code {table} not available: one of {', '.join(map(str, TABLE_CHANGES))}")
    codons = dict(STANDARD)
    codons.update(TABLE_CHANGES[table])
    return codons


def translate_codon(codon: str, codons: dict[str, str]) -> str:
    if codon in codons:
        return codons[codon]
    # An ambiguous codon translates only when every expansion gives the same amino acid
    options = {codons[a + b + c] for a in IUPAC_CLASSES.get(codon[0], "") for b in IUPAC_CLASSES.get(codon[1], "")
               for c in IUPAC_CLASSES.get(codon[2], "")}
    return options.pop() if len(options) == 1 else "X"


def translate(seq: str, table: int = 1, to_stop: bool = False, frame: int = 1) -> str:
    """Protein of the nucleotide sequence from `frame` (1-3 on the given strand; -1..-3 on the reverse one)."""
    dna = _nucleotides(seq).replace("U", "T")
    if frame < 0:
        dna = reverse_complement(dna)
    offset = abs(frame) - 1
    if offset not in (0, 1, 2):
        raise BioError("frame is 1, 2, 3 or -1, -2, -3")
    codons = codon_table(table)
    protein = []
    for i in range(offset, len(dna) - 2, 3):
        amino = translate_codon(dna[i:i + 3], codons)
        if amino == "*" and to_stop:
            break
        protein.append(amino)
    return "".join(protein)


def orfs(seq: str, table: int = 1, min_aa: int = 30, alternative_starts: bool = False,
         circular: bool = False) -> list[dict]:
    """Open reading frames of the six frames (start codon to stop), longest first; 1-based forward coordinates."""
    dna = _nucleotides(seq).replace("U", "T")
    length = len(dna)
    codons = codon_table(table)
    starts = START_CODONS.get(table, ("ATG",)) if alternative_starts else ("ATG",)
    found = []
    for strand in (1, -1):
        template = dna if strand == 1 else reverse_complement(dna)
        scan = template + template[:length - 1] if circular else template
        for offset in range(3):
            i = offset
            while i + 3 <= len(scan) and i < length:
                if scan[i:i + 3] in starts:
                    j = i
                    while j + 3 <= len(scan) and translate_codon(scan[j:j + 3], codons) != "*" and j - i < length:
                        j += 3
                    complete = j + 3 <= len(scan) and translate_codon(scan[j:j + 3], codons) == "*"
                    protein = "".join(translate_codon(scan[k:k + 3], codons) for k in range(i, j, 3))
                    if len(protein) >= min_aa:
                        end = j + 3 if complete else j                       # exclusive, stop codon included
                        if strand == 1:
                            first, last = i + 1, end
                        else:
                            first, last = length - end + 1, length - i
                        found.append({"strand": "+" if strand == 1 else "-", "frame": strand * (offset + 1),
                                      "start": (first - 1) % length + 1, "end": (last - 1) % length + 1,
                                      "length_nt": end - i, "length_aa": len(protein), "complete": complete,
                                      "start_codon": scan[i:i + 3], "protein": protein})
                    i = j + 3                                   # nested starts belong to the same ORF
                else:
                    i += 3
    found.sort(key=lambda o: (-o["length_aa"], o["start"]))
    return found


def gc_content(seq: str) -> dict:
    """GC fraction over the unambiguous bases (A, C, G, T / U); ambiguous ones counted apart."""
    counts = Counter(_nucleotides(seq))
    gc = counts["G"] + counts["C"] + counts["S"]
    determined = sum(counts[c] for c in "ACGTU") + counts["S"] + counts["W"]
    ambiguous = len(seq) - determined
    return {"length": len(seq), "gc_percent": round(100.0 * gc / determined, 3) if determined else None,
            "ambiguous": ambiguous}


def composition(seq: str) -> dict:
    counts = Counter(seq)
    return {letter: {"count": n, "percent": round(100.0 * n / len(seq), 3)} for letter, n in sorted(counts.items())}


def motif_regex(motif: str) -> re.Pattern:
    motif = clean(motif)
    parts = []
    for letter in motif:
        options = IUPAC_CLASSES.get(letter)
        if options is None:
            raise BioError(f"{letter!r} is not an IUPAC nucleotide code")
        parts.append(options if len(options) == 1 else f"[{options}]")
    return re.compile("(?=(" + "".join(parts) + "))")


def find_motif(seq: str, motif: str, circular: bool = False, both_strands: bool = True) -> list[dict]:
    """1-based positions on the forward strand of an IUPAC motif (reverse-strand hits included)."""
    dna = _nucleotides(seq).replace("U", "T")
    pattern = motif_regex(motif.replace("U", "T"))
    size = len(clean(motif))
    length = len(dna)
    scan = dna + dna[:size - 1] if circular else dna
    hits = [{"strand": "+", "start": m.start() + 1, "end": (m.start() + size - 1) % length + 1, "match": m.group(1)}
            for m in pattern.finditer(scan) if m.start() < length]
    if both_strands:
        reverse = reverse_complement(scan)
        for m in pattern.finditer(reverse):
            start = len(scan) - (m.start() + size)                       # 0-based on the forward scan
            if 0 <= start < length:
                hit = {"strand": "-", "start": start + 1, "end": (start + size - 1) % length + 1, "match": m.group(1)}
                if not any(h["start"] == hit["start"] and h["strand"] == "+" and h["match"] ==
                           reverse_complement(hit["match"]) for h in hits):          # palindromes counted once
                    hits.append(hit)
    hits.sort(key=lambda h: (h["start"], h["strand"]))
    return hits


# --- proteins ----------------------------------------------------------------------------------------------------

def _charge(counts: Counter, pH: float, nterm: str, cterm: str) -> float:
    positive = dict(POSITIVE_PK)
    negative = dict(NEGATIVE_PK)
    if nterm in PK_NTERMINAL:
        positive["Nterm"] = PK_NTERMINAL[nterm]
    if cterm in PK_CTERMINAL:
        negative["Cterm"] = PK_CTERMINAL[cterm]
    charged = {"K": counts["K"], "R": counts["R"], "H": counts["H"], "D": counts["D"], "E": counts["E"],
               "C": counts["C"], "Y": counts["Y"], "Nterm": 1, "Cterm": 1}
    plus = sum(charged[a] * (10 ** pk / (10 ** pk + 10 ** pH)) for a, pk in positive.items())
    minus = sum(charged[a] * (10 ** pH / (10 ** pk + 10 ** pH)) for a, pk in negative.items())
    return plus - minus


def isoelectric_point(protein: str) -> float:
    """pI by bisection on the net charge (ExPASy / Biopython pK values), to 0.0001 pH."""
    counts = Counter(protein)
    low, high = 4.05, 12.0
    nterm, cterm = protein[0], protein[-1]
    # widen the bracket as Biopython does
    while _charge(counts, low, nterm, cterm) < 0:
        low -= 1.0
    while _charge(counts, high, nterm, cterm) > 0:
        high += 1.0
    while high - low > 0.0001:
        middle = (low + high) / 2
        if _charge(counts, middle, nterm, cterm) > 0:
            low = middle
        else:
            high = middle
    return round((low + high) / 2, 4)


def protein_properties(protein: str) -> dict:
    protein = clean(protein).rstrip("*")
    if "*" in protein:
        raise BioError("internal stop codon(s) '*' in the protein: give the part to analyse")
    unknown = set(protein) - set(AMINO_ACID_MASS)
    if unknown:
        raise BioError("ambiguous residues not computed: " + "".join(sorted(unknown)))
    counts = Counter(protein)
    mass = sum(AMINO_ACID_MASS[a] for a in protein) - (len(protein) - 1) * WATER
    reduced = counts["W"] * 5500 + counts["Y"] * 1490
    oxidised = reduced + (counts["C"] // 2) * 125
    hydro = [KYTE_DOOLITTLE[a] for a in protein if a in KYTE_DOOLITTLE]
    return {
        "length": len(protein), "molecular_weight_da": round(mass, 4),
        "isoelectric_point": isoelectric_point(protein),
        "extinction_coefficient_280nm": {"cysteines_reduced": reduced, "cystines_formed": oxidised},
        "absorbance_0.1pct_280nm": {"cysteines_reduced": round(reduced / mass, 4) if mass else None,
                                    "cystines_formed": round(oxidised / mass, 4) if mass else None},
        "gravy": round(sum(hydro) / len(hydro), 4) if hydro else None,
        "charged_residues": {"positive_RK": counts["R"] + counts["K"], "negative_DE": counts["D"] + counts["E"]},
        "composition": composition(protein),
        "method": "average masses and pK values of ExPASy ProtParam (as Biopython); extinction at 280 nm in water "
                  "(Pace et al. 1995)",
    }


def dna_mass(seq: str, double_stranded: bool = False, kind: str = "") -> dict:
    """Mass (g/mol) with the 5' monophosphate convention (Biopython molecular_weight)."""
    seq = _nucleotides(seq)
    rna = (kind or ("rna" if "U" in seq and "T" not in seq else "dna")) == "rna"
    weights = RNA_NUCLEOTIDE_MASS if rna else DNA_NUCLEOTIDE_MASS
    letters = seq.replace("T", "U") if rna else seq.replace("U", "T")
    unknown = set(letters) - set(weights)
    if unknown:
        raise BioError("ambiguous bases: the mass is not computed exactly (" + "".join(sorted(unknown)) + ")")

    def single(strand: str) -> float:
        return sum(weights[b] for b in strand) - (len(strand) - 1) * WATER

    mass = single(letters)
    if double_stranded:
        if rna:
            raise BioError("double-stranded mass is computed for DNA only")
        mass += single(reverse_complement(letters))
    return {"length": len(letters), "molecular_weight_g_per_mol": round(mass, 4), "double_stranded": double_stranded,
            "kind": "rna" if rna else "dna",
            "method": "sum of the 5'-monophosphate nucleotide masses minus one water per bond (Biopython convention)"}


# --- melting temperature -----------------------------------------------------------------------------------------

def melting_temperature(seq: str, na_mm: float = 50.0, primer_nm: float = 25.0, target_nm: float = 25.0) -> dict:
    """Nearest-neighbour Tm (degC) of a DNA duplex with its complement; the Wallace rule for comparison."""
    dna = _nucleotides(seq).replace("U", "T")
    if set(dna) - set("ACGT"):
        raise BioError("Tm needs an unambiguous DNA sequence (A, C, G, T)")
    if len(dna) < 2:
        raise BioError("Tm needs at least 2 bases")
    dh = ds = 0.0
    for end in (dna[0], dna[-1]):
        h, s = NN_INIT_AT if end in "AT" else NN_INIT_GC
        dh, ds = dh + h, ds + s
    self_complementary = dna == reverse_complement(dna)
    if self_complementary:
        dh, ds = dh + NN_SYMMETRY[0], ds + NN_SYMMETRY[1]
    for i in range(len(dna) - 1):
        pair = dna[i:i + 2]
        key = f"{pair}/{pair.translate(COMPLEMENT)}"
        if key not in NN_PAIRS:
            reverse = pair[::-1].translate(COMPLEMENT)
            key = f"{reverse}/{reverse.translate(COMPLEMENT)}"
        h, s = NN_PAIRS[key]
        dh, ds = dh + h, ds + s
    na = max(float(na_mm), 0.001) / 1000.0
    ds += 0.368 * (len(dna) - 1) * math.log(na)                       # salt correction (SantaLucia 1998)
    high, low = max(primer_nm, target_nm), min(primer_nm, target_nm)
    k = (primer_nm if self_complementary else high - low / 2.0) * 1e-9
    tm = (1000 * dh) / (ds + GAS_CONSTANT * math.log(k)) - 273.15
    counts = Counter(dna)
    wallace = 2 * (counts["A"] + counts["T"]) + 4 * (counts["G"] + counts["C"])
    return {"tm_nearest_neighbour_c": round(tm, 2), "tm_wallace_c": wallace, "length": len(dna),
            "gc_percent": round(100.0 * (counts["G"] + counts["C"]) / len(dna), 2),
            "dH_kcal_per_mol": round(dh, 3), "dS_cal_per_k_mol": round(ds, 3),
            "conditions": f"Na+ {na_mm:g} mM, oligo {primer_nm:g} nM, target {target_nm:g} nM",
            "method": "nearest neighbour, SantaLucia 1998 unified parameters, salt correction 0.368 (N-1) ln[Na+] "
                      "(Biopython Tm_NN defaults); Wallace 2(A+T)+4(G+C) only for oligos under ~14 nt"}


def tm(seq: str, **conditions) -> float:
    return melting_temperature(seq, **conditions)["tm_nearest_neighbour_c"]


# --- codon usage ---------------------------------------------------------------------------------------------------

def codon_usage(sequences: list[str], table: int = 1) -> dict[str, int]:
    """Codon counts of in-frame coding sequences (incomplete last codons and ambiguous codons left out)."""
    counts: Counter = Counter()
    for seq in sequences:
        dna = _nucleotides(seq).replace("U", "T")
        for i in range(0, len(dna) - 2, 3):
            codon = dna[i:i + 3]
            if set(codon) <= set("ACGT"):
                counts[codon] += 1
    codons = codon_table(table)
    return {codon: counts.get(codon, 0) for codon in sorted(codons)}


def usage_summary(usage: dict[str, int], table: int = 1) -> list[dict]:
    """Per codon: amino acid, count, frequency per thousand, fraction among its synonyms (RSCU-like)."""
    codons = codon_table(table)
    total = sum(usage.values()) or 1
    by_aa: dict[str, int] = {}
    for codon, n in usage.items():
        by_aa[codons[codon]] = by_aa.get(codons[codon], 0) + n
    return [{"codon": codon, "amino_acid": codons[codon], "count": n, "per_thousand": round(1000.0 * n / total, 2),
             "fraction": round(n / by_aa[codons[codon]], 3) if by_aa[codons[codon]] else 0.0}
            for codon, n in sorted(usage.items(), key=lambda kv: (codons[kv[0]], kv[0]))]


def relative_adaptiveness(usage: dict[str, int], table: int = 1) -> dict[str, float]:
    """w = count / count of the most used synonymous codon (Sharp & Li 1987); Met / Trp / stops left out."""
    codons = codon_table(table)
    best: dict[str, int] = {}
    for codon, n in usage.items():
        best[codons[codon]] = max(best.get(codons[codon], 0), n)
    return {codon: (n / best[codons[codon]] if best[codons[codon]] else 0.0) for codon, n in usage.items()
            if codons[codon] not in "*MW"}


def cai(seq: str, usage: dict[str, int], table: int = 1) -> float:
    """Codon Adaptation Index of a coding sequence against a usage table (geometric mean of w; 0 counts as 0.5/max)."""
    weights = relative_adaptiveness(usage, table)
    dna = _nucleotides(seq).replace("U", "T")
    logs = []
    for i in range(0, len(dna) - 2, 3):
        codon = dna[i:i + 3]
        if codon in weights:
            w = weights[codon]
            if w == 0:
                synonyms = [c for c in weights if codon_table(table)[c] == codon_table(table)[codon]]
                top = max(usage[c] for c in synonyms) or 1
                w = 0.5 / top
            logs.append(math.log(w))
    if not logs:
        raise BioError("no codon to score (Met / Trp / stop codons only, or not a coding sequence)")
    return round(math.exp(sum(logs) / len(logs)), 4)


def parse_usage_table(text: str) -> dict[str, int]:
    """
    A codon usage table as text: lines "CODON count" / "CODON,count", or the Kazusa / GCG style "UUU 17.6(714624)"
    (the number in brackets is the count). Codons in RNA letters are accepted.
    """
    usage: dict[str, int] = {}
    for codon, per_thousand, count in re.findall(r"\b([ACGTU]{3})\b[\s,;:]+([\d.]+)(?:\s*\(\s*(\d+)\s*\))?",
                                                 str(text or "").upper()):
        value = float(count) if count else float(per_thousand)
        usage[codon.replace("U", "T")] = usage.get(codon.replace("U", "T"), 0) + int(round(value * (1 if count else
                                                                                                    1000)))
    if len(usage) < 20:
        raise BioError("not a codon usage table (fewer than 20 codons with a number found)")
    return {codon: usage.get(codon, 0) for codon in STANDARD}
