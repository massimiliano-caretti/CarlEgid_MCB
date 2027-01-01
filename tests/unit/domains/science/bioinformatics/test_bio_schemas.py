"""The bioinformatics tools' schemas are their real contract under strict validation (catalogues: tool_specs.py)."""

from __future__ import annotations

from engine.domains.science.bioinformatics.jobs import environment_yaml
from engine.domains.science.bioinformatics.tools import (
    BioAnalysisTool, BioCloningTool, BioExportTool, BioLabTool, BioQuickTool, BioReadTool, BioRunTool,
    BioSequenceTool, BioStatsTool)
from engine.tools.framework.arguments import tool_argument_check
from engine.tools.framework.operations import operation_specs


def violations(tool, arguments):
    return tool_argument_check(tool, arguments, True).violations


def test_every_operation_has_a_catalogue_entry():
    for tool in (BioSequenceTool(), BioCloningTool(), BioLabTool(), BioStatsTool(), BioExportTool(),
                 BioAnalysisTool()):
        assert set(operation_specs(tool)) == set(tool.input_schema["properties"]["operation"]["enum"]), tool.name
        assert set(operation_specs(tool)) == set(getattr(tool, "OPERATIONS", operation_specs(tool))), tool.name


def test_sequence_and_cloning_calls():
    assert violations(BioSequenceTool(), {"operation": "translate", "sequence": "ATGGCC",
                                          "args": {"table": "11", "frame": -1}}) == []
    assert violations(BioSequenceTool(), {"operation": "translate", "sequence": "ATG",
                                          "args": {"table": 0, "frame": 0}}) == []          # 0 falls back to 1
    assert violations(BioSequenceTool(), {"operation": "find_motif", "sequence": "ATG", "args": {}})   # motif
    assert violations(BioCloningTool(), {"operation": "gibson", "args": {"fragments": [
        "ATGCATGC", {"name": "insert", "sequence": "GGGCCC"}, {"path": "vector.gb"}]}}) == []
    assert violations(BioCloningTool(), {"operation": "pcr", "path": "t.gb", "args": {"forward": "ATG"}})
    assert violations(BioQuickTool(), {"operation": "gc", "sequence": "ATGC"}) == []


def test_lab_and_stats_take_the_function_arguments_only():
    assert violations(BioLabTool(), {"operation": "dilution", "args": {"c1": "10 mM", "c2": "1 mM",
                                                                       "v2": "1 mL"}}) == []
    assert violations(BioLabTool(), {"operation": "dilution", "args": {"c1": "10 mM", "volume": "1 mL"}})
    assert violations(BioLabTool(), {"operation": "plate_layout", "args": {"samples": ["a", "b"],
                                                                           "plate": "384"}}) == []
    assert violations(BioStatsTool(), {"operation": "p_adjust", "args": {"p_values": [0.01, 0.04],
                                                                         "method": "BH"}}) == []
    assert violations(BioStatsTool(), {"operation": "p_adjust", "args": {"method": "BH"}})       # p_values


def test_export_analysis_and_run():
    assert violations(BioExportTool(), {"operation": "environment", "args": {"programs": ["samtools"]}}) == []
    assert violations(BioExportTool(), {"operation": "workflow", "args": {"kind": "snakemake"}})       # text
    assert violations(BioAnalysisTool(), {"operation": "deseq2", "args": {"counts": "c.csv"}})         # metadata
    assert violations(BioAnalysisTool(), {"operation": "heatmap", "args": {"path": "t.csv", "top": 50},
                                          "seed": 3}) == []
    assert violations(BioRunTool(), {"program": "samtools", "args": ["flagstat", "a.bam"],
                                     "inputs": "a.bam"}) == []
    assert violations(BioRunTool(), {"program": "rm", "args": ["-rf", "x"]})


def test_values_the_code_falls_back_on_pass():
    assert violations(BioAnalysisTool(), {"operation": "heatmap", "args": {"path": "t.csv", "format": "jpg"}}) == []
    assert violations(BioAnalysisTool(), {"operation": "pairwise_align", "args": {"a": "ACGT", "b": "ACGA",
                                                                                  "mode": "semi", "kind": "dna"}}) == []
    assert violations(BioAnalysisTool(), {"operation": "tree", "args": {"path": "a.fasta", "method": "ml"}}) == []
    assert violations(BioCloningTool(), {"operation": "design_primers", "sequence": "ACGT" * 100,
                                         "args": {"designer": "auto"}}) == []
    assert violations(BioCloningTool(), {"operation": "codon_optimise", "args": {"protein": "MK", "usage_table": "AAA 1",
                                                                                 "strategy": "frequent"}}) == []
    assert violations(BioExportTool(), {"operation": "workflow", "args": {"kind": "nf", "text": "x"}}) == []
    assert violations(BioReadTool(), {"path": "a.gb", "kind": "genbank"}) == []
    assert violations(BioLabTool(), {"operation": "plate_layout", "args": {"samples": ["a"], "plate": 100}})


def test_environment_file_pins_no_versions():
    text = environment_yaml({"programs": ["blastn", "samtools"], "python": "3.12"})
    assert "  - blast\n" in text and "  - samtools\n" in text and "python=3.12" in text
