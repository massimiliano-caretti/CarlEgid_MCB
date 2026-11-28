"""
The engine package of the Bioinformatics agent (engine/domains/science/bioinformatics), on small fixtures whose expected values were
computed independently (Biopython 1.88, statsmodels, by hand):

  - sequences: translation (genetic codes 1 / 2 / 4 / 6 / 11), reverse complement, ORFs, GC, motifs, protein mass /
    pI / extinction / GRAVY, DNA mass, nearest-neighbour Tm (Biopython Tm_NN), codon usage and CAI;
  - readers: GenBank / EMBL with features and wrapped qualifiers, SnapGene .dna, Sanger .ab1 (ABIF) with Mott
    trimming, Clustal / Stockholm / PHYLIP / Nexus alignments, Newick trees; writers FASTA / GenBank round trip;
  - cloning: restriction sites as Biopython's Restriction module, digests (linear / circular), in-silico PCR with
    tails, primer design re-checked by PCR, Gibson overlaps, Golden Gate overhang checks, codon optimisation;
  - bench: dilutions with units, solutions, DNA moles (NEB), ligation, buffers, ddCt (Livak and Pfaffl), growth
    curves, plate layouts; statistics: p.adjust, Kaplan-Meier + log-rank (statsmodels survdiff), sample sizes;
  - jobs: the free-disk check refuses before starting, provenance with checksums, version lines;
  - the moved readers keep their old import names; the main loop's bioinformatics guide is unchanged.
"""

from __future__ import annotations

import math
import struct

import pytest

from engine.domains.science.bioinformatics import BioError, bench, cloning, records, seqops, stats

GFP = ("ATGGCTAGCAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGTGATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTGAAGG"
       "TGATGCAACATACGGAAAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTTGTCACTACTTTCGGTTATGGTGTTCAATGC"
       "TTTGCGAGATACCCAGATCATATGAAACAGCATGACTTTTTCAAGAGTGCCATGCCCGAAGGTTATGTACAGGAAAGAACTATATTTTTCAAAGATGACGGGAACTA"
       "CAAGACACGTGCTGAAGTCAAGTTTGAAGGTGATACCCTTGTTAATAGAATCGAGTTAAAAGGTATTGATTTTAAAGAAGATGGAAACATTCTTGGACACAAATTGG"
       "AATACAACTATAACTCACACAATGTATACATCATGGCAGACAAACAAAAGAATGGAATCAAAGTTAACTTCAAAATTAGACACAACATTGAAGATGGAAGCGTTCAA"
       "CTAGCAGACCATTATCAACAAAATACTCCAATTGGCGATGGCCCTGTCCTTTTACCAGACAACCATTACCTGTCCACACAATCTGCCCTTTCGAAAGATCCCAACGA"
       "AAAGAGAGACCACATGGTCCTTCTTGAGTTTGTAACAGCTGCTGGGATTACACATGGCATGGATGAACTATACAAATAA")
GFP_PROTEIN = ("MASKGEELFTGVVPILVELDGDVNGHKFSVSGEGEGDATYGKLTLKFICTTGKLPVPWPTLVTTFGYGVQCFARYPDHMKQHDFFKSAMPEGYVQERTIFFKDDGNYKT"
               "RAEVKFEGDTLVNRIELKGIDFKEDGNILGHKLEYNYNSHNVYIMADKQKNGIKVNFKIRHNIEDGSVQLADHYQQNTPIGDGPVLLPDNHYLSTQSALSKDPNEKR"
               "DHMVLLEFVTAAGITHGMDELYK")


# --------------------------------------------------------------------------- #
# Sequences
# --------------------------------------------------------------------------- #

def test_translation_and_genetic_codes():
    assert seqops.translate(GFP, to_stop=True) == GFP_PROTEIN
    assert seqops.translate(GFP, table=11, to_stop=True) == GFP_PROTEIN
    assert seqops.translate("ATGAGAAGGATATGAAAA", table=2) == "M**MWK"
    assert seqops.translate("ATGTGATAA", table=4) == "MW*"
    assert seqops.translate("ATGTAATAG", table=6) == "MQQ"
    assert seqops.translate("ATGNNN") == "MX" and seqops.translate("GCN") == "A"   # 4-fold degenerate: Ala
    assert seqops.translate(seqops.reverse_complement("ATGAAATAG"), frame=-1) == "MK*"
    with pytest.raises(BioError):
        seqops.translate("ATG", table=99)


def test_reverse_complement_iupac_and_rna():
    assert seqops.reverse_complement(GFP)[:40] == "TTATTTGTATAGTTCATCCATGCCATGTGTAATCCCAGCA"
    assert seqops.reverse_complement("ATGCRYN") == "NRYGCAT"
    assert seqops.reverse_complement("AUGC") == "GCAU" and seqops.transcribe("ATG") == "AUG"
    with pytest.raises(BioError):
        seqops.reverse_complement("MKV*")


