"""
The computed parts of the social-science agent (engine/domains/humanities/social_science), on small fixtures whose expected values are
computed independently here (math.comb sums, closed forms, hand counts):

  - exact hypergeometric tails, v-tests, Lafon specificities, chi-square survival;
  - IRaMuTeQ corpora: parse / check (errors with lines), write, build from rows / documents / transcripts,
    anonymisation with a separate mapping;
  - textometry: lexicon, specificities, concordance, repeated segments;
  - factorial analyses: CA (inertia = chi2 / n), MCA (inertia = (J - Q) / Q, v-tests), PCA (inertia = number of
    variables), Ward (known merges), the HCPC cut, catdes description;
  - SPSS syntax (procedures, refused names, HOST / ERASE detected, PSPP messages parsed);
  - ELAN, GEXF / GraphML / Pajek with metrics, REFI-QDA / QualCoder / Taguette read only, jamovi / LimeSurvey,
    IRaMuTeQ result folders, SVG maps; the module framework.
"""

from __future__ import annotations

import json
import math
import sqlite3
import zipfile
from statistics import NormalDist

import numpy as np
import pytest


def _upper(x, N, K, n):
    return sum(math.comb(K, i) * math.comb(N - K, n - i) for i in range(x, min(n, K) + 1)) / math.comb(N, n)


def _lower(x, N, K, n):
    return sum(math.comb(K, i) * math.comb(N - K, n - i) for i in range(max(0, n + K - N), x + 1)) / math.comb(N, n)


# --------------------------------------------------------------------------- #
# Exact tests
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("x,N,K,n", [(12, 100, 30, 20), (2, 50, 25, 20), (0, 40, 5, 10), (5, 40, 5, 10)])
def test_hypergeometric_tails_and_vtest(x, N, K, n):
    from engine.domains.humanities.social_science import stats

    lower, upper = stats.hypergeom_tails(x, N, K, n)
    assert lower == pytest.approx(_lower(x, N, K, n), rel=1e-9)
    assert upper == pytest.approx(_upper(x, N, K, n), rel=1e-9)
    v, p = stats.vtest(x, N, K, n)
    expected = n * K / N
    if x > expected:
        assert v == pytest.approx(-NormalDist().inv_cdf(_upper(x, N, K, n)), rel=1e-6) and v > 0
    elif x < expected:
        assert v == pytest.approx(NormalDist().inv_cdf(_lower(x, N, K, n)), rel=1e-6) and v < 0
    assert p == pytest.approx(min(1.0, 2 * min(_lower(x, N, K, n), _upper(x, N, K, n))), rel=1e-6)
    spec = stats.specificity(x, N, K, n)
    if x > expected:
        assert spec == pytest.approx(-math.log10(_upper(x, N, K, n)), rel=1e-6)


def test_impossible_counts_and_chi2():
    from engine.domains.humanities.social_science import stats

    with pytest.raises(ValueError):
        stats.hypergeom_tails(11, 100, 10, 20)
    assert stats.chi2_sf(0.0, 3) == 1.0
    assert stats.chi2_sf(2.0, 2) == pytest.approx(math.exp(-1.0), rel=1e-12)       # df=2: exp(-x/2)
    assert stats.chi2_sf(3.841458820694124, 1) == pytest.approx(0.05, rel=1e-9)
    table = stats.chi2_table([[10, 20], [30, 40]])
    rows, cols, total = [30, 70], [40, 60], 100
    observed = [[10, 20], [30, 40]]
    chi2 = sum((observed[i][j] - rows[i] * cols[j] / total) ** 2 / (rows[i] * cols[j] / total)
               for i in range(2) for j in range(2))
    assert table["chi2"] == pytest.approx(chi2) and table["df"] == 1
    assert table["cramers_v"] == pytest.approx(math.sqrt(chi2 / total))
    assert stats.chi2_2x2(10, 100, 40, 30) == pytest.approx(-chi2)


