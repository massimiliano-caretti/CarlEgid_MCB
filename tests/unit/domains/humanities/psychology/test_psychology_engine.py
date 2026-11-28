"""
engine/domains/humanities/psychology unit tests (no model, no CarlEgid): the scales with values computed by hand from the published
scoring rules, questionnaire exports, the criteria mapping (verbatim evidence, clinician quotes, threshold rule),
the ICD-11 release reader, the risk screen, transcripts in every format, the encrypted case store, the behavioural
measures on synthetic landmarks and audio, the drafts / exports and the fictional training cases.
"""

from __future__ import annotations

import json
import math
import wave
from datetime import date, timedelta

import numpy as np
import pytest

from engine.domains.humanities.psychology import criteria, observation, reports, risk, scales, training, transcripts
from engine.domains.humanities.psychology.store import CaseStore, StoreError

# --------------------------------------------------------------------------- #
# Scales
# --------------------------------------------------------------------------- #


def test_phq9_bands_cutoff_and_risk_item():
    result = scales.score("PHQ-9", [3, 3, 2, 2, 1, 1, 1, 1, 1])        # 3+3+2+2+1+1+1+1+1 = 15
    assert result["total"] == 15 and result["band"] == "moderately severe" and result["at_or_above_cutoff"]
    assert result["risk_items"] == [{"item": 9, "category": "suicide", "answer": "Several days"}]
    low = scales.score("phq9", [1, 1, 1, 1, 0, 0, 0, 0, 0])
    assert low["total"] == 4 and low["band"] == "minimal" and not low["at_or_above_cutoff"] and not low["risk_items"]
    assert scales.score("phq9", [3] * 9)["band"] == "severe"


def test_incomplete_scale_is_not_totalled():
    result = scales.score("gad7", [1, 2, None, 3, -1])
    assert result["total"] is None and result["missing_items"] == [3, 5, 6, 7] and not result["complete"]
    with pytest.raises(ValueError):
        scales.score("gad7", [4, 0, 0, 0, 0, 0, 0])                    # GAD-7 options are 0-3
    with pytest.raises(ValueError):
        scales.score("gad7", [0] * 8)
    with pytest.raises(ValueError):
        scales.score("bdi", [0])                                        # not built in (licence)


def test_audit_uses_the_option_points_of_items_9_and_10():
    # options of items 9-10 score 0 / 2 / 4: indices 1 and 2 give 2 + 4
    result = scales.score("audit", [1, 0, 1, 0, 0, 0, 0, 0, 1, 2])
    assert result["total"] == 1 + 1 + 2 + 4 and result["band"].startswith("zone II") and result["at_or_above_cutoff"]


def test_who5_percentage_and_direction():
    result = scales.score("who5", [2, 2, 1, 1, 1])                      # raw 7 -> 28 %
    assert result["raw_total"] == 7 and result["total"] == 28 and result["at_or_below_28"]
    assert scales.get("who5").higher_is_better and scales.get("who5").max_total == 100


def test_pcl5_clusters_and_asrs_shaded_rule():
    answers = [2, 0, 0, 0, 0, 2, 0, 2, 2, 0, 0, 0, 0, 0, 2, 0, 2, 0, 0, 0]
    result = scales.score("pcl5", answers)
    assert result["total"] == 12 and result["clusters_endorsed"] == {"B": 1, "C": 1, "D": 2, "E": 2}
    assert result["dsm5_cluster_rule_met"] and not result["at_or_above_cutoff"]
    asrs = scales.score("asrs", [2, 2, 1, 3, 2, 4])                    # shaded: 1, 2, 4, 6 -> 4
    assert asrs["shaded_answers"] == 4 and asrs["screen_positive"]
    assert not scales.score("asrs", [1, 1, 1, 2, 2, 2])["screen_positive"]


def test_items_are_patient_facing_without_scoring():
    data = scales.items("gad7")
    text = json.dumps(data)
    assert len(data["items"]) == 7 and data["items"][0]["options"][0] == "Not at all"
    assert "cutoff" not in text and "band" not in text and "Spitzer" not in text
    assert {row["scale"] for row in scales.catalogue()} == {"phq9", "gad7", "who5", "audit", "pcl5", "asrs"}