def test_orfs_on_both_strands_and_circular():
    seq = "CCATGAAATTTGGGTAACCC" + "TTACCCAAATTTCATGG"
    found = seqops.orfs(seq, min_aa=2)
    assert [(o["strand"], o["start"], o["end"], o["protein"]) for o in found] == [
        ("+", 3, 17, "MKFG"), ("-", 21, 35, "MKFG")]
    gfp = seqops.orfs(GFP, min_aa=100)
    assert gfp[0]["protein"] == GFP_PROTEIN and gfp[0]["start"] == 1 and gfp[0]["end"] == len(GFP)
    # an ORF crossing the origin of a circular plasmid
    wrapped = "AAATAG" + "CCC" + "ATGAAACCC"
    linear = next(o for o in seqops.orfs(wrapped, min_aa=3) if o["strand"] == "+")
    assert not linear["complete"] and linear["protein"] == "MKP"            # runs off the end: reported as partial
    circular = next(o for o in seqops.orfs(wrapped, min_aa=3, circular=True) if o["strand"] == "+")
    assert circular["complete"] and circular["protein"] == "MKPK" and (circular["start"], circular["end"]) == (10, 6)


def test_gc_motifs_composition():
    assert seqops.gc_content(GFP)["gc_percent"] == pytest.approx(39.1667, abs=1e-3)
    assert seqops.gc_content("ACGTNN") == {"length": 6, "gc_percent": 50.0, "ambiguous": 2}
    hits = seqops.find_motif("GAATTCAAACCGG", "GAATTC")
    assert [(h["strand"], h["start"]) for h in hits] == [("+", 1)]                     # palindrome counted once
    reverse = seqops.find_motif("AAAGGTCTCAAA", "GAGACC")
    assert [(h["strand"], h["start"], h["end"]) for h in reverse] == [("-", 4, 9)]
    wrapped = seqops.find_motif("GTTTTTTTAC", "ACG", circular=True, both_strands=False)
    assert [(h["start"], h["end"]) for h in wrapped] == [(9, 1)]                          # wraps the origin
    assert not seqops.find_motif("GTTTTTTTAC", "ACG", both_strands=False)


def test_protein_properties_match_protparam():
    result = seqops.protein_properties(GFP_PROTEIN)
    assert result["molecular_weight_da"] == pytest.approx(26911.0471, abs=1e-3)
    assert result["isoelectric_point"] == pytest.approx(5.6705, abs=1e-3)
    assert result["extinction_coefficient_280nm"] == {"cysteines_reduced": 21890, "cystines_formed": 22015}
    assert result["gravy"] == pytest.approx(-0.4987, abs=1e-4)
    with pytest.raises(BioError):
        seqops.protein_properties("MK*VL")


def test_dna_mass_and_melting_temperature():
    assert seqops.dna_mass(GFP)["molecular_weight_g_per_mol"] == pytest.approx(222793.66, abs=0.01)
    assert seqops.dna_mass(GFP, double_stranded=True)["molecular_weight_g_per_mol"] == pytest.approx(444842.4306,
                                                                                                    abs=0.01)
    expected = {"ATGGCTAGCAAAGGAGAAGAAC": (52.4974, 58.8820), "TTATTTGTATAGTTCATCCATGCC": (49.1572, 55.2845),
                "GGTCTCAATGG": (26.7947, 34.9760)}
    for primer, (default, salty) in expected.items():
        assert seqops.tm(primer) == pytest.approx(default, abs=0.01)
        assert seqops.tm(primer, na_mm=100, primer_nm=250, target_nm=250) == pytest.approx(salty, abs=0.01)
    assert seqops.melting_temperature("ACGTACGT")["tm_wallace_c"] == 24
    with pytest.raises(BioError):
        seqops.tm("ACGN")


def test_codon_usage_cai_and_tables():
    usage = seqops.codon_usage(["AAAAAAAAG", "AAA"])
    assert usage["AAA"] == 3 and usage["AAG"] == 1 and len(usage) == 64
    weights = seqops.relative_adaptiveness(usage)
    assert weights["AAA"] == 1.0 and weights["AAG"] == pytest.approx(1 / 3)
    assert seqops.cai("AAAAAG", usage) == pytest.approx(math.sqrt(1 / 3), abs=1e-4)
    parsed = seqops.parse_usage_table("\n".join(f"{c} {i + 1}" for i, c in enumerate(sorted(seqops.STANDARD))))
    assert parsed["AAA"] == 1000 and len(parsed) == 64
    kazusa = seqops.parse_usage_table(" ".join(f"{c.replace('T', 'U')} 10.0({i + 5})"
                                               for i, c in enumerate(sorted(seqops.STANDARD))))
    assert kazusa["AAA"] == 5
    with pytest.raises(BioError):
        seqops.parse_usage_table("AAA 3")


def test_clean_and_limits():
    assert seqops.clean(">x\nacg tn\n10 ggg") == "ACGTNGGG"
    with pytest.raises(BioError, match="max_sequence_chars"):
        seqops.clean("A" * 11, max_chars=10)
    assert seqops.kind_of("ACGU") == "rna" and seqops.kind_of("MKVLA") == "protein"


# --------------------------------------------------------------------------- #
# Readers and writers
# --------------------------------------------------------------------------- #