# --------------------------------------------------------------------------- #
# IRaMuTeQ corpora
# --------------------------------------------------------------------------- #

CORPUS = """**** *sex_f *age_30-39
La scuola è importante per la famiglia. La scuola aiuta i figli e la famiglia sostiene la scuola.
**** *sex_m *age_40-49
Il lavoro è difficile, il lavoro manca e il salario è basso. Il lavoro stanca.
**** *sex_f *age_40-49
-*famiglia
La famiglia e la scuola: la famiglia conta molto, la scuola anche per la famiglia.
"""


def test_corpus_parse_check_write_round_trip():
    from engine.domains.humanities.social_science import corpus

    parsed, issues = corpus.parse(CORPUS)
    assert issues == [] and len(parsed.texts) == 3
    assert parsed.texts[0].variables == {"sex": "f", "age": "30-39"} and parsed.texts[2].themes == ["famiglia"]
    report = corpus.check(CORPUS)
    assert report["valid"] and report["texts"] == 3 and report["variables"]["sex"] == {"f": 2, "m": 1}
    again, _ = corpus.parse(corpus.write(parsed))
    assert [t.variables for t in again.texts] == [t.variables for t in parsed.texts]
    assert corpus.words("L'uomo all'aperto, 3,5 euro") == ["l'", "uomo", "all'", "aperto", "3,5", "euro"]


def test_corpus_check_reports_errors_with_lines():
    from engine.domains.humanities.social_science import corpus

    bad = "intro line\n**** *sex_f *bad var *sex_m\nA *starred word here.\n**** *sex_m\n\n"
    report = corpus.check(bad)
    messages = {(i["line"], i["level"]): i["message"] for i in report["issues"]}
    assert not report["valid"] and report["errors"] >= 4
    assert "before the first" in messages[(1, "error")]
    assert any("malformed variable '*bad'" in i["message"] or "malformed variable 'var'" in i["message"]
               for i in report["issues"])
    assert any("given twice" in i["message"] for i in report["issues"])
    assert "reserved" in messages[(3, "error")] and "empty text" in messages[(4, "error")]
    assert corpus.check("no header at all")["issues"][-1]["message"].startswith("no '****' line")


def test_corpus_builders_and_anonymisation():
    from engine.domains.humanities.social_science import corpus

    rows = [{"answer": "Mi piace *molto* il lavoro", "età": "30-39 anni", "sex": "F"},
            {"answer": "", "età": "40", "sex": "M"}]
    built = corpus.from_rows(rows, "answer", ["età", "sex"])
    assert len(built.texts) == 1
    assert built.texts[0].header() == "**** *eta_30-39-anni *sex_F" and "*" not in built.texts[0].body
    docs = corpus.from_documents([("intervista 1", "Testo uno."), ("vuoto", "  ")])
    assert [t.header() for t in docs.texts] == ["**** *doc_intervista-1"]
    transcript = ("1\n00:00:01,000 --> 00:00:03,000\nMarco: Buongiorno, come sta?\n\n"
                  "2\n00:00:03,500 --> 00:00:05,000\nAnna: Bene grazie.\nE lei?\n\n"
                  "3\n00:00:05,500 --> 00:00:06,000\nAnna: Davvero bene.\n")
    turns = corpus.speaker_turns(transcript)
    assert turns == [("Marco", "Buongiorno, come sta?"), ("Anna", "Bene grazie. E lei? Davvero bene.")]
    per_speaker = corpus.from_transcript(transcript, per="speaker", extra={"interview": "03"},
                                         skip_speakers=["Marco"])
    assert [t.header() for t in per_speaker.texts] == ["**** *interview_03 *speaker_Anna"]
    text, mapping = corpus.anonymise("**** *who_Anna\nAnna Rossi chiama anna (anna@example.org, +39 333 1234567).",
                                     ["Anna Rossi", "Anna"])
    assert "Anna" not in text and "anna" not in text.lower().replace("person", "")
    assert mapping == {"Person01": "Anna Rossi", "Person02": "Anna", "EMAIL01": "anna@example.org",
                       "PHONE01": "+39 333 1234567"}
    assert text == "**** *who_Person02\nPerson01 chiama Person02 (EMAIL01, PHONE01)."
    # an address inside a longer one is masked as its own match, never cut out of the longer one
    text, mapping = corpus.anonymise("b@x.it e ab@x.it", [])
    assert text == "EMAIL01 e EMAIL02" and mapping == {"EMAIL01": "b@x.it", "EMAIL02": "ab@x.it"}


