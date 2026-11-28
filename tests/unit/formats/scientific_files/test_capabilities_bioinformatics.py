"""
Bioinformatics: the formats the agent declares are now read in the engine (engine/domains/science/bioinformatics/formats/genomics.py,
dispatched by engine/formats/scientific_files/detect.py as the "genomics" family, so inspect_file / summarize_document / uploads read
them): bigWig / bigBed, .2bit, bedGraph / WIG, GFA, BLAST tabular, HMMER profiles and tables, MultiQC JSON. The small
fixtures are built here byte by byte; the expected values are worked out by hand.
"""

from __future__ import annotations

import gzip
import json
import struct

import pytest

from engine.domains.science.bioinformatics.formats import genomics
from engine.formats.scientific_files.describe import describe, short_description
from engine.formats.scientific_files.detect import genomics_kind, science_family
from engine.formats.scientific_files.textio import Budget


class _Settings:
    scan_mb = 64
    max_records = 1_000_000
    scan_seconds = 10.0
    max_peaks = 5
    plot_px = 400
    preview_px = 256
    thumbnail_px = 256


def _bbi(path, magic, summary=None, bigbed_items=None, autosql=b""):
    """A minimal BBI file: header, chromosome B+ tree (one leaf: chr1 1000, chr2 500), total summary, data count."""
    chrom_tree = 64
    tree = struct.pack("<IIIIQQ", genomics.CHROM_TREE_MAGIC, 256, 4, 8, 2, 0)
    tree += struct.pack("<BBH", 1, 0, 2) + b"chr1" + struct.pack("<II", 0, 1000) + b"chr2" + struct.pack("<II", 1, 500)
    total_summary = chrom_tree + len(tree)
    summary_bytes = struct.pack("<Qdddd", *summary) if summary else b""
    full_data = total_summary + len(summary_bytes)
    data_bytes = struct.pack("<Q", bigbed_items or 0)
    autosql_offset = full_data + len(data_bytes) if autosql else 0
    header = struct.pack("<IHHQQQHHQQI", magic, 4, 0, chrom_tree, full_data, 0, 6 if bigbed_items else 0,
                         3 if bigbed_items else 0, autosql_offset, total_summary if summary else 0, 0)
    header += b"\x00" * (64 - len(header))
    path.write_bytes(header + tree + summary_bytes + data_bytes + (autosql + b"\x00" if autosql else b""))
    return path


def test_bigwig_header_chromosomes_and_summary(tmp_path):
    # 100 bases at value 2 and 100 at value 4: sum 600, sum of squares 2000 -> mean 3, sd sqrt(2000/200 - 9) = 1
    path = _bbi(tmp_path / "signal.bw", genomics.BIGWIG_MAGIC, summary=(200, 2.0, 4.0, 600.0, 2000.0))
    assert science_family(path) == "genomics" and genomics_kind(path) == "bbi"
    text, files = describe(path, _Settings())
    assert files == []
    assert "bigWig file signal.bw" in text and "Chromosomes: 2, total size 1,500 bp: chr1 1,000, chr2 500" in text
    assert "Bases covered: 200" in text and "mean 3," in text and "standard deviation 1" in text


def test_bigbed_items_and_autosql(tmp_path):
    path = _bbi(tmp_path / "peaks.bb", genomics.BIGBED_MAGIC, bigbed_items=42,
                autosql=b'table peaks\n"peaks"\n(string chrom; uint chromStart; uint chromEnd;)')
    text = describe(path, _Settings())[0]
    assert "bigBed file" in text and "Items: 42; fields 6 (BED3 + 3 extra)" in text and "table peaks" in text


def test_not_a_bigwig_is_not_claimed(tmp_path):
    path = tmp_path / "fake.bw"
    path.write_bytes(b"hello world, not a bigwig")
    assert science_family(path) is None