GENBANK = """LOCUS       pTEST                    150 bp    DNA     circular UNK 01-JAN-1980
DEFINITION  test plasmid with a long description that wraps over more than one
            line.
FEATURES             Location/Qualifiers
     CDS             1..15
                     /gene="abc"
                     /note="a very long note that should wrap across several
                     lines in the flat file"
     promoter        complement(21..60)
                     /label="Plac"
     misc_feature    join(70..80,
                     90..100)
ORIGIN
        1 atgaaatttg ggtaaatgaa atttgggtaa atgaaatttg ggtaaatgaa atttgggtaa
       61 atgaaatttg ggtaaatgaa atttgggtaa atgaaatttg ggtaaatgaa atttgggtaa
      121 atgaaatttg ggtaaatgaa atttgggtaa
//
"""
EMBL = """ID   pTEST; ; circular; DNA; ; UNC; 30 BP.
DE   test plasmid
FT   CDS             1..15
FT                   /gene="abc"
FT   promoter        complement(21..30)
FT                   /label="Plac"
SQ   Sequence 30 BP;
     atgaaatttg ggtaaatgaa atttgggtaa                                        30
//
"""


def test_genbank_and_embl(tmp_path):
    (tmp_path / "p.gb").write_text(GENBANK)
    record = records.read_sequences(tmp_path / "p.gb")[0]
    assert record.name == "pTEST" and record.circular and len(record.seq) == 150
    assert record.description == "test plasmid with a long description that wraps over more than one line."
    cds, promoter, misc = record.features
    assert (cds.start, cds.end, cds.strand, cds.label) == (1, 15, 1, "abc")
    assert cds.qualifiers["note"] == "a very long note that should wrap across several lines in the flat file"
    assert (promoter.start, promoter.end, promoter.strand, promoter.label) == (21, 60, -1, "Plac")
    assert (misc.start, misc.end) == (70, 100)
    (tmp_path / "p.embl").write_text(EMBL)
    embl = records.read_sequences(tmp_path / "p.embl")[0]
    assert embl.circular and len(embl.seq) == 30 and [f.label for f in embl.features] == ["abc", "Plac"]
    assert embl.features[1].strand == -1


def test_genbank_writer_round_trip(tmp_path):
    original = records.Record("construct", GFP, "GFP construct", True,
                              [records.Feature("CDS", 1, len(GFP), 1, "", {"label": "GFP"}),
                               records.Feature("primer_bind", 10, 30, -1, "", {"label": "rev"})])
    (tmp_path / "c.gb").write_text(records.genbank_text(original))
    back = records.read_sequences(tmp_path / "c.gb")[0]
    features = [f for f in back.features if f.type != "source"]
    assert back.seq == GFP and back.circular and [(f.start, f.end, f.strand, f.label) for f in features] == [
        (1, len(GFP), 1, "GFP"), (10, 30, -1, "rev")]
    fasta = records.fasta_text([records.Record("a", "ACGT" * 30, "desc")])
    assert fasta.startswith(">a desc\n") and records.parse_fasta(fasta)[0].seq == "ACGT" * 30


def _snapgene(seq: str, circular: bool) -> bytes:
    def packet(kind: int, body: bytes) -> bytes:
        return bytes([kind]) + struct.pack(">I", len(body)) + body
    cookie = packet(0x09, b"SnapGene" + struct.pack(">HHH", 1, 15, 19))
    dna = packet(0x00, bytes([0x01 if circular else 0x00]) + seq.encode())
    features = packet(0x0A, b'<Features><Feature name="GFP" type="CDS" directionality="1"><Segment range="1-30"/>'
                            b'</Feature><Feature name="ori" type="rep_origin" directionality="2"><Segment '
                            b'range="40-60"/></Feature></Features>')
    return cookie + dna + features


def test_snapgene_reader(tmp_path):
    path = tmp_path / "p.dna"
    path.write_bytes(_snapgene(GFP[:120], True))
    record = records.read_sequences(path)[0]
    assert record.seq == GFP[:120] and record.circular and record.format == "snapgene"
    assert [(f.label, f.start, f.end, f.strand) for f in record.features] == [("GFP", 1, 30, 1), ("ori", 40, 60, -1)]
    (tmp_path / "bad.dna").write_bytes(b"not snapgene")
    with pytest.raises(BioError):
        records.read_sequences(tmp_path / "bad.dna")