# --------------------------------------------------------------------------- #
# Textometry
# --------------------------------------------------------------------------- #

def test_lexicon_specificities_concordance_segments():
    from engine.domains.humanities.social_science import corpus, stats, textstats

    parsed, _ = corpus.parse(CORPUS)
    lexicon = textstats.lexicon(parsed, top=5)
    all_words = [w for t in parsed.texts for w in corpus.words(t.body)]
    assert lexicon["occurrences"] == len(all_words) and lexicon["forms"] == len(set(all_words))
    assert lexicon["top_forms"][0] == {"form": "famiglia", "frequency": 5, "texts": 2}
    assert all(row["form"] not in textstats.FUNCTION_WORDS for row in lexicon["top_forms"])
    spec = textstats.specificities(parsed, "sex", min_frequency=3)
    male = {row["form"]: row for row in spec["parts"]["m"]["over"]}
    N = len(all_words)
    n_m = len(corpus.words(parsed.texts[1].body))
    assert male["lavoro"]["in_part"] == 3 and male["lavoro"]["total"] == 3
    assert male["lavoro"]["specificity"] == pytest.approx(round(-math.log10(_upper(3, N, 3, n_m)), 3))
    assert male["lavoro"]["specificity"] == pytest.approx(round(stats.specificity(3, N, 3, n_m), 3))
    with pytest.raises(ValueError, match="variables: age, sex"):
        textstats.specificities(parsed, "nope")
    kwic = textstats.concordance(parsed, "Lavoro", window=2)
    assert kwic["occurrences"] == 3 and kwic["lines"][0] == {"text": "**** *sex_m *age_40-49", "left": "il",
                                                            "form": "lavoro", "right": "è difficile"}
    segments = textstats.repeated_segments(parsed, min_frequency=2)
    found = {row["segment"]: row["frequency"] for row in segments["segments"]}
    assert found["la scuola"] == 5 and found["la famiglia"] == 5 and found["il lavoro"] == 3


# --------------------------------------------------------------------------- #
# Factorial analyses
# --------------------------------------------------------------------------- #

def test_ca_inertia_is_chi2_over_n():
    from engine.domains.humanities.social_science import factorial

    table = [[20, 10, 5], [5, 15, 20], [10, 25, 5]]
    result = factorial.ca(table, ["a", "b", "c"], ["x", "y", "z"])
    total = sum(map(sum, table))
    assert result["total_inertia"] == pytest.approx(result["chi2"] / total, abs=1e-4)
    assert sum(e["eigenvalue"] for e in result["eigenvalues"]) == pytest.approx(result["chi2"] / total, abs=1e-3)
    assert len(result["eigenvalues"]) == 2 and result["eigenvalues"][-1]["cumulative"] == pytest.approx(100.0)
    assert sum(r["contrib"][0] for r in result["rows"]) == pytest.approx(100.0, abs=1e-2)
    with pytest.raises(ValueError):
        factorial.ca([[1, 2]], ["a"], ["x", "y"])


def _survey():
    rng = np.random.default_rng(7)
    n = 60
    group = ["A" if i < 30 else "B" for i in range(n)]
    likes = [("yes" if rng.random() < 0.85 else "no") if g == "A" else ("yes" if rng.random() < 0.15 else "no")
             for g in group]
    area = [rng.choice(["north", "centre", "south"]) for _ in range(n)]
    car = [("car" if rng.random() < 0.8 else "bus") if g == "A" else ("car" if rng.random() < 0.3 else "bus")
           for g in group]
    return {"group": group, "likes": likes, "area": area, "car": car, "age": [20 + i % 40 for i in range(n)]}