def test_answers_from_a_questionnaire_export():
    row = {"q1": "Several days", "q2": "3", "q3": 0, "q4": "", "q5": "1", "q6": "2", "q7": "nearly every day"}
    columns = [f"q{i}" for i in range(1, 8)]
    assert scales.from_table("gad7", row, columns) == [1, 3, 0, None, 1, 2, 3]
    audit_row = {f"a{i}": "0" for i in range(1, 11)} | {"a9": "4", "a10": "2"}
    assert scales.from_table("audit", audit_row, [f"a{i}" for i in range(1, 11)])[-2:] == [2, 1]
    with pytest.raises(ValueError):
        scales.from_table("gad7", row, columns[:3])
    with pytest.raises(ValueError):
        scales.from_table("gad7", {**row, "q1": "sometimes"}, columns)


# --------------------------------------------------------------------------- #
# Criteria
# --------------------------------------------------------------------------- #

TURNS = [("Clinician", "Do you still enjoy things? Have you felt down?"),
         ("Patient", "For two months I have felt down almost every day."),
         ("Patient", "I don’t enjoy anything anymore — not even football."),
         ("Clinician", "You said you sleep badly.")]


def test_quotes_are_checked_verbatim_and_clinician_quotes_are_not_evidence():
    result = criteria.map_criteria([
        {"id": "A1", "text": "depressed mood", "status": "met", "evidence": ["I have felt DOWN almost every day"]},
        {"id": "A2", "text": "anhedonia", "status": "met", "evidence": ["I don't enjoy anything anymore - not"]},
        {"id": "A3", "text": "sleep", "status": "met", "evidence": ["you sleep badly"]},
        {"id": "A4", "text": "worthlessness", "status": "met", "evidence": ["I am worthless"]},
        {"id": "A5", "text": "psychomotor", "status": "not_explored"}],
        TURNS, {"min_met": 3, "required_any": ["A1", "A2"], "duration_required_weeks": 2,
                "duration_observed_weeks": 8}, clinician_speakers=["Clinician"])
    status = {c["id"]: c["status"] for c in result["criteria"]}
    assert status == {"A1": "met", "A2": "met", "A3": "met_unverified", "A4": "met_unverified",
                      "A5": "not_explored"}
    assert result["met"] == ["A1", "A2"] and result["unverified_quotes"] == ["I am worthless"]
    assert result["checks"] == {"count": "open", "one of A1/A2": "yes", "duration": "yes"}
    assert result["outcome"] == "undetermined" and result["to_explore"] == ["A3", "A4", "A5"]


def test_threshold_rule_outcomes():
    met = [{"id": f"C{i}", "status": "met", "evidence": ["felt down almost every day"]} for i in range(3)]
    assert criteria.map_criteria(met, TURNS, {"min_met": 3})["outcome"] == "threshold reached"
    assert criteria.map_criteria(met, TURNS, {"min_met": 3, "duration_required_weeks": 26,
                                              "duration_observed_weeks": 8})["outcome"] == "threshold not reached"
    two_no = met[:1] + [{"id": "C8", "status": "not_met"}, {"id": "C9", "status": "not_met"}]
    assert criteria.map_criteria(two_no, TURNS, {"min_met": 2})["outcome"] == "threshold not reached"
    assert criteria.map_criteria(met, TURNS, {"impairment_required": True})["outcome"] == "undetermined"
    assert criteria.map_criteria(met, TURNS)["outcome"].startswith("no rule")
    with pytest.raises(ValueError):
        criteria.map_criteria(met, TURNS, {"required_all": ["Z9"]})
    with pytest.raises(ValueError):
        criteria.map_criteria([{"id": "X", "status": "probably"}], TURNS)


def test_icd11_lookup_and_release_files(tmp_path):
    assert criteria.lookup("6B00")[0]["title"] == "Generalised anxiety disorder"
    assert [c["code"] for c in criteria.lookup("depressive disorder")][:2] == ["6A70", "6A71"]
    assert criteria.lookup("6A70")[0]["screening_scales"] == ["phq9", "who5"]
    tabulation = tmp_path / "SimpleTabulation-ICD-11-MMS-en.txt"
    tabulation.write_text("Foundation URI\tCode\tTitle\tClassKind\n"
                          "x\t06\tMental, behavioural or neurodevelopmental disorders\tchapter\n"
                          "y\t6A70\t- - Single episode depressive disorder\tcategory\n"
                          "z\t6A70.0\t- - - Single episode depressive disorder, mild\tcategory\n", encoding="utf-8")
    table = criteria.read_release(tabulation)
    assert table["6A70.0"] == "Single episode depressive disorder, mild"
    assert [c["code"] for c in criteria.lookup("6A70", table)] == ["6A70", "6A70.0"]
    as_json = tmp_path / "icd.json"
    as_json.write_text(json.dumps([{"code": "6B40", "title": "Post traumatic stress disorder"}]), encoding="utf-8")
    assert criteria.read_release(as_json) == {"6B40": "Post traumatic stress disorder"}
    with pytest.raises(ValueError):
        criteria.read_release(tmp_path / "icd.pdf")