def _abif(bases: str, qualities: list[int], sample: str) -> bytes:
    """A minimal ABIF file: header + directory with PBAS2, PCON2, SMPL1 (pString), RUND1."""
    entries, data = [], b""
    offset = 128

    def add(name: bytes, number: int, kind: int, size: int, payload: bytes):
        nonlocal data
        count = len(payload) // size
        if len(payload) <= 4:
            entries.append(struct.pack(">4sihhii", name, number, kind, size, count, len(payload))
                           + payload.ljust(4, b"\x00") + b"\x00" * 4)
        else:
            entries.append(struct.pack(">4sihhiii", name, number, kind, size, count, len(payload),
                                       offset + len(data)) + b"\x00" * 4)
            data += payload

    add(b"PBAS", 2, 2, 1, bases.encode())
    add(b"PCON", 2, 2, 1, bytes(qualities))
    add(b"SMPL", 1, 18, 1, bytes([len(sample)]) + sample.encode())
    add(b"RUND", 1, 10, 4, struct.pack(">hbb", 2024, 5, 17))
    directory = offset + len(data)
    header = b"ABIF" + struct.pack(">h", 101) + struct.pack(">4sihhiii", b"tdir", 1, 1023, 28, len(entries),
                                                             28 * len(entries), directory) + b"\x00" * 4
    return header.ljust(offset, b"\x00") + data + b"".join(entries)


def test_abif_trace_reader_and_trimming(tmp_path):
    bases = "NNACGTACGTACGTACGTACGTNN"
    qualities = [5, 5] + [40] * 20 + [3, 3]
    path = tmp_path / "read.ab1"
    path.write_bytes(_abif(bases, qualities, "sample_7"))
    record = records.read_sequences(path)[0]
    assert record.seq == bases and record.name == "sample_7"
    assert record.extra["run_date"] == "2024-05-17" and record.extra["q20_bases"] == 20
    assert record.extra["trimmed_region"] == "3-22" and record.extra["trimmed_length"] == 20
    assert records.mott_trim([40] * 5) == (0, 5)
    (tmp_path / "x.ab1").write_bytes(b"XXXX" + b"\x00" * 40)
    with pytest.raises(BioError):
        records.read_sequences(tmp_path / "x.ab1")


def test_alignment_formats_and_statistics(tmp_path):
    clustal = "CLUSTAL W (1.83)\n\nseq1 ACGT-A\nseq2 ACGTTA\nseq3 ACCTTA\n     ** * *\n\nseq1 GG\nseq2 GG\nseq3 GC\n"
    stockholm = "# STOCKHOLM 1.0\n#=GF ID test\nseq1 ACGT-AGG\nseq2 ACGTTAGG\nseq3 ACCTTAGC\n//\n"
    phylip = "3 8\nseq1 ACGT-AGG\nseq2 ACGTTAGG\nseq3 ACCTTAGC\n"
    interleaved = "3 8\nseq1 ACGT\nseq2 ACGT\nseq3 ACCT\n\n-AGG\nTAGG\nTAGC\n"
    nexus = ("#NEXUS\nbegin data;\ndimensions ntax=3 nchar=8;\nformat datatype=dna gap=-;\nmatrix\n"
             "seq1 ACGT-AGG\n'seq 2' ACGTTAGG\nseq3 ACCTTAGC\n;\nend;\n")
    for name, text in (("a.aln", clustal), ("a.sto", stockholm), ("a.phy", phylip), ("b.phy", interleaved),
                       ("a.nex", nexus)):
        (tmp_path / name).write_text(text)
        aligned = records.read_alignment(tmp_path / name)
        assert [r.seq for r in aligned] == ["ACGT-AGG", "ACGTTAGG", "ACCTTAGC"], name
    stats_ = records.alignment_stats(records.read_alignment(tmp_path / "a.aln"))
    # columns 1,2,4,6,7 identical in all three; pairwise identities 100 (7/7), 71.43 (5/7), 75 (6/8): mean 82.14
    assert stats_["conserved_columns"] == 5 and stats_["columns_with_gaps"] == 1
    assert stats_["mean_pairwise_identity_percent"] == pytest.approx(82.14, abs=0.01)
    assert stats_["consensus_majority"] == "ACGTTAGG"
    with pytest.raises(BioError):
        records.alignment_stats([records.Record("a", "AC"), records.Record("b", "ACG")])


def test_newick_reader():
    tree = records.parse_newick("((A:0.1,B:0.2)90:0.3,('C d':0.1,D:0.4)80:0.2,E:1);")
    assert tree["leaves"] == 5 and tree["leaf_names"] == ["A", "B", "C d", "D", "E"]
    assert tree["total_branch_length"] == pytest.approx(2.3) and tree["node_supports"] == [90.0, 80.0]
    assert tree["rooted_hint"].startswith("unrooted")
    assert records.parse_newick("((A,B),(C,D));")["rooted_hint"] == "binary root"
    for bad in ("((A,B);", "(A,B)"):
        with pytest.raises(BioError):
            records.parse_newick(bad)


# --------------------------------------------------------------------------- #
# Cloning
# --------------------------------------------------------------------------- #