def test_mca_inertia_vtests_and_supplementary():
    from engine.domains.humanities.social_science import factorial

    data = _survey()
    result = factorial.mca(data, ["likes", "area", "car"], ["group"])
    J, Q = 2 + 3 + 2, 3
    assert sum(e["eigenvalue"] for e in result["eigenvalues"]) == pytest.approx((J - Q) / Q, abs=1e-3)
    categories = {c["label"]: c for c in result["categories"]}
    assert set(categories) == {"likes=no", "likes=yes", "area=centre", "area=north", "area=south", "car=bus",
                               "car=car"}
    n = 60
    for label, point in categories.items():
        count = point["count"]
        assert point["v_test"][0] == pytest.approx(point["coord"][0] * math.sqrt(count * (n - 1) / (n - count)),
                                                   abs=2e-3)
    sup = {c["label"]: c for c in result["supplementary_categories"]}
    assert sup["group=A"]["count"] == 30 and abs(sup["group=A"]["v_test"][0]) > 3      # the axis separates A / B
    assert np.sign(sup["group=A"]["coord"][0]) == np.sign(categories["likes=yes"]["coord"][0])
    assert "_individual_coords" not in factorial.public(result)


def test_pca_inertia_and_correlations():
    from engine.domains.humanities.social_science import factorial

    data = {"x": [1, 2, 3, 4, 5.5, None], "y": ["2", "1", "4", "3", "6", "1"], "z": [0, 1, 0, 1, 3, 2]}
    result = factorial.pca(data, ["x", "y", "z"])
    assert result["individuals"] == 5 and result["dropped_missing"] == 1
    assert sum(e["eigenvalue"] for e in result["eigenvalues"]) == pytest.approx(3.0, abs=1e-3)
    first = result["eigenvalues"][0]["eigenvalue"]
    assert sum(v["cos2"][0] for v in result["variables"]) == pytest.approx(first, abs=1e-3)
    with pytest.raises(ValueError, match="constant"):
        factorial.pca({"a": [1, 1, 1], "b": [1, 2, 3]}, ["a", "b"])


def test_ward_known_merges_and_cut():
    from engine.domains.humanities.social_science import factorial

    points = np.array([[0.0], [1.0], [10.0], [11.0], [30.0]])
    merges = factorial.ward(points, np.ones(5))
    heights = [round(m[2], 6) for m in merges]
    # (0,1): 1*1/2*1 = 0.5; (10,11): 0.5; then {0,1}+{10,11}: 2*2/4*10^2 = 100; 30 joins: (4*1/5)*(30-5.5)^2
    assert heights[:2] == [0.5, 0.5] and heights[2] == pytest.approx(min(100.0, 2 * 1 / 3 * (30 - 10.5) ** 2))
    assert factorial.cut(merges, 5, 3) == [1, 1, 2, 2, 3]
    assert factorial.cut(merges, 5, 5) == [1, 2, 3, 4, 5] and set(factorial.cut(merges, 5, 1)) == {1}
    assert factorial.suggested_k(merges, 2, 4) in (2, 3, 4)


def test_ward_distances_by_blocks_give_the_same_tree(monkeypatch):
    """Agent review I181: the distances are computed a block of rows at a time (one n x n matrix in memory instead of
    n x n x d: ~1.2 GB -> ~0.27 GB at n = 5000, 5 axes); the tree is the same, uneven last block included."""
    from engine.domains.humanities.social_science import factorial

    rng = np.random.default_rng(3)
    points, weights = rng.normal(size=(23, 4)), rng.uniform(0.5, 2.0, size=23)
    whole, unweighted = factorial.ward(points, weights), factorial.ward(points)
    monkeypatch.setattr(factorial, "WARD_BLOCK_ROWS", 5)
    assert factorial.ward(points, weights) == whole and factorial.ward(points) == unweighted


