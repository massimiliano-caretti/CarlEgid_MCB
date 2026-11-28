"""A whole FHIR file (resources and Bundles) in words, and its one-line summary."""

from __future__ import annotations


from engine.formats.health.privacy import DATES_MASKED, NOT_A_MEDICAL_DEVICE, year_only_dates

from engine.formats.health.fhir.values import as_list
from engine.formats.health.fhir.describer import Describer


def _bundle_index(bundle: dict) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for entry in as_list(bundle.get("entry")):
        resource = entry.get("resource") if isinstance(entry, dict) else None
        if not isinstance(resource, dict):
            continue
        if entry.get("fullUrl"):
            index[str(entry["fullUrl"])] = resource
        if resource.get("id"):
            index[f"{resource.get('resourceType')}/{resource['id']}"] = resource
    return index


def describe_fhir(resources: list[dict], name: str, show_identifiers: bool = False, max_listed: int = 200) -> str:
    lines = [NOT_A_MEDICAL_DEVICE]
    masked: set[str] = set()
    flat: list[tuple[dict, dict]] = []                 # (resource, the index of its bundle)
    for resource in resources:
        if resource.get("resourceType") == "Bundle":
            entries = [e.get("resource") for e in as_list(resource.get("entry"))
                       if isinstance(e, dict) and isinstance(e.get("resource"), dict)]
            counts: dict[str, int] = {}
            for entry in entries:
                counts[entry.get("resourceType", "?")] = counts.get(entry.get("resourceType", "?"), 0) + 1
            lines.append(f"FHIR Bundle ({resource.get('type', '?')}) {name}: {len(entries)} resources"
                         + (": " + ", ".join(f"{k} {v}" for k, v in counts.items()) if counts else "")
                         + (f"; total {resource['total']}" if resource.get("total") is not None else ""))
            index = _bundle_index(resource)
            flat += [(entry, index) for entry in entries]
        else:
            flat.append((resource, {}))
    if len(resources) > 1 or not lines[1:]:
        kinds: dict[str, int] = {}
        for resource, _ in flat:
            kinds[resource.get("resourceType", "?")] = kinds.get(resource.get("resourceType", "?"), 0) + 1
        lines.append(f"FHIR file {name}: {len(flat)} resources: " + ", ".join(f"{k} {v}" for k, v in kinds.items()))
    for number, (resource, index) in enumerate(flat[:max_listed], 1):
        describer = Describer(show_identifiers, index)
        text = describer.describe(resource)
        if not show_identifiers:
            text, reduced = year_only_dates(text)
            if reduced:
                masked.add(DATES_MASKED)
        lines.append(f"{number}. {text}")
        masked |= describer.masked
    if len(flat) > max_listed:
        lines.append(f"... {len(flat) - max_listed} more resources")
    if masked:
        lines.append("Masked (shown only if the user asks: show_identifiers): " + ", ".join(sorted(masked)))
    elif show_identifiers:
        lines.append("Identifiers shown on request.")
    lines.append("Interpretations, conclusions and flags are quoted as recorded in the file, not CarlEgid's.")
    return "\n".join(lines)


def short_description(resources: list[dict]) -> str:
    kinds: dict[str, int] = {}
    bundle = ""
    for resource in resources:
        if resource.get("resourceType") == "Bundle":
            bundle = f"Bundle ({resource.get('type', '?')}) of "
            for entry in as_list(resource.get("entry")):
                kind = (entry.get("resource") or {}).get("resourceType", "?") if isinstance(entry, dict) else "?"
                kinds[kind] = kinds.get(kind, 0) + 1
        else:
            kinds[resource.get("resourceType", "?")] = kinds.get(resource.get("resourceType", "?"), 0) + 1
    total = sum(kinds.values())
    return (f"FHIR {bundle}{total} resource{'s' if total != 1 else ''}: "
            + ", ".join(f"{k} {v}" for k, v in kinds.items())
            + ". Health data: identifiers masked. " + NOT_A_MEDICAL_DEVICE)