def test_restriction_sites_match_biopython():
    # Biopython Restriction .search(): 1-based first base after the top-strand cut
    expected = {"EcoRI": [], "NcoI": [170], "BsaI": [642], "HindIII": [], "NheI": [5], "HinfI": [369, 483]}
    for name, positions in expected.items():
        for circular in (False, True):
            cuts = [h["cut_after"] + 1 for h in cloning.cut_sites(GFP, cloning.enzyme(name), circular)
                    if h.get("cut_after") is not None]
            assert cuts == positions, (name, circular)
    mapped = cloning.restriction_map(GFP, ["NcoI", "NheI", "EcoRI"])
    assert mapped["cutters"]["single"] == ["NcoI", "NheI"] and mapped["cutters"]["none"] == ["EcoRI"]
    assert mapped["enzymes"]["NcoI"]["overhang"] == "5' 4 nt"
    assert cloning.enzyme("PstI").overhang == -4 and cloning.enzyme("EcoRV").overhang == 0
    custom = cloning.restriction_map("AAAGGGCCCTTT", [], custom=[{"name": "MyE", "site": "GGGCCC", "top_cut": 3}])
    assert custom["enzymes"]["MyE"]["cuts"] == 1
    with pytest.raises(BioError):
        cloning.enzyme("NotAnEnzyme")


def test_digests_linear_and_circular():
    linear = cloning.digest(GFP, ["NcoI", "NheI"])
    assert sorted(f["size"] for f in linear["fragments"]) == sorted([4, 165, len(GFP) - 169])
    circular = cloning.digest(GFP, ["NcoI", "NheI"], circular=True)
    assert sorted(f["size"] for f in circular["fragments"]) == sorted([165, len(GFP) - 165])
    single = cloning.digest(GFP, ["NcoI"], circular=True)
    assert [f["size"] for f in single["fragments"]] == [len(GFP)]
    uncut = cloning.digest(GFP, ["EcoRI"], circular=True)
    assert uncut["cuts"] == [] and "uncut" in uncut["note"]


def test_in_silico_pcr_with_tails_and_mismatches():
    forward = "GGGGAATTC" + GFP[:20]
    reverse = seqops.reverse_complement(GFP[-22:])
    result = cloning.pcr(GFP, forward, reverse, anneal_length=20)
    assert result["products"][0]["size"] == len(GFP) + 9
    assert result["products"][0]["sequence"] == "GGGGAATTC" + GFP
    mutated = GFP[:3] + ("T" if GFP[3] != "T" else "A") + GFP[4:20]
    assert not cloning.pcr(GFP, mutated, reverse)["products"]
    assert cloning.pcr(GFP, mutated, reverse, max_mismatches=1)["products"]
    swapped = cloning.pcr(GFP, reverse, GFP[:20])
    assert not swapped["products"] and "orientation" in swapped["note"]


def test_primer_design_products_check_out():
    design = cloning.design_primers(GFP, 300, 400, pairs=3)
    assert design["pairs"] and design["designer"].startswith("CarlEgid built-in")
    for pair in design["pairs"]:
        forward, reverse = pair["forward"], pair["reverse"]
        assert forward["end"] < 300 and reverse["start"] > 400
        assert 57 <= forward["tm_c"] <= 63 and 57 <= reverse["tm_c"] <= 63
        assert abs(forward["tm_c"] - reverse["tm_c"]) <= 3
        product = cloning.pcr(GFP, forward["sequence"], reverse["sequence"])["products"]
        assert product and product[0]["size"] == pair["product_size"]
    report = cloning.primer_report("ATGGCTAGCAAAGGAGAAGAAC")
    assert report["tm_c"] == pytest.approx(52.50, abs=0.01) and report["three_prime_base"] == "C"


def test_primer3_boulder_io():
    text = cloning.primer3_input("ACGT" * 50, 50, 80, 2, {"min_tm": 55})
    assert "SEQUENCE_TARGET=50,31" in text and "PRIMER_MIN_TM=55" in text and text.endswith("=\n")
    output = ("PRIMER_PAIR_NUM_RETURNED=1\nPRIMER_LEFT_0=10,20\nPRIMER_LEFT_0_SEQUENCE=ACGTACGTACGTACGTACGT\n"
              "PRIMER_LEFT_0_TM=60.1\nPRIMER_LEFT_0_GC_PERCENT=50.0\nPRIMER_RIGHT_0=150,20\n"
              "PRIMER_RIGHT_0_SEQUENCE=TTTTACGTACGTACGTACGT\nPRIMER_RIGHT_0_TM=59.8\nPRIMER_RIGHT_0_GC_PERCENT=40.0\n"
              "PRIMER_PAIR_0_PRODUCT_SIZE=141\nPRIMER_PAIR_0_PENALTY=0.5\n=\n")
    parsed = cloning.parse_primer3_output(output)
    assert parsed["designer"] == "primer3" and parsed["pairs"][0]["forward"]["position"] == 11
    assert parsed["pairs"][0]["product_size"] == 141
    with pytest.raises(BioError):
        cloning.parse_primer3_output("PRIMER_ERROR=bad template\n=\n")