def test_classify_and_describe_classes():
    from engine.domains.humanities.social_science import factorial

    data = _survey()
    analysis = factorial.mca(data, ["likes", "car"], dims=2)
    classes = factorial.classify(analysis, 2)
    assert sum(classes["sizes"].values()) == 60 and classes["k"] == 2 and not classes["suggested"]
    description = factorial.describe_classes(classes["labels"], {"likes": data["likes"], "age": data["age"]},
                                             ["likes"], ["age"], threshold=0)
    link = description["links"][0]
    assert link["variable"] == "likes" and link["p_value"] < 1e-6
    first = description["classes"]["1"]
    row = (first["over"] + first["under"])[0]
    labels = classes["labels"]
    category = row["category"].split("=")[1]
    nk = labels.count(1)
    nj = data["likes"].count(category)
    nkj = sum(1 for lab, v in zip(labels, data["likes"]) if lab == 1 and v == category)
    assert row["cla_mod"] == pytest.approx(round(100 * nkj / nj, 4))
    assert row["mod_cla"] == pytest.approx(round(100 * nkj / nk, 4))
    from engine.domains.humanities.social_science.stats import vtest
    assert row["v_test"] == pytest.approx(round(vtest(nkj, 60, nj, nk)[0], 4))


# --------------------------------------------------------------------------- #
# SPSS syntax
# --------------------------------------------------------------------------- #

def test_spss_syntax_builder():
    from engine.domains.humanities.social_science import spss

    text = spss.build_syntax("/data/survey.sav", [
        {"procedure": "crosstabs", "rows": ["sex"], "columns": "edu"},
        {"procedure": "t-test", "group": "sex", "levels": [1, 2], "variables": ["score"]},
        {"procedure": "reliability", "variables": ["q1", "q2", "q3"]},
        {"procedure": "npar", "test": "mann-whitney", "variables": ["score"], "group": "sex"},
        {"procedure": "regression", "dependent": "score", "predictors": ["age", "edu"]},
        {"procedure": "recode", "variables": ["age"], "rules": ["(18 thru 29=1)", "(ELSE=2)"], "into": ["agecl"]},
    ], title="Survey")
    assert text.startswith("* Written by CarlEgid") and "GET FILE='/data/survey.sav'." in text
    assert "CROSSTABS /TABLES=sex BY edu" in text and "/STATISTICS=CHISQ PHI CC" in text
    assert "T-TEST /GROUPS=sex(1,2)" in text and "RELIABILITY /VARIABLES=q1 q2 q3" in text
    assert "/MODEL=ALPHA" in text and "NPAR TESTS /M-W=score BY sex (1,2)." in text
    assert "/METHOD=ENTER\n" in text and "RECODE age (18 thru 29=1) (ELSE=2) INTO agecl." in text
    csv = spss.build_syntax("/d/x.csv", [{"procedure": "frequencies", "variables": ["a"]}],
                            csv_variables=[("a", "F8.0"), ("b", "A10")])
    assert "GET DATA /TYPE=TXT /FILE='/d/x.csv'" in csv and "a F8.0" in csv and "b A10" in csv
    for bad in ({"procedure": "frequencies", "variables": ["a b; HOST"]}, {"procedure": "nope"},
                {"procedure": "recode", "variables": ["a"], "rules": ["1=2"]},
                {"procedure": "t-test", "group": "g", "levels": [1], "variables": ["y"]}):
        with pytest.raises(spss.SyntaxRequestError):
            spss.build_syntax("/d/x.sav", [bad])
    assert spss.unsafe_commands("GET FILE='x.sav'.\nhost command=['rm -rf ~'].\n  ERASE FILE='a'.") == ["ERASE", "HOST"]
    assert spss.unsafe_commands("COMPUTE host = 1.") == []
    assert spss.unsafe_commands("hos command=['rm -rf ~'].\nera file='a'.") == ["ERASE", "HOST"]      # abbreviations
    output = ("/w/a.sps:39.1-39.11: error: NONPAR CORR: NONPAR CORR is not yet implemented.\n"
              "/w/a.sps:39.1-39.11: error: NONPAR CORR: NONPAR CORR is not yet implemented.\n"
              "/w/a.sps:7: warning: FREQUENCIES: something")
    assert spss.parse_messages(output) == [
        {"line": 39, "level": "error", "text": "NONPAR CORR: NONPAR CORR is not yet implemented."},
        {"line": 7, "level": "warning", "text": "FREQUENCIES: something"}]


