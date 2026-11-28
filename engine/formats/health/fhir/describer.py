"""One FHIR resource in words per resource type, identifiers masked unless shown."""

from __future__ import annotations

import re
from typing import Any

from engine.formats.health.privacy import MASKED

from engine.formats.health.fhir.read import PATIENT_REFERENCES, PERSON_TYPES
from engine.formats.health.fhir.values import (
    _first, _range, _system, as_list, choice, coding, concept, period, quantity,
)


class Describer:
    """Resources in words with the identifiers masked unless shown; `index` resolves references inside a Bundle."""

    def __init__(self, show: bool, index: dict[str, dict] | None = None):
        self.show = show
        self.index = index or {}
        self.masked: set[str] = set()

    def mask(self, label: str, value: str) -> str:
        if self.show or not value:
            return value
        self.masked.add(label)
        return MASKED

    def reference(self, value: Any, key: str = "") -> str:
        if not isinstance(value, dict):
            return str(value or "")
        target = value.get("reference", "") or ""
        if "concept" in value or "reference" in value and isinstance(value.get("reference"), dict):
            inner = value.get("reference") if isinstance(value.get("reference"), dict) else None
            if inner is None:
                return concept(value)
            value, target = inner, inner.get("reference", "")
        kind = target.split("/")[0] if "/" in target and not target.startswith("urn:") else ""
        referent = self.index.get(target)
        if referent is not None:
            kind = referent.get("resourceType", kind)
        shown = value.get("display") or target
        if key in PATIENT_REFERENCES or kind in PERSON_TYPES:
            if kind not in ("", "Patient", "RelatedPerson", "Person") and key in PATIENT_REFERENCES:
                return shown                                  # a Group, Device, Location... as subject
            if not self.show:
                self.masked.add("patient references")
                return "the patient (reference masked)" if kind in ("", "Patient") else f"a {kind} (masked)"
        if referent is not None and not value.get("display"):
            title = self.title(referent)
            return title if title.startswith(kind) else f"{kind}: {title}"
        return shown

    def title(self, resource: dict) -> str:
        """A short name of a resource (for references and lists)."""
        kind = resource.get("resourceType", "")
        if kind in PERSON_TYPES:
            return kind + (" " + self.mask("person names", self.name(_first(resource.get("name")))) if resource.get("name") else "")
        for key in ("code", "medicationCodeableConcept", "medication", "vaccineCode", "type", "class"):
            if resource.get(key):
                return concept(resource[key]) if key != "class" else coding(_first(resource[key]))
        return resource.get("name") if isinstance(resource.get("name"), str) else kind

    @staticmethod
    def name(value: Any) -> str:
        if not isinstance(value, dict):
            return str(value or "")
        if value.get("text"):
            return value["text"]
        parts = as_list(value.get("prefix")) + as_list(value.get("given")) + as_list(value.get("family")) \
            + as_list(value.get("suffix"))
        return " ".join(str(p) for p in parts if p)

    @staticmethod
    def address(value: Any) -> str:
        if not isinstance(value, dict):
            return str(value or "")
        if value.get("text"):
            return value["text"]
        parts = as_list(value.get("line")) + [value.get(k) for k in ("city", "postalCode", "state", "country")]
        return ", ".join(str(p) for p in parts if p)

    def common(self, resource: dict, parts: list[str]) -> None:
        if resource.get("identifier"):
            if self.show:
                ids = [f"{_system(i.get('system', ''))} {i.get('value', '')}".strip() for i in as_list(resource["identifier"])
                       if isinstance(i, dict)]
                parts.append("identifier " + "; ".join(ids))
            else:
                self.masked.add("identifiers")
                parts.append(f"identifier {MASKED}")
        text = resource.get("text")
        if isinstance(text, dict) and text.get("div"):
            if self.show:
                plain = re.sub(r"<[^>]+>", " ", str(text["div"]))
                parts.append("narrative: " + re.sub(r"\s+", " ", plain).strip()[:400])
            else:
                self.masked.add("narrative text")

    # ---------------------------------------------------------------- per type
    def describe(self, resource: dict) -> str:
        kind = resource.get("resourceType", "?")
        method = getattr(self, f"_{kind}", None)
        parts: list[str] = []
        try:
            if method is not None:
                method(resource, parts)
            else:
                self._generic(resource, parts)
        except (AttributeError, TypeError, ValueError) as exc:          # an unusual shape: listed plainly
            parts.append(f"(not fully described: {exc})")
        self.common(resource, parts)
        status = resource.get("status")
        head = kind + (f" ({status})" if isinstance(status, str) else "")
        return head + (": " + "; ".join(p for p in parts if p) if parts else "")

    def _person(self, resource: dict, parts: list[str]) -> None:
        if resource.get("name"):
            names = [self.name(n) for n in as_list(resource["name"])]
            parts.append("name " + self.mask("names", ", ".join(n for n in names if n)))
        if resource.get("gender"):
            parts.append(f"gender {resource['gender']}")
        if resource.get("birthDate"):
            parts.append("birth date " + self.mask("birth date", str(resource["birthDate"])))
        if resource.get("deceasedBoolean") is True or resource.get("deceasedDateTime"):
            parts.append("deceased" + (f" {self.mask('dates of death', resource['deceasedDateTime'])}"
                                       if resource.get("deceasedDateTime") else ""))
        if resource.get("address"):
            parts.append("address " + self.mask("addresses", "; ".join(self.address(a) for a in as_list(resource["address"]))))
        if resource.get("telecom"):
            parts.append("contact details " + self.mask("phone / e-mail", "; ".join(
                f"{t.get('system', '')} {t.get('value', '')}".strip() for t in as_list(resource["telecom"]) if isinstance(t, dict))))
        if resource.get("relationship"):
            parts.append(f"relationship {concept(resource['relationship'])}")
        if resource.get("maritalStatus"):
            parts.append(f"marital status {concept(resource['maritalStatus'])}")
        languages = [concept(c.get("language")) for c in as_list(resource.get("communication")) if isinstance(c, dict)]
        if languages:
            parts.append("language " + ", ".join(languages))
        if resource.get("contact"):
            parts.append(f"{len(as_list(resource['contact']))} contact persons " + ("" if self.show else MASKED))
            if not self.show:
                self.masked.add("contact persons")
        for key in ("generalPractitioner", "managingOrganization"):
            for ref in as_list(resource.get(key)):
                parts.append(f"{'practitioner' if key == 'generalPractitioner' else 'organization'} {self.reference(ref)}")

    _Patient = _RelatedPerson = _Person = _person

    def _Observation(self, resource: dict, parts: list[str]) -> None:
        if resource.get("category"):
            parts.append(concept(resource["category"]))
        parts.append(concept(resource.get("code")) or "observation")
        value = choice(resource, "value")
        if value:
            parts.append(f"= {value}")
        if resource.get("dataAbsentReason"):
            parts.append(f"no value: {concept(resource['dataAbsentReason'])}")
        for item in as_list(resource.get("referenceRange")):
            if isinstance(item, dict):
                parts.append(f"reference {_range(item) or item.get('text', '')}")
        if resource.get("interpretation"):
            parts.append(f"interpretation {concept(resource['interpretation'])} (as recorded)")
        for component in as_list(resource.get("component")):
            if isinstance(component, dict):
                text = f"{concept(component.get('code'))} = {choice(component, 'value') or '?'}"
                if component.get("interpretation"):
                    text += f" ({concept(component['interpretation'])}, as recorded)"
                parts.append(text)
        when = choice(resource, "effective")
        if when:
            parts.append(f"effective {when}")
        for ref in as_list(resource.get("hasMember")):
            parts.append(f"member {self.reference(ref)}")
        for key in ("subject", "encounter"):
            if resource.get(key):
                parts.append(f"{key} {self.reference(resource[key], key)}")
        for note in as_list(resource.get("note")):
            if isinstance(note, dict) and note.get("text"):
                parts.append(f"note: {str(note['text'])[:300]}")

    def _Condition(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("code")) or "condition")
        for key, label in (("clinicalStatus", "clinical status"), ("verificationStatus", "verification"),
                           ("category", "category"), ("severity", "severity"), ("bodySite", "body site")):
            if resource.get(key):
                parts.append(f"{label} {concept(resource[key])}")
        for prefix, label in (("onset", "onset"), ("abatement", "abatement")):
            value = choice(resource, prefix)
            if value:
                parts.append(f"{label} {value}")
        if resource.get("recordedDate"):
            parts.append(f"recorded {resource['recordedDate']}")
        if resource.get("subject"):
            parts.append(f"subject {self.reference(resource['subject'], 'subject')}")

    def _medication_use(self, resource: dict, parts: list[str]) -> None:
        medication = resource.get("medicationCodeableConcept") or resource.get("medication")
        if resource.get("medicationReference"):
            parts.append(self.reference(resource["medicationReference"]))
        elif medication:
            parts.append(self.reference(medication) if isinstance(medication, dict) and "reference" in medication
                         else concept(medication))
        if resource.get("intent"):
            parts.append(f"intent {resource['intent']}")
        for dosage in as_list(resource.get("dosage") or resource.get("dosageInstruction")):
            if isinstance(dosage, dict):
                text = dosage.get("text") or ""
                for rate in as_list(dosage.get("doseAndRate")):
                    if isinstance(rate, dict) and rate.get("doseQuantity"):
                        text += f" dose {quantity(rate['doseQuantity'])}"
                if dosage.get("route"):
                    text += f" route {concept(dosage['route'])}"
                timing = dosage.get("timing", {}).get("repeat", {}) if isinstance(dosage.get("timing"), dict) else {}
                if timing.get("frequency"):
                    text += f" {timing['frequency']} times per {timing.get('period', 1)} {timing.get('periodUnit', '')}"
                if text.strip():
                    parts.append("dosage " + text.strip())
        if isinstance(resource.get("dosage"), dict) and resource["dosage"].get("dose"):
            parts.append(f"dose {quantity(resource['dosage']['dose'])}")
        for prefix, label in (("effective", "effective"), ("occurence", "when"), ("occurrence", "when")):
            value = choice(resource, prefix)
            if value:
                parts.append(f"{label} {value}")
        for key in ("authoredOn", "whenHandedOver", "dateAsserted"):
            if resource.get(key):
                parts.append(f"{key} {resource[key]}")
        for reason in as_list(resource.get("reasonCode") or resource.get("reason")):
            parts.append(f"reason {self.reference(reason) if isinstance(reason, dict) and 'reference' in reason else concept(reason)}")
        for key in ("subject", "requester"):
            if resource.get(key):
                parts.append(f"{key} {self.reference(resource[key], key)}")

    _MedicationStatement = _MedicationRequest = _MedicationAdministration = _MedicationDispense = _medication_use

    def _Medication(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("code")) or "medication")
        if resource.get("form") or resource.get("doseForm"):
            parts.append(f"form {concept(resource.get('form') or resource.get('doseForm'))}")
        for item in as_list(resource.get("ingredient")):
            if isinstance(item, dict):
                what = item.get("itemCodeableConcept") or item.get("item")
                parts.append(f"ingredient {concept(what)}" + (f" {choice(item, 'strength')}" if choice(item, "strength") else ""))

    def _DiagnosticReport(self, resource: dict, parts: list[str]) -> None:
        if resource.get("category"):
            parts.append(concept(resource["category"]))
        parts.append(concept(resource.get("code")) or "report")
        when = choice(resource, "effective")
        if when:
            parts.append(f"effective {when}")
        if resource.get("issued"):
            parts.append(f"issued {resource['issued']}")
        for performer in as_list(resource.get("performer")):
            parts.append(f"performer {self.reference(performer)}")
        if resource.get("subject"):
            parts.append(f"subject {self.reference(resource['subject'], 'subject')}")
        results = as_list(resource.get("result"))
        if results:
            parts.append(f"{len(results)} results: " + ", ".join(self.reference(r) for r in results[:30]))
        if resource.get("conclusion"):
            parts.append(f"conclusion written in the report: {str(resource['conclusion'])[:500]}")
        if resource.get("conclusionCode"):
            parts.append(f"conclusion codes {concept(resource['conclusionCode'])}")
        for form in as_list(resource.get("presentedForm")):
            if isinstance(form, dict):
                parts.append(f"attached {form.get('contentType', 'document')} {form.get('title', '')}".strip())

    def _Encounter(self, resource: dict, parts: list[str]) -> None:
        klass = resource.get("class")
        if klass:
            parts.append("class " + ", ".join(coding(k) if "code" in k else concept(k)
                                              for k in as_list(klass) if isinstance(k, dict)))
        if resource.get("type"):
            parts.append(f"type {concept(resource['type'])}")
        if resource.get("serviceType"):
            parts.append(f"service {concept(resource['serviceType'])}")
        span = resource.get("period") or resource.get("actualPeriod")
        if span:
            parts.append(f"period {period(span)}")
        for reason in as_list(resource.get("reasonCode")) + as_list(resource.get("reason")):
            if isinstance(reason, dict):
                parts.append(f"reason {concept(reason.get('value') if 'value' in reason else reason)}")
        for location in as_list(resource.get("location")):
            if isinstance(location, dict) and location.get("location"):
                parts.append(f"location {self.reference(location['location'])}")
        for participant in as_list(resource.get("participant")):
            if isinstance(participant, dict) and (participant.get("individual") or participant.get("actor")):
                ref = participant.get("individual") or participant.get("actor")
                parts.append(f"participant {self.reference(ref)}")
        stay = resource.get("hospitalization") or resource.get("admission") or {}
        if isinstance(stay, dict) and stay.get("dischargeDisposition"):
            parts.append(f"discharge disposition {concept(stay['dischargeDisposition'])}")
        if resource.get("serviceProvider"):
            parts.append(f"provider {self.reference(resource['serviceProvider'])}")
        if resource.get("subject"):
            parts.append(f"subject {self.reference(resource['subject'], 'subject')}")

    def _AllergyIntolerance(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("code")) or "allergy / intolerance")
        for key in ("clinicalStatus", "verificationStatus"):
            if resource.get(key):
                parts.append(concept(resource[key]))
        for key in ("type", "criticality"):
            if isinstance(resource.get(key), str):
                parts.append(f"{key} {resource[key]}")
        for reaction in as_list(resource.get("reaction")):
            if isinstance(reaction, dict):
                parts.append("reaction " + concept(reaction.get("manifestation"))
                             + (f" ({reaction['severity']})" if reaction.get("severity") else ""))
        if resource.get("patient"):
            parts.append(f"patient {self.reference(resource['patient'], 'patient')}")

    def _Procedure(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("code")) or "procedure")
        when = choice(resource, "performed") or choice(resource, "occurrence")
        if when:
            parts.append(f"performed {when}")
        if resource.get("bodySite"):
            parts.append(f"body site {concept(resource['bodySite'])}")
        if resource.get("outcome"):
            parts.append(f"outcome {concept(resource['outcome'])}")
        if resource.get("subject"):
            parts.append(f"subject {self.reference(resource['subject'], 'subject')}")

    def _Immunization(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("vaccineCode")) or "immunization")
        when = choice(resource, "occurrence")
        if when:
            parts.append(f"on {when}")
        if resource.get("lotNumber"):
            parts.append(f"lot {resource['lotNumber']}")
        if resource.get("doseQuantity"):
            parts.append(f"dose {quantity(resource['doseQuantity'])}")
        if resource.get("patient"):
            parts.append(f"patient {self.reference(resource['patient'], 'patient')}")

    def _Practitioner(self, resource: dict, parts: list[str]) -> None:
        names = [self.name(n) for n in as_list(resource.get("name"))]
        if names:
            parts.append("name " + ", ".join(n for n in names if n))
        for qualification in as_list(resource.get("qualification")):
            if isinstance(qualification, dict):
                parts.append(f"qualification {concept(qualification.get('code'))}")

    def _PractitionerRole(self, resource: dict, parts: list[str]) -> None:
        for key in ("practitioner", "organization"):
            if resource.get(key):
                parts.append(f"{key} {self.reference(resource[key])}")
        for key in ("code", "specialty"):
            if resource.get(key):
                parts.append(f"{key} {concept(resource[key])}")

    def _Organization(self, resource: dict, parts: list[str]) -> None:
        if resource.get("name"):
            parts.append(str(resource["name"]))
        if resource.get("type"):
            parts.append(f"type {concept(resource['type'])}")

    def _Composition(self, resource: dict, parts: list[str]) -> None:
        parts.append(str(resource.get("title") or concept(resource.get("type")) or "document"))
        if resource.get("date"):
            parts.append(f"date {resource['date']}")
        for author in as_list(resource.get("author")):
            parts.append(f"author {self.reference(author)}")
        if resource.get("subject"):
            parts.append(f"subject {self.reference(_first(resource['subject']), 'subject')}")
        sections = [s.get("title") or concept(s.get("code")) for s in as_list(resource.get("section")) if isinstance(s, dict)]
        if sections:
            parts.append("sections: " + ", ".join(s for s in sections if s))

    def _CarePlan(self, resource: dict, parts: list[str]) -> None:
        parts.append(str(resource.get("title") or concept(resource.get("category")) or "care plan"))
        if resource.get("intent"):
            parts.append(f"intent {resource['intent']}")
        if resource.get("period"):
            parts.append(f"period {period(resource['period'])}")
        activities = [concept((a.get("detail") or {}).get("code")) for a in as_list(resource.get("activity"))
                      if isinstance(a, dict)]
        if any(activities):
            parts.append("activities: " + ", ".join(a for a in activities if a))

    def _ServiceRequest(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("code")) or "service request")
        for key in ("intent", "priority", "authoredOn"):
            if resource.get(key):
                parts.append(f"{key} {resource[key]}")
        if resource.get("requester"):
            parts.append(f"requester {self.reference(resource['requester'])}")

    def _Specimen(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("type")) or "specimen")
        collection = resource.get("collection") or {}
        when = choice(collection, "collected") if isinstance(collection, dict) else ""
        if when:
            parts.append(f"collected {when}")

    def _DocumentReference(self, resource: dict, parts: list[str]) -> None:
        parts.append(concept(resource.get("type")) or "document")
        if resource.get("date"):
            parts.append(f"date {resource['date']}")
        for content in as_list(resource.get("content")):
            attachment = content.get("attachment", {}) if isinstance(content, dict) else {}
            if attachment:
                parts.append(f"attachment {attachment.get('contentType', '')} {attachment.get('title', '')}".strip())

    def _OperationOutcome(self, resource: dict, parts: list[str]) -> None:
        for issue in as_list(resource.get("issue")):
            if isinstance(issue, dict):
                parts.append(f"{issue.get('severity', '')} {issue.get('code', '')}: "
                             f"{issue.get('diagnostics') or concept(issue.get('details'))}".strip())

    def _generic(self, resource: dict, parts: list[str]) -> None:
        for key, value in resource.items():
            if key in ("resourceType", "id", "meta", "text", "identifier", "status", "contained", "extension"):
                continue
            if key in PATIENT_REFERENCES and isinstance(value, dict):
                parts.append(f"{key} {self.reference(value, key)}")
            elif isinstance(value, (str, int, float, bool)):
                parts.append(f"{key} {value}")
            elif isinstance(value, dict) and ("coding" in value or "text" in value):
                parts.append(f"{key} {concept(value)}")
            elif isinstance(value, dict) and "reference" in value:
                parts.append(f"{key} {self.reference(value, key)}")
            if len(parts) >= 12:
                break