def test_gibson_assembly_overlaps():
    parts = [{"name": "vector", "sequence": GFP[:300]}, {"name": "insert", "sequence": GFP[300:600]},
             {"name": "tail", "sequence": GFP[600:]}]
    plan = cloning.gibson(parts, circular=True, overlap=30)
    assert plan["construct_length"] == len(GFP) and len(plan["junctions"]) == 3
    first = plan["junctions"][0]
    assert first["overlap"] == GFP[285:315] and first["unique_in_construct"]
    insert_primers = plan["primers"][1]
    assert insert_primers["forward"].startswith(GFP[285:300]) and GFP[300:318] in insert_primers["forward"]
    assert insert_primers["reverse"].startswith(seqops.reverse_complement(GFP[600:615]))
    # the products of the primers overlap by exactly the planned 30 nt
    product_vector = cloning.pcr(GFP[:300], plan["primers"][0]["forward"], plan["primers"][0]["reverse"],
                                 anneal_length=18)["products"][0]["sequence"]
    product_insert = cloning.pcr(GFP[300:600], insert_primers["forward"], insert_primers["reverse"],
                                 anneal_length=18)["products"][0]["sequence"]
    assert product_vector[-30:] == product_insert[:30] == first["overlap"]
    with pytest.raises(BioError):
        cloning.gibson(parts, overlap=5)


def test_golden_gate_checks():
    plan = cloning.golden_gate([GFP[:300], GFP[300:]], "BsaI")
    assert plan["overhang_length"] == 4 and plan["spacer_nt"] == 1
    assert [o["overhang"] for o in plan["overhangs"]] == [GFP[296:300], GFP[-4:]]
    assert plan["primers"][1]["forward"].startswith("GCGCGGTCTCA" + GFP[296:300] + GFP[300:310])
    assert any("internal BsaI" in p for p in plan["problems"])               # GFP has a BsaI site at 637
    palindromic = cloning.golden_gate(["ACGTAAAATTTTCCCCGGGGAAAAAGATC", "TTTTCCCCGGGGAAAATTTTCCCCGGGGAAA" + "AATT"],
                                      "BsaI")
    assert any("palindromic" in p for p in palindromic["problems"])
    with pytest.raises(BioError):
        cloning.golden_gate([GFP[:100], GFP[100:200]], "EcoRI")


def test_codon_optimisation():
    usage = {codon: 0 for codon in seqops.STANDARD}
    usage.update({"AAA": 10, "AAG": 90, "GAA": 80, "GAG": 20, "ATG": 5, "TTC": 50, "TTT": 50, "TAA": 1})
    result = cloning.codon_optimise("MKEF", usage)
    assert result["optimised_cds"] == "ATGAAGGAATTC" and result["check_translation"]
    assert result["cai_optimised"] == 1.0
    avoided = cloning.codon_optimise("MKEF", usage, avoid=["GAATTC"])
    assert "GAATTC" not in avoided["optimised_cds"] and avoided["check_translation"] and avoided["site_changes"]
    from_dna = cloning.codon_optimise("ATGAAAGAGTTTTAA", usage)
    assert from_dna["optimised_cds"].endswith("TAA") and from_dna["cai_original"] < from_dna["cai_optimised"]
    weighted = cloning.codon_optimise("MKKKKKKKKKK", usage, strategy="weighted", seed=3)
    assert weighted == cloning.codon_optimise("MKKKKKKKKKK", usage, strategy="weighted", seed=3)


# --------------------------------------------------------------------------- #
# Bench and statistics
# --------------------------------------------------------------------------- #

def test_dilutions_and_solutions():
    assert bench.dilution(c1="10 mM", c2="100 uM", v2="1 mL") == {
        "v1": "10 µL", "diluent_volume": "990 µL", "formula": "C1 x V1 = C2 x V2",
        "given": {"c1": "10 mM", "c2": "100 uM", "v2": "1 mL"}}
    assert bench.dilution(c1="1 M", v1="2 mL", c2="20 mM")["v2"] == "100 mL"
    assert bench.dilution(c1="10 mg/mL", v1="5 uL", v2="50 uL")["c2"] == "1 mg/mL"
    assert bench.dilution(c1="10 mM", c2="1 mg/mL", v2="1 mL", mw=200)["v1"] == "500 µL"     # 10 mM = 2 mg/mL
    with pytest.raises(BioError):
        bench.dilution(c1="1 mM", c2="10 mM", v2="1 mL")
    with pytest.raises(BioError):
        bench.dilution(c1="1 mM", v2="1 mL")
    assert bench.solution("500 mL", "150 mM", mw=58.44)["grams"] == pytest.approx(4.383)
    assert bench.solution("1 L", "2 %")["grams"] == pytest.approx(20.0)
    assert bench.solution("100 mL", mass="1 g", mw=100)["molarity"] == "100 mM"
    serial = bench.serial_dilution("1 mM", 10, 3, "1 mL")
    assert [r["concentration"] for r in serial["rows"]] == ["1 mM", "0.1 mM", "0.01 mM", "0.001 mM"]
    assert serial["rows"][1]["transfer_from_previous"] == "100 µL" and serial["rows"][1]["diluent"] == "900 µL"