# --------------------------------------------------------------------------- #
# File formats
# --------------------------------------------------------------------------- #

SRT = ("1\n00:00:01,000 --> 00:00:02,500\nIntervistatore: Come ha iniziato?\n\n"
       "2\n00:00:03,000 --> 00:00:06,200\nAnna: Per caso, & per passione.\n")


def test_elan_write_read_round_trip(tmp_path):
    from engine.domains.humanities.social_science import formats

    tiers = formats.eaf_from_transcript(SRT)
    assert tiers == {"Intervistatore": [(1000, 2500, "Come ha iniziato?")],
                     "Anna": [(3000, 6200, "Per caso, & per passione.")]}
    path = tmp_path / "i.eaf"
    path.write_text(formats.write_eaf(tiers, "file:///x/i.wav"), encoding="utf-8")
    document = formats.read_eaf(path)
    assert document["media"] == ["file:///x/i.wav"] and document["annotations"] == 2
    assert document["tiers"]["Anna"] == [{"start_ms": 3000, "end_ms": 6200, "text": "Per caso, & per passione."}]
    hostile = tmp_path / "bad.eaf"
    hostile.write_text('<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><ANNOTATION_DOCUMENT/>', encoding="utf-8")
    with pytest.raises(ValueError, match="entity"):
        formats.read_eaf(hostile)
    with pytest.raises(ValueError):
        formats.eaf_from_transcript("no timing here")


def test_networks_read_metrics_convert(tmp_path):
    from engine.domains.humanities.social_science import formats

    pajek = tmp_path / "g.net"
    pajek.write_text('*Vertices 4\n1 "Ada"\n2 "Bea"\n3 "Cid"\n4 "Dan"\n*Edges\n1 2\n2 3\n3 1\n3 4 2\n',
                     encoding="utf-8")
    graph = formats.read_graph(pajek)
    metrics = formats.graph_metrics(graph)
    assert (metrics["nodes"], metrics["edges"], metrics["components"]) == (4, 4, 1)
    assert metrics["density"] == pytest.approx(4 / 6, abs=1e-6)
    assert metrics["top_degree"][0] == {"node": "Cid", "value": 3.0}
    assert metrics["top_weighted_degree"][0] == {"node": "Cid", "value": 4.0}
    # betweenness of Cid: it lies on every shortest path from Ada / Bea to Dan (2 pairs) of the 3 pairs not
    # involving it -> normalised 2 / 3; clustering: Ada 1, Bea 1, Cid 1/3, Dan 0 -> average 7/12
    assert metrics["top_betweenness"][0] == {"node": "Cid", "value": round(2 / 3, 4)}
    assert metrics["average_clustering"] == pytest.approx(7 / 12, abs=1e-6)
    for kind in ("gexf", "graphml", "net"):
        out = tmp_path / f"g2.{kind}"
        out.write_text(formats.write_graph(graph, kind), encoding="utf-8")
        again = formats.read_graph(out)
        assert len(again.nodes) == 4 and sorted(w for *_e, w in again.edges) == [1.0, 1.0, 1.0, 2.0]
        assert set(again.nodes.values()) == {"Ada", "Bea", "Cid", "Dan"}


