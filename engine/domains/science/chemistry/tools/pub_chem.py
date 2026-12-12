"""The ChemPubChemTool tool."""

from __future__ import annotations



from engine.core.i18n import msg
from engine.core.service_views import SettingsView
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import _agent, _json


# --------------------------------------------------------------------------- #
# PubChem (online, declared)
# --------------------------------------------------------------------------- #

class ChemPubChemTool(DomainTool):
    name = "chem_pubchem"
    group = "science"
    read_only = True                    # reads a public database (declared online use); nothing written
    description = (
        "Looks a compound up in PubChem over the NETWORK (public NCBI database, anonymous; only the identifier is "
        "sent; the online use is declared to the user). properties: formula, masses, IUPAC name, SMILES, InChI / "
        "InChIKey, XLogP, TPSA, CID and link (up to 10 compounds; formula searches can match several). safety: GHS "
        "pictograms, signal word, H statements, P codes as PubChem aggregates them (the supplier's SDS prevails). "
        "Writes nothing. Cite the PubChem link. Offline structure properties: chem_molecule; molar masses: "
        "chem_compute."
    )
    input_schema = tool_specs.PUBCHEM_SCHEMA
    operations = tool_specs.PUBCHEM_SPECS
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        return msg("PubChem lookup: {identifier}", identifier=str(arguments.get("identifier") or ""))

    @staticmethod
    def _session(context: ToolContext):
        """The scientific databases' HTTP layer: the shared rate limit (PubChem allows 5 requests/s), the outbound
        policy of fetch_webpage and the bounded size. Nothing is written to disk."""
        from engine.core.settings import ScienceDbSettings
        from engine.integrations.science_databases.client import Session

        services: SettingsView = context.services
        return Session(context, "chem_pubchem", getattr(services.settings, "science_db", None) or ScienceDbSettings())

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.science.chemistry import pubchem

        operation = str(arguments.get("operation") or "properties")
        identifier = str(arguments.get("identifier") or "").strip()
        namespace = str(arguments.get("namespace") or ("cid" if identifier.isdigit() else "name"))
        if not identifier:
            return ToolResult.failure("give the identifier")
        service = next(s for s in _agent().online if s.key == "pubchem")
        refusal = await online.ensure_online(context, service, f"{operation} of {identifier}")
        if refusal:
            return ToolResult.failure(refusal)
        session = self._session(context)
        try:
            if operation == "safety":
                cid = int(identifier) if namespace == "cid" else None
                if cid is None:
                    found = await pubchem.properties(identifier, namespace, session=session)
                    cid = int(found["compounds"][0]["CID"])
                data = await pubchem.ghs(cid, session=session)
            else:
                data = await pubchem.properties(identifier, namespace, session=session)
        except (pubchem.PubChemError, ValueError, KeyError) as exc:
            return ToolResult.failure(f"PubChem: {exc}")
        except Exception as exc:                                    # network errors
            return ToolResult.failure(f"PubChem not reachable: {type(exc).__name__}: {exc}")
        return ToolResult(f"PubChem {operation} (online, public database).\nResult: {_json(data)}\nCite the link; "
                          "PubChem aggregates its sources: say so.")