def test_nucleic_acids_ligation_buffer():
    dna = bench.nucleic_acid(3000, "dsDNA", mass="100 ng")
    assert dna["molecular_weight_g_per_mol"] == pytest.approx(3000 * 617.96 + 36.04)
    assert dna["pmol"] == pytest.approx(100e-9 / (3000 * 617.96 + 36.04) * 1e12, abs=1e-6)
    assert bench.nucleic_acid(20, "ssDNA", moles="1 pmol")["mass_ng"] == pytest.approx((20 * 308.97 + 18.02) / 1000, abs=1e-4)
    assert bench.ligation(3000, 1000, "50 ng", 3)["insert_mass_ng"] == pytest.approx(50.0)
    recipe = bench.buffer("1 L", [{"name": "Tris", "final": "50 mM", "stock": "1 M"},
                                  {"name": "NaCl", "final": "150 mM", "mw": 58.44}])
    assert recipe["recipe"][0]["add"] == "50 mL" and recipe["recipe"][1]["weigh"] == "8.766 g"
    with pytest.raises(BioError):
        bench.buffer("1 L", [{"name": "x", "final": "2 M", "stock": "1 M"}])


def test_ddct_livak_and_pfaffl():
    rows = [{"sample": "ctrl", "gene": "ACTB", "ct": 18.0}, {"sample": "ctrl", "gene": "ACTB", "ct": 18.2},
            {"sample": "ctrl", "gene": "X", "ct": 25.0}, {"sample": "ctrl", "gene": "X", "ct": 25.2},
            {"sample": "trt", "gene": "ACTB", "ct": 18.1}, {"sample": "trt", "gene": "X", "ct": 23.1},
            {"sample": "trt", "gene": "X", "ct": "Undetermined"}]
    livak = bench.ddct(rows, "ACTB", "ctrl")
    treated = next(r for r in livak["results"] if r["sample"] == "trt")
    assert livak["method"].startswith("Livak") and treated["delta_delta_ct"] == pytest.approx(-2.0)
    assert treated["fold_change"] == pytest.approx(4.0) and livak["wells_without_ct"] == 1
    pfaffl = bench.ddct(rows, "ACTB", "ctrl", efficiencies={"X": 95, "ACTB": 2.0})
    treated = next(r for r in pfaffl["results"] if r["sample"] == "trt")
    assert pfaffl["method"].startswith("Pfaffl") and treated["fold_change"] == pytest.approx(1.95 ** 2.0 / 2 ** 0.0,
                                                                                               rel=1e-4)
    with pytest.raises(BioError):
        bench.ddct(rows, "GAPDH", "ctrl")


def test_plate_layouts():
    plate = bench.plate_layout(["s1", "s2"], 3, 96, controls=["neg"])
    assert plate["wells_used"] == 9 and plate["grid"].splitlines()[1].startswith("A\tneg\tneg\tneg\ts1")
    assert plate["csv"].splitlines()[1] == "A1,neg"
    by_column = bench.plate_layout(["s1"], 2, 96, by="column")
    assert "A1,s1" in by_column["csv"] and "B1,s1" in by_column["csv"]
    random_a = bench.plate_layout([f"s{i}" for i in range(10)], 3, 384, randomise=True, seed=5)
    assert random_a == bench.plate_layout([f"s{i}" for i in range(10)], 3, 384, randomise=True, seed=5)
    edges = bench.plate_layout(["s1"], 1, 96, skip_edges=True)
    assert "B2,s1" in edges["csv"]
    with pytest.raises(BioError):
        bench.plate_layout([f"s{i}" for i in range(40)], 3, 96)


P_VALUES = [0.01, 0.04, 0.03, 0.005, 0.2, 0.5, 0.049]


@pytest.mark.parametrize("method, expected", [
    ("bonferroni", [0.07, 0.28, 0.21, 0.035, 1.0, 1.0, 0.343]),
    ("holm", [0.06, 0.16, 0.15, 0.035, 0.4, 0.5, 0.16]),
    ("hochberg", [0.06, 0.147, 0.147, 0.035, 0.4, 0.5, 0.147]),
    ("BH", [0.035, 0.0686, 0.0686, 0.035, 0.23333333, 0.5, 0.0686]),
    ("fdr_by", [0.09075, 0.17787, 0.17787, 0.09075, 0.605, 1.0, 0.17787]),
])
def test_p_adjust_matches_statsmodels(method, expected):
    assert stats.p_adjust(P_VALUES, method)["adjusted"] == pytest.approx(expected, abs=1e-6)


def test_kaplan_meier_and_log_rank_match_statsmodels():
    times = [5, 6, 6, 2.5, 4, 4, 10, 12, 3, 7, 8, 9, 1, 15]
    events = [1, 0, 1, 1, 1, 0, 1, 0, 1, 1, 1, 0, 1, 1]
    two = stats.kaplan_meier(times, events, ["a"] * 7 + ["b"] * 7)
    assert two["log_rank"]["chi_square"] == pytest.approx(0.97586, abs=1e-4)
    assert two["log_rank"]["p_value"] == pytest.approx(0.32322306, abs=1e-7)
    curve = two["curves"]["a"]
    assert [r["survival"] for r in curve["table"][:2]] == pytest.approx([0.857143, 0.714286], abs=1e-6)
    assert [r["std_err"] for r in curve["table"][:2]] == pytest.approx([0.13226, 0.170747], abs=1e-5)
    assert curve["median_survival"] == 6.0
    three = stats.log_rank(times, events, ["a"] * 5 + ["b"] * 5 + ["c"] * 4)
    assert three["chi_square"] == pytest.approx(3.00344, abs=1e-4) and three["df"] == 2
    assert three["p_value"] == pytest.approx(0.22274656, abs=1e-7)
    assert stats.chi2_sf(3.84, 1) == pytest.approx(0.0500435, abs=1e-7)
    assert stats.chi2_sf(50, 3) == pytest.approx(7.98918e-11, rel=1e-4)
    with pytest.raises(BioError):
        stats.kaplan_meier([1, 2], [1])