def test_coding_projects_read_only(tmp_path, monkeypatch):
    from engine.domains.humanities.social_science import formats

    qde = ('<?xml version="1.0" encoding="utf-8"?><Project xmlns="urn:QDA-XML:project:1.0" name="p">'
           '<CodeBook><Codes><Code guid="c1" name="Work" isCodable="true"><Code guid="c2" name="Salary" '
           'isCodable="true"/></Code></Codes></CodeBook><Sources><TextSource guid="s1" name="int1" '
           'plainTextPath="internal://s1.txt"><PlainTextSelection guid="x" startPosition="0" endPosition="10">'
           '<Coding guid="y"><CodeRef targetGUID="c2"/></Coding></PlainTextSelection></TextSource></Sources>'
           '<Notes><Note guid="n"><PlainTextContent>memo one</PlainTextContent></Note></Notes></Project>')
    qdpx = tmp_path / "p.qdpx"
    with zipfile.ZipFile(qdpx, "w") as archive:
        archive.writestr("project.qde", qde)
        archive.writestr("sources/s1.txt", "Il salario è basso.")
    result = formats.read_coding_project(qdpx)
    assert result["codes"] == ["Work", "Work/Salary"] and result["code_usage"] == {"Work/Salary": 1}
    assert result["segments_sample"][0]["text"] == "Il salario" and result["memos"] == ["memo one"]

    qda = tmp_path / "data.qda"
    with sqlite3.connect(qda) as db:
        db.executescript("CREATE TABLE code_cat(catid, name, supercatid); CREATE TABLE code_name(cid, name, memo, catid);"
                         "CREATE TABLE source(id, name); CREATE TABLE code_text(cid, fid, seltext, pos0, pos1);"
                         "INSERT INTO code_cat VALUES (1, 'Economy', NULL); INSERT INTO code_name VALUES (7, 'Salary', "
                         "'low pay', 1); INSERT INTO source VALUES (3, 'int1'); INSERT INTO code_text VALUES "
                         "(7, 3, 'salario basso', 0, 13), (7, 3, 'paga', 20, 24);")
    before = qda.read_bytes()
    result = formats.read_coding_project(qda)
    assert result["codes"] == ["Economy/Salary"] and result["code_usage"] == {"Economy/Salary": 2}
    assert result["memos"] == ["low pay"] and qda.read_bytes() == before

    tag = tmp_path / "taguette.sqlite3"
    with sqlite3.connect(tag) as db:
        db.executescript("CREATE TABLE documents(id, name); CREATE TABLE tags(id, path);"
                         "CREATE TABLE highlights(id, document_id, snippet); CREATE TABLE highlight_tags(highlight_id, "
                         "tag_id); INSERT INTO documents VALUES (1, 'doc'); INSERT INTO tags VALUES (2, 'family');"
                         "INSERT INTO highlights VALUES (5, 1, 'la famiglia'); INSERT INTO highlight_tags VALUES (5, 2);")
    assert formats.read_coding_project(tag)["code_usage"] == {"family": 1}
    with pytest.raises(ValueError):
        formats.read_coding_project(tmp_path / "x.txt")
    # a "#" in a folder name used to cut the file URI; and the connection is closed after the read
    odd = tmp_path / "project #2"
    odd.mkdir()
    moved = odd / "taguette.sqlite3"
    moved.write_bytes(tag.read_bytes())
    assert formats.read_coding_project(moved)["code_usage"] == {"family": 1}
    opened = []
    real_connect = sqlite3.connect

    def spy(*args, **kwargs):
        connection = real_connect(*args, **kwargs)
        opened.append(connection)
        return connection
    monkeypatch.setattr(sqlite3, "connect", spy)
    formats.read_coding_project(moved)
    with pytest.raises(sqlite3.ProgrammingError):                        # closed: no file handle left open
        opened[0].execute("SELECT 1")