def test_twobit_lengths_gaps_and_masks(tmp_path):
    # chrA: 10 bp, one N block of 3, one mask block of 4; chrB: 8 bp, nothing
    def record(length, n_blocks, masks):
        out = struct.pack("<II", length, len(n_blocks))
        out += b"".join(struct.pack("<I", s) for s, _ in n_blocks) + b"".join(struct.pack("<I", n) for _, n in n_blocks)
        out += struct.pack("<I", len(masks))
        out += b"".join(struct.pack("<I", s) for s, _ in masks) + b"".join(struct.pack("<I", n) for _, n in masks)
        return out + struct.pack("<I", 0) + b"\x00" * ((length + 3) // 4)
    index_size = (1 + 4 + 4) * 2
    first = 16 + index_size
    rec_a = record(10, [(2, 3)], [(0, 4)])
    rec_b = record(8, [], [])
    data = struct.pack("<IIII", genomics.TWOBIT_MAGIC, 0, 2, 0)
    data += bytes([4]) + b"chrA" + struct.pack("<I", first) + bytes([4]) + b"chrB" + struct.pack("<I", first + len(rec_a))
    path = tmp_path / "genome.2bit"
    path.write_bytes(data + rec_a + rec_b)
    text = describe(path, _Settings())[0]
    assert ".2bit sequence file genome.2bit" in text and "2 sequences" in text
    assert "Total length 18 bp; N (gaps) 3 bp (16.67%); soft-masked (repeats) 4 bp (22.22%)" in text
    assert "Longest: chrA 10, chrB 8" in text


def test_bedgraph_and_wig(tmp_path):
    bedgraph = tmp_path / "cov.bedgraph"
    bedgraph.write_text("track type=bedGraph\nchr1\t0\t100\t1.0\nchr1\t100\t300\t4.0\nchr2\t0\t100\t0.5\n")
    text = describe(bedgraph, _Settings())[0]
    # covered 400; weighted mean (100*1 + 200*4 + 100*0.5) / 400 = 950 / 400 = 2.375
    assert "bedGraph coverage track" in text and "Intervals: 3; bases covered 400" in text
    assert "mean weighted by length 2.375" in text and "chr1 2, chr2 1" in text
    wig = tmp_path / "cov.wig.gz"
    wig.write_bytes(gzip.compress(b"fixedStep chrom=chr3 start=1 step=10 span=5\n1\n3\nvariableStep chrom=chr4 span=2\n"
                                  b"50 10\n"))
    assert science_family(wig) == "genomics"
    text = describe(wig, _Settings())[0]
    # spans 5 + 5 + 2 = 12; weighted (5*1 + 5*3 + 2*10) / 12 = 40 / 12
    assert "WIG coverage track" in text and "bases covered 12" in text and "3.33333" in text


def test_gfa_segments_links_n50_gc(tmp_path):
    path = tmp_path / "graph.gfa"
    path.write_text("H\tVN:Z:1.0\nS\ts1\tACGTACGTGG\nS\ts2\t*\tLN:i:30\nS\ts3\tGGCC\n"
                    "L\ts1\t+\ts2\t-\t0M\nL\ts2\t+\ts3\t+\t0M\nP\tp1\ts1+,s2-,s3+\t*\n")
    text = describe(path, _Settings())[0]
    # lengths 10, 30, 4: total 44, N50 30; GC of stored sequences: ACGTACGTGG (6 of 10) + GGCC (4 of 4) = 10 / 14
    assert "version 1.0" in text and "Segments 3; links 2; paths 1" in text
    assert "total 44 bp, N50 30, longest 30, median 10" in text and "71.43%" in text
    assert genomics.n50([5, 5, 5, 5]) == 5 and genomics.n50([]) == 0


def test_blast_tabular(tmp_path):
    rows = ["q1\tsA\t98.50\t200\t3\t0\t1\t200\t11\t210\t1e-80\t350",
            "q1\tsB\t90.00\t180\t18\t1\t5\t185\t1\t180\t2e-40\t160",
            "q2\tsC\t75.00\t100\t25\t2\t1\t100\t1\t100\t0.001\t45.5"]
    path = tmp_path / "hits.tsv"
    path.write_text("# BLASTN 2.15.0+\n" + "\n".join(rows) + "\n")
    assert genomics_kind(path) == "blast"
    text = describe(path, _Settings())[0]
    assert "Hits 3; queries with hits 2; distinct subjects 3" in text
    assert "q1 -> sA (98.5% id, e 1e-80, 350 bits)" in text and "q2 -> sC" in text
    assert "mean 87.83" in text                                      # (98.5 + 90 + 75) / 3
    plain = tmp_path / "table.tsv"
    plain.write_text("name\tvalue\nalpha\t1\nbeta\t2\n")
    assert science_family(plain) is None                             # an ordinary table is not claimed


def test_hmmer_profile_and_table(tmp_path):
    hmm = tmp_path / "pfam.hmm"
    hmm.write_text("HMMER3/f [3.3 | Nov 2019]\nNAME  PF00001\nACC   PF00001.21\nDESC  7tm_1\nLENG  268\nALPH  amino\n"
                   "HMM ...\n//\nHMMER3/f [3.3 | Nov 2019]\nNAME  PF00002\nLENG  250\nALPH  amino\n//\n")
    text = describe(hmm, _Settings())[0]
    assert "Models: 2; alphabets: amino 2" in text and "min 250, median 259, max 268" in text
    assert "PF00001 PF00001.21 (268) 7tm_1" in text
    table = tmp_path / "hits.tblout"
    table.write_text("#                                                               --- full sequence ----\n"
                     "# target name        accession  query name           accession    E-value  score  bias\n"
                     "#------------------- ---------- -------------------- ---------- --------- ------ -----\n"
                     "sp|P1|A              -          PF00001              -            1.2e-30  105.3   0.1\n"
                     "sp|P2|B              -          PF00001              -              0.5    5.0   0.2\n"
                     "# Program:         hmmsearch\n")
    text = describe(table, _Settings())[0]
    assert "--tblout (per sequence)" in text and "from hmmsearch" in text
    assert "Rows 2; targets 2; queries 1; rows with full-sequence E-value <= 1e-5: 1" in text
    assert "sp|P1|A vs PF00001 (E 1.2e-30" in text


def test_multiqc_json(tmp_path):
    path = tmp_path / "multiqc_data.json"
    path.write_text(json.dumps({
        "config_version": "1.21", "report_creation_date": "2026-10-01, 10:00 CEST",
        "report_data_sources": {"FastQC": {}, "Samtools": {}},
        "report_general_stats_data": [{"S1": {"percent_gc": 41.0, "total_sequences": 1000},
                                       "S2": {"percent_gc": 43.0, "total_sequences": 3000}},
                                      {"S3": {"percent_gc": 45.0}}]}))
    text = describe(path, _Settings())[0]
    assert "MultiQC 1.21" in text and "Modules (2): FastQC, Samtools" in text
    assert "Samples in the general statistics: 3" in text
    assert "percent_gc: n 3, min 41, median 43, max 45" in text
    other = tmp_path / "data.json"
    other.write_text("{}")
    assert science_family(other) is None


def test_short_description_and_budget(tmp_path):
    path = tmp_path / "cov.bdg"
    path.write_text("".join(f"chr1\t{i * 10}\t{i * 10 + 10}\t1\n" for i in range(1000)))
    assert short_description(path, _Settings()).startswith("bedGraph coverage track")
    stopped = genomics.describe(path, Budget(max_records=10), "coverage")
    assert "10 read (first 10 records read" in stopped


def test_inspect_file_reads_them(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from tests.unit.domains.humanities.geography.test_geography_agent import context_for, run

    path = tmp_path / "graph.gfa"
    path.write_text("S\ts1\tACGT\nS\ts2\tGG\nL\ts1\t+\ts2\t+\t0M\n")
    context = context_for(services)
    result = run(InspectFileTool(), {"path": str(path)}, context)
    assert result.ok and "GFA assembly graph graph.gfa" in result.output and "N50 4" in result.output


@pytest.mark.parametrize("name", ["notes.txt", "x.wig.bw"])
def test_ordinary_files_not_claimed(tmp_path, name):
    path = tmp_path / name
    path.write_text("just some words\nand more\n")
    assert science_family(path) is None