def test_sample_sizes():
    means = stats.sample_size("two_means", effect_size=0.5)
    assert means["n_group_1"] == 64 and means["total"] == 128                 # exact t-test: 63.77 -> 64
    assert stats.sample_size("two_means", delta=5, sd=10)["n_group_1"] == 64
    assert stats.sample_size("two_proportions", p1=0.3, p2=0.5)["n_group_1"] == 93
    assert stats.sample_size("paired", effect_size=0.5)["n"] == 34
    with pytest.raises(BioError):
        stats.sample_size("two_means")


# --------------------------------------------------------------------------- #
# Jobs
# --------------------------------------------------------------------------- #

def test_disk_check_relative_to_inputs(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from engine.domains.science.bioinformatics import jobs
    from engine.core.settings import BioinformaticsSettings

    data = tmp_path / "reads.fastq"
    data.write_bytes(b"@r\nACGT\n+\nIIII\n" * 1000)
    settings = SimpleNamespace(bioinformatics=BioinformaticsSettings(disk_factor=3.0, min_free_gb=0.0))
    usage = SimpleNamespace(free=3 * data.stat().st_size + 10, total=0, used=0)
    monkeypatch.setattr(jobs.shutil, "disk_usage", lambda path: usage)
    assert jobs.disk_check([data], tmp_path / "out", settings)["ok"]
    usage.free = 3 * data.stat().st_size - 10
    refused = jobs.disk_check([data], tmp_path / "out", settings)
    assert not refused["ok"] and "needed" in refused["text"]
    floor = SimpleNamespace(bioinformatics=BioinformaticsSettings(disk_factor=0.0, min_free_gb=1.0))
    usage.free = 1024 ** 3 - 1
    assert not jobs.disk_check([data], tmp_path / "out", floor)["ok"]


def test_provenance_and_versions(tmp_path):
    from engine.domains.science.bioinformatics import jobs

    data = tmp_path / "a.fa"
    data.write_text(">a\nACGT\n")
    entry = jobs.file_fingerprint(data)
    import hashlib
    assert entry["sha256"] == hashlib.sha256(b">a\nACGT\n").hexdigest() and entry["bytes"] == 8
    first = jobs.write_provenance(tmp_path, {"program": "x"})
    second = jobs.write_provenance(tmp_path, {"program": "y"})
    assert first.name == "provenance.json" and second.name == "provenance_2.json"
    assert jobs.version_line("Program: samtools\nVersion 1.21 (using htslib 1.21)\n") == "Version 1.21 (using htslib 1.21)"
    assert jobs.version_line("") == "not reported"
    folder = jobs.free_folder(tmp_path, "bio_mafft")
    assert jobs.free_folder(tmp_path, "bio_mafft").name == "bio_mafft_2" and folder.is_dir()
    with pytest.raises(BioError):
        jobs.program("rm")


# --------------------------------------------------------------------------- #
# What moved
# --------------------------------------------------------------------------- #

def test_moved_readers_keep_their_old_names():
    import engine.domains.science.bioinformatics.formats.sequences as new
    import engine.formats.scientific_files.sequences as old
    from engine.formats.scientific_files.alignments import describe as alignments_describe
    from engine.formats.scientific_files.structures import short_description

    assert old is new
    import engine.domains.science.bioinformatics.formats.alignments as new_alignments
    import engine.domains.science.bioinformatics.formats.structures as new_structures
    assert alignments_describe is new_alignments.describe and short_description is new_structures.short_description


def test_main_loop_bioinformatics_guide_unchanged():
    from engine.domains.framework import checks as domain_checks, playbooks as domain_playbooks
    from engine.domains.science.bioinformatics import guide

    playbook = domain_playbooks.BY_KEY["bioinformatics"]
    assert playbook.triggers.pattern == "|".join(guide.TRIGGERS) and playbook.extensions == guide.EXTENSIONS
    assert playbook.steps[0].text.startswith("Single-cell (scanpy + AnnData): QC first")
    assert playbook.steps[-1].needs == () and len(playbook.steps) == 12
    assert domain_checks.BIO_PROGRAMS is guide.PROGRAMS
    assert domain_playbooks.detect_domains("run DESeq2 on my RNA-seq counts") == ["bioinformatics"]
    text = domain_playbooks.render("bioinformatics", frozenset({"py:scanpy", "bin:samtools"}))
    assert "Single-cell (scanpy + AnnData)" in text and "Bulk RNA-seq: raw counts" in text