def test_stats_archives_limesurvey_and_iramuteq_results(tmp_path):
    from engine.domains.humanities.social_science import formats

    omv = tmp_path / "a.omv"
    with zipfile.ZipFile(omv, "w") as archive:
        archive.writestr("metadata.json", json.dumps({"dataSet": {"fields": [{"name": "age", "measureType":
                                                                              "Continuous"}]}}))
        archive.writestr("index.html", "<html><body><h1>Descriptives</h1><td>Mean</td><td>41.2</td></body></html>")
    result = formats.read_stats_archive(omv)
    assert result["format"] == "jamovi" and result["metadata"]["metadata.json"] == [{"name": "age",
                                                                                     "type": "Continuous"}]
    assert result["results_text"] == "Descriptives Mean 41.2"
    lss = tmp_path / "s.lss"
    lss.write_text("<document><groups><rows><row><gid>1</gid><group_name>Intro</group_name></row></rows></groups>"
                   "<questions><rows><row><qid>10</qid><gid>1</gid><parent_qid>0</parent_qid><type>L</type>"
                   "<title>Q1</title><question>&lt;p&gt;Age?&lt;/p&gt;</question></row><row><qid>11</qid><gid>1</gid>"
                   "<parent_qid>10</parent_qid><type>T</type><title>SQ1</title></row></rows></questions></document>",
                   encoding="utf-8")
    survey = formats.read_limesurvey_structure(lss)
    assert survey["questions"] == [{"code": "Q1", "type": "L", "group": "Intro", "text": "Age?",
                                    "subquestion_of": None}] and survey["subquestions"] == 1
    folder = tmp_path / "corpus_alceste_1"
    folder.mkdir()
    (folder / "Analyse.ira").write_text("[analyse]\nclasses = 6\n", encoding="utf-8")
    (folder / "RAP.txt").write_text("Classe 1: 120 segments", encoding="utf-8")
    (folder / "profiles.csv").write_text("a;b\n1;2\n", encoding="utf-8")
    read = formats.read_result_folder(folder)
    assert read["settings"]["Analyse.ira"] == {"analyse": {"classes": "6"}}
    assert read["reports"]["RAP.txt"].startswith("Classe 1") and read["tables"]["profiles.csv"]["rows"] == 2


def test_svg_maps():
    from engine.domains.humanities.social_science import svgplot

    svg = svgplot.factor_map([{"label": "a<b", "x": 0.5, "y": -0.2, "group": "g1"},
                              {"label": "c", "x": -1, "y": 1, "group": "g2", "supplementary": True}],
                             title="MCA", x_label="Dim 1 (30%)", y_label="Dim 2 (20%)")
    assert svg.startswith("<svg") and "a&lt;b" in svg and 'font-style="italic"' in svg
    assert "<rect" in svgplot.bar_chart([("class 1", 10), ("class 2", 5)], title="Classes")
    with pytest.raises(ValueError):
        svgplot.factor_map([], title="", x_label="", y_label="")


# --------------------------------------------------------------------------- #
# Modules
# --------------------------------------------------------------------------- #

def test_builtin_modules_and_validation():
    from types import SimpleNamespace

    from engine.domains.humanities.social_science import modules

    keys = [module.key for module in modules.all_modules()]
    assert keys == ["elan", "iramuteq", "networks", "qualitative", "spad", "spss", "statistics"]
    assert list(modules.BUILTIN_MODULES) == sorted(modules.BUILTIN_MODULES)
    for module in modules.all_modules():
        assert modules.validate_module(module, modules.all_modules()) == [], module.key
        assert module.tools and module.playbook.startswith("### Module")
    assert modules.module_of_tool("social_reinert").key == "iramuteq" and modules.module_of_tool("social_modules") is None
    settings = SimpleNamespace(socialscience=SimpleNamespace(modules_disabled=["SPSS"]))
    assert not modules.module_enabled("spss", settings) and modules.module_enabled("spad", settings)
    bad = modules.SocialModule("Bad Key", "x", "", {"X": "fully"})
    problems = modules.validate_module(bad)
    assert len(problems) == 3
    clash = modules.SocialModule("other", "x", "y", {"X": "partial: y"}, tools=modules.get_module("spad").tools)
    assert "already in module spad" in modules.validate_module(clash, modules.all_modules())[0]