# --------------------------------------------------------------------------- #
# Risk
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("text, category", [
    ("a volte penso che sarei meglio morto", risk.SUICIDE), ("ho pensato di farla finita", risk.SUICIDE),
    ("I sometimes want to die", risk.SUICIDE), ("mi taglio le braccia quando sto male", risk.SELF_HARM),
    ("I have been cutting myself", risk.SELF_HARM), ("I could kill him for that", risk.HARM_OTHERS),
    ("le voci mi dicono di fare del male", risk.COMMAND_HALLUCINATIONS),
    ("the voices tell me to hurt people", risk.COMMAND_HALLUCINATIONS)])
def test_risk_screen_finds_signs(text, category):
    assert category in {s["category"] for s in risk.screen_text(text)}


def test_risk_screen_no_false_alarm_and_alert_block():
    assert risk.screen_text("I killed it at the exam and the meeting died down") == []
    signs = risk.screen([("Clinician", "any thoughts of suicide?"), ("Patient", "sometimes I want to die")],
                        only_speakers=["Patient"])
    assert [s["speaker"] for s in signs] == ["Patient"]
    text = risk.alert(signs, ["112"], [{"category": "suicide", "scale": "PHQ-9", "item": 9, "answer": "Several days"}])
    assert text.startswith("RISK ALERT") and "Emergency numbers: 112" in text and "item 9" in text
    assert risk.alert([], ["112"]) == ""


# --------------------------------------------------------------------------- #
# Transcripts
# --------------------------------------------------------------------------- #

def test_transcripts_in_every_format(tmp_path):
    (tmp_path / "s.txt").write_text("Clinician: How are you?\nPatient: Tired.\nstill tired\n", encoding="utf-8")
    text, turns = transcripts.load(tmp_path / "s.txt")
    assert turns == [("Clinician", "How are you?"), ("Patient", "Tired. still tired")]
    (tmp_path / "s.vtt").write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n<v Patient>I feel down\n\n"
                                    "00:00:03.000 --> 00:00:04.000\nClinician: Since when?\n", encoding="utf-8")
    assert transcripts.load(tmp_path / "s.vtt")[1] == [("Patient", "I feel down"), ("Clinician", "Since when?")]
    (tmp_path / "s.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nPatient: Hello\n", encoding="utf-8")
    assert transcripts.load(tmp_path / "s.srt")[1] == [("Patient", "Hello")]
    from engine.domains.humanities.social_science.formats import write_eaf

    (tmp_path / "s.eaf").write_text(write_eaf({"Patient": [(2000, 3000, "second")],
                                               "Clinician": [(0, 1000, "first")]}), encoding="utf-8")
    assert transcripts.load(tmp_path / "s.eaf")[1] == [("Clinician", "first"), ("Patient", "second")]
    from docx import Document

    document = Document()
    document.add_paragraph("Patient: from Word")
    document.save(str(tmp_path / "s.docx"))
    assert transcripts.load(tmp_path / "s.docx")[1] == [("Patient", "from Word")]
    assert transcripts.turns_of("no speakers here") == [("", "no speakers here")]
    assert transcripts.speakers(turns) == {"Clinician": 3, "Patient": 3}
    with pytest.raises(ValueError):
        transcripts.load(tmp_path / "s.pdf")


# --------------------------------------------------------------------------- #
# Encrypted store
# --------------------------------------------------------------------------- #

def test_store_is_encrypted_and_bound_to_its_key(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_PSYCHOLOGY_KEY", raising=False)
    key = tmp_path / "keys" / "psy.key"
    store = CaseStore(tmp_path / "data", "owner", str(key))
    assert store.declaration("chat1") is None
    store.declare("chat1", "Dr Rossi", "psychologist", "OPL 1234")
    case = store.create_case("Patient A", {"scope": ["questionnaires"], "retention_days": 30}, "chat1")
    store.add(case["id"], "chat1", "notes", {"text": "Sleeps badly, lost job"})
    assert oct(key.stat().st_mode & 0o777) == "0o600"
    stored = list(store.root.iterdir())
    assert stored                                                     # something was written: the check is not vacuous
    for path in stored:
        blob = path.read_bytes()
        assert b"Rossi" not in blob and b"lost job" not in blob and b"Patient A" not in blob
    assert oct(store.root.stat().st_mode & 0o777) == "0o700"
    assert store.get(case["id"])["sessions"]["chat1"]["notes"][0]["text"] == "Sleeps badly, lost job"
    assert [e["action"] for e in store.audit_entries()] == ["professional declared", "case created with consent",
                                                             "notes added"]
    other = CaseStore(tmp_path / "data", "owner", str(tmp_path / "other.key"))     # a different key
    with pytest.raises(StoreError):
        other.get(case["id"])
    second = store.create_case("B", {"scope": ["video"]}, "chat1")
    (store.root / f"case_{second['id']}.enc").write_bytes(store.case_path(case["id"]).read_bytes())  # swapped
    with pytest.raises(StoreError):
        store.get(second["id"])
    with pytest.raises(StoreError):
        store.get("../../etc")
    assert CaseStore(tmp_path / "data", "lan-user", str(key)).cases() == []        # per CarlEgid user


def test_store_passphrase_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_PSYCHOLOGY_KEY", "correct horse battery staple")
    store = CaseStore(tmp_path, None, str(tmp_path / "unused.key"))
    case = store.create_case("A", {"scope": ["conversation"]}, "c")
    assert not (tmp_path / "unused.key").exists() and store.get(case["id"])["label"] == "A"
    monkeypatch.setenv("CARLEGID_PSYCHOLOGY_KEY", "wrong")
    with pytest.raises(StoreError):
        CaseStore(tmp_path, None, "").get(case["id"])


def test_decisions_risk_reviews_and_retention(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_PSYCHOLOGY_KEY", raising=False)
    store = CaseStore(tmp_path, "owner", str(tmp_path / "k.key"))
    store.declare("c", "Dr Bianchi", "psychiatrist")
    case = store.create_case("A", {"scope": ["conversation"], "retention_days": 10}, "c")
    proposal = store.add(case["id"], "c", "proposals", {"code": "6A70", "title": "Single episode depressive disorder"})
    flag = store.add(case["id"], "c", "risk", {"categories": ["suicide"]})
    assert store.cases()[0]["open_risk_flags"] == 1
    decided = store.decide(case["id"], proposal["id"], "corrected", "6A71: earlier episode in 2019", "c")
    assert decided["decision"]["by"] == "Dr Bianchi"
    store.review_risk(case["id"], flag["id"], "no current intent, safety plan agreed", "c")
    assert store.cases()[0]["open_risk_flags"] == 0
    assert store.get(case["id"])["sessions"]["c"]["risk"][0]["categories"] == ["suicide"]   # stays in the history
    assert store.overdue() == []
    late = store.overdue(today=date.today() + timedelta(days=11))
    assert [c["id"] for c in late] == [case["id"]] and store.case_path(case["id"]).exists()  # nothing deleted
    with pytest.raises(StoreError):
        store.decide(case["id"], "nope", "confirmed", "", "c")


# --------------------------------------------------------------------------- #
# Observation
# --------------------------------------------------------------------------- #

def _frames(seconds=20, fps=15, rhythmic=(5, 12), hz=2.0, spike_at=200, face=False):
    frames = []
    for i in range(seconds * fps):
        t = i / fps
        pose = {str(k): [0.5, 0.5, 0, 0.9] for k in range(29)}
        pose.update({"11": [0.4, 0.5, 0, 0.9], "12": [0.6, 0.5, 0, 0.9], "7": [0.45, 0.3, 0, 0.9],
                     "8": [0.55, 0.3, 0, 0.9], "0": [0.5 if t < 15 else 0.56, 0.3, 0, 0.9]})
        y = 0.7 + (0.03 * math.sin(2 * math.pi * hz * t) if rhythmic[0] <= t < rhythmic[1] else 0)
        pose["16"] = [0.6, y, 0, 0.9]
        pose["15"] = [0.3, 0.6, 0, 0.9] if i == spike_at else [0.4, 0.7, 0, 0.9]
        frame = {"pose": pose}
        if face:
            opening = 0.02 + 0.01 * math.sin(t)
            frame["face"] = {"234": [0.4, 0.3], "454": [0.6, 0.3], "13": [0.5, 0.4], "14": [0.5, 0.4 + opening],
                             "61": [0.45, 0.4], "291": [0.55, 0.4], "105": [0.45, 0.25], "159": [0.45, 0.28],
                             "334": [0.55, 0.25], "386": [0.55, 0.28]}
        frames.append(frame)
    return frames


def test_video_descriptors_on_synthetic_landmarks():
    data = observation.video_descriptors(_frames(), 15)
    episodes = data["periodic_movements"]
    assert len(episodes) == 1 and episodes[0]["body_part"] == "right hand"
    assert episodes[0]["frequency_hz"] == pytest.approx(2.0, abs=0.1)
    # the rhythmic stretch 5-12 s is found by 4 s windows: it starts within one window before and ends after
    assert "00:01.0" <= episodes[0]["start"] <= "00:05.0" and "00:12.0" <= episodes[0]["end"] <= "00:16.0"
    candidates = data["sudden_brief_movements"]["candidates"]
    # the one-frame wrist jump and the sudden head turn at 15 s; never the rhythmic hand
    assert [(c["body_part"], c["time"]) for c in candidates] == [("left wrist", "00:13.3"), ("head", "00:15.0")]
    head = data["head_toward_camera"]
    assert head["share"] == pytest.approx(0.75, abs=0.01)                 # turned away for the last 5 s
    assert "not gaze tracking" in head["note"] and "not a diagnosis" in data["limits"]
    assert data["activity"]["stretches_well_above"]


def test_facial_movement_and_too_short_or_empty_recordings():
    face = observation.facial_movement(_frames(face=True))
    assert face["source"] == "Face Mesh landmarks"
    # opening = 0.02 + 0.01 sin(t) over 20 s, in face widths (0.2): range p5-p95 close to 2 * 0.01 / 0.2 * 0.95
    assert face["mouth_opening"]["range_p5_p95"] == pytest.approx(0.0975, abs=0.01)
    assert face["mouth_width"]["range_p5_p95"] == 0
    with pytest.raises(ValueError):
        observation.video_descriptors(_frames()[:10], 15)
    with pytest.raises(ValueError):
        observation.video_descriptors([{}] * 60, 15)


def _wav(path, rate=16000, seconds=6.0):
    t = np.arange(int(rate * seconds)) / rate
    rng = np.random.default_rng(1)
    speech = (t % 2) < 1.4                                                 # 1.4 s speech, 0.6 s pause
    signal = np.where(speech, 0.3 * np.sin(2 * np.pi * 180 * t), 0.001 * rng.standard_normal(len(t)))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((signal * 32767).astype("<i2").tobytes())
    return path


def test_speech_measures_from_a_wav(tmp_path):
    samples, rate = observation.read_wav(_wav(tmp_path / "v.wav"))
    data = observation.speech_measures(samples, rate, words=21)
    assert data["pauses"] == 2 and data["pause_mean_s"] == pytest.approx(0.6, abs=0.05)
    assert data["speaking_share"] == pytest.approx(4.2 / 6, abs=0.03)
    assert data["words_per_minute_total"] == 210.0
    assert observation.to_wav(tmp_path / "v.wav", tmp_path) == tmp_path / "v.wav"
    with pytest.raises(ValueError):
        observation.speech_measures(np.zeros(rate * 3), rate)            # silence


# --------------------------------------------------------------------------- #
# Reports, exports, training
# --------------------------------------------------------------------------- #

def _case():
    first = {"date": "2026-09-01", "started": "1", "scales": [dict(scales.score("phq9", [2] * 9), id="s1")],
             "proposals": [{"code": "6A70", "title": "Single episode depressive disorder", "confidence": "moderate",
                            "decision": {"decision": "confirmed", "text": ""}}],
             "risk": [{"categories": ["suicide"]}]}
    second = {"date": "2026-09-29", "started": "2", "scales": [dict(scales.score("phq9", [1] * 9), id="s2"),
                                                               dict(scales.score("gad7", [1] * 7), id="s3")]}
    return {"id": "abcdef0123", "label": "Patient A", "sessions": {"c2": second, "c1": first}}


def test_trend_draft_and_fhir():
    data = reports.trend(_case())
    assert [(r["session"], r["scale"], r["total"]) for r in data["rows"]] == [(1, "phq9", 18), (2, "phq9", 9),
                                                                             (2, "gad7", 7)]
    svg = reports.trend_svg(_case())
    assert svg.startswith("<svg") and "PHQ-9" in svg and svg.count("<polyline") == 2
    text = reports.draft(_case(), "referral", {"Reason for referral": "Assessment for medication."},
                         {"name": "Dr Rossi", "profession": "psychologist"})
    assert text.startswith("# Referral letter - DRAFT") and "does not replace the professional" in text
    assert "6A70 Single episode depressive disorder - confidence moderate - confirmed by the professional" in text
    assert "NOT YET REVIEWED" in text and "Session 2 (2026-09-29): Generalized Anxiety Disorder-7" in text
    bundle = reports.fhir_bundle(_case())
    codes = [e["resource"]["code"].get("coding", [{}])[0].get("code") for e in bundle["entry"]]
    assert bundle["resourceType"] == "Bundle" and codes == ["44261-6", "44261-6", "70274-6"]
    assert {e["resource"]["status"] for e in bundle["entry"]} == {"preliminary"}
    with pytest.raises(ValueError):
        reports.draft(_case(), "diagnosis", {}, None)


def test_research_export_is_anonymised(tmp_path):
    rows = reports.research_rows([_case(), dict(_case(), id="0123456789", label="Patient B")], seed=3)
    text = json.dumps(rows)
    assert "Patient" not in text and "abcdef0123" not in text and "2026-09" not in text
    assert {r["case_code"] for r in rows} == {"P001", "P002"}
    assert [r["day"] for r in rows if r["case_code"] == "P001"] == [0, 28, 28]
    target = reports.write_docx(reports.draft(_case(), "record", {}, None), tmp_path / "d.docx")
    from docx import Document

    assert "Clinical record - DRAFT" in Document(str(target)).paragraphs[0].text


def test_training_cases_have_consistent_keys():
    results = []
    for item in training.cases():
        case = training.case(item["id"])
        assert "answer" not in case and case["fictional"] and "Patient:" in case["transcript"]
        expected = training.case(item["id"], reveal=True)["answer"]["icd11"]
        result = training.evaluate(item["id"], ["6B43 Adjustment disorder", expected])
        assert result["scale_totals_match_key"] and result["found_at_rank"] == 2 and not result["top1"]
        results.append(training.evaluate(item["id"], [expected]))
    assert training.accuracy(results) == {"cases": 4, "top1": 1.0, "any_rank": 1.0}
    assert training.evaluate("sim-alcohol", ["6C40.1"])["top1"]          # a child of the key counts
    with pytest.raises(ValueError):
        training.case("real-patient")


# --------------------------------------------------------------------------- #
# Review fixes
# --------------------------------------------------------------------------- #

def test_out_of_range_export_cell_is_an_error_not_a_missing_answer():
    row = {f"q{i}": "1" for i in range(1, 8)} | {"q3": "7"}
    with pytest.raises(ValueError, match="outside 0-3"):
        scales.from_table("gad7", row, [f"q{i}" for i in range(1, 8)])


def test_a_quote_must_match_whole_words():
    turns = [("Patient", "My sadness comes and goes.")]
    assert criteria.find_quote("sad", turns) == []
    assert criteria.find_quote("sadness comes", turns) == ["Patient"]
    mapped = criteria.map_criteria([{"id": "A", "status": "met", "evidence": ["sad"]}], turns)
    assert mapped["criteria"][0]["status"] == "met_unverified"


def test_read_wav_24_bit(tmp_path):
    values = [0, 4194304, -4194304, 8388607, -8388608]                     # 0, +0.5, -0.5, max, min
    raw = b"".join((v & 0xFFFFFF).to_bytes(3, "little") for v in values)
    path = tmp_path / "v24.wav"
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(3)
        handle.setframerate(8000)
        handle.writeframes(raw)
    data, rate = observation.read_wav(path)
    assert rate == 8000
    assert data.tolist() == pytest.approx([0.0, 0.5, -0.5, 8388607 / 8388608, -1.0])


def test_fhir_leaves_out_unknown_date_and_band():
    case = {"id": "abcdef0123", "sessions": {"c": {"scales": [dict(scales.score("phq9", [0] * 9), band="")]}}}
    resource = reports.fhir_bundle(case)["entry"][0]["resource"]
    assert "effectiveDateTime" not in resource and "interpretation" not in resource
    assert resource["valueInteger"] == 0
