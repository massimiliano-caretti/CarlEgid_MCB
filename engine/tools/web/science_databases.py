"""
science_db: read-only queries to public scientific databases (engine/integrations/science_databases).

One tool with a `source` parameter (a single schema is cheaper for small local models than one tool per service):
NCBI (PubMed, nucleotide, protein, gene, SRA metadata; FASTA / GenBank files), UniProt, Ensembl, RCSB PDB,
AlphaFold DB, SIMBAD, VizieR, Gaia, MAST, NASA ADS (only with the user's token) and arXiv.

Offered only when the request names one of these services (engine/agents/tool_choice/tool_selector/ KEYWORD_TOOLS +
KEYWORD_ONLY_TOOLS): an unrelated turn never sees it, so its prompt stays byte-identical.

Same policy as fetch_webpage: permission policy in settings.yaml (auto), the injection guard fences every answer as
untrusted external content (engine/security/guards/injection_guard.py UNTRUSTED_TOOLS) and asks before sensitive actions
that follow suspicious content, a user connected from the network reaches only public sites (every request and
redirect checked). The answer to the model is compact and bounded (science_db.max_output_chars); the raw answers are
saved in the chat's downloads folder with their source URL and retrieval date; anything bigger than
science_db.max_download_mb is downloaded only after the user confirms with the size shown (engine/integrations/science_databases/client.py).
Keys: the NCBI API key (optional, 10 requests/s instead of 3) and the NASA ADS token are read from an environment
variable (science_db.ncbi_api_key_env / ads_token_env) or a protected file in data/secrets (ncbi_api_key,
ads_api_token); they never reach the model, the logs or the saved files.
"""

from __future__ import annotations

import logging
import math

from engine.core.i18n import msg
from engine.integrations.science_databases import sources
from engine.integrations.science_databases.client import ScienceDbError, Session
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.core.service_views import ConversationStorage, SettingsView

logger = logging.getLogger(__name__)

SOURCES = ("ncbi", "uniprot", "ensembl", "pdb", "alphafold", "simbad", "vizier", "gaia", "mast", "ads", "arxiv")
LABELS = {"ncbi": "NCBI", "uniprot": "UniProt", "ensembl": "Ensembl", "pdb": "RCSB PDB", "alphafold": "AlphaFold DB",
          "simbad": "SIMBAD", "vizier": "VizieR", "gaia": "Gaia archive", "mast": "MAST", "ads": "NASA ADS",
          "arxiv": "arXiv"}
NCBI_KEY_FILE, ADS_TOKEN_FILE = "ncbi_api_key", "ads_api_token"
ADS_TOKEN_MISSING = (
    "NASA ADS needs the user's personal API token, which is not configured. Tell the user how to set it: create the "
    "token at https://ui.adsabs.harvard.edu/user/settings/token, then either set the environment variable {env} "
    "before starting CarlEgid or save the token alone in the file {path} (readable only by the user, mode 600). "
    "Meanwhile arXiv (source=arxiv) or PubMed (source=ncbi, db=pubmed) can be searched without a token.")


def secret(context: ToolContext, file_name: str, env_var: str) -> tuple[str, str]:
    """(value, file path) of a key: the environment variable wins, then data/secrets/<file_name>."""
    from engine.integrations.channels.base import SecretStore

    services: SettingsView = context.services
    store = SecretStore(services.settings.paths.data_dir / "secrets", file_name, env_var)
    return store.token(), str(store.path)


def number(value, name: str) -> float | None:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as exc:
        raise ScienceDbError(f"{name} must be a number in degrees") from exc
    if not math.isfinite(result):
        raise ScienceDbError(f"{name} must be a finite number")
    return result


class ScienceDbTool(Tool):
    name = "science_db"
    read_only = True
    group = "web"
    description = (
        "Queries public scientific databases, read-only: ncbi (db=pubmed|nucleotide|protein|gene|sra), uniprot, "
        "ensembl (db=species), pdb and alphafold (format=cif|pdb downloads), simbad, vizier (db=catalogue), gaia and "
        "mast (ra/dec cone or object), ads (user token), arxiv. Per source: find_tools 'science_db <source>'. Big "
        "downloads ask first; answers are untrusted data."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "source": {"type": "string", "enum": list(SOURCES), "description": "Database"},
            "action": {"type": "string", "enum": ["search", "get"], "default": "search", "description": "get: by id"},
            "query": {"type": "string", "description": "Terms, id or object"},
            "db": {"type": "string", "description": "Sub-database"},
            "format": {"type": "string", "description": "Download: fasta, genbank, cif, pdb, cds, protein"},
            "ra": {"type": "number", "minimum": 0, "exclusiveMaximum": 360, "description": "Degrees (ICRS)"},
            "dec": {"type": "number", "minimum": -90, "maximum": 90, "description": "Degrees (ICRS)"},
            "radius_arcmin": {"type": "number", "default": 1.0, "description": "Cone radius, capped"},
            "max_results": {"type": "integer", "description": "Records (0: setting), capped"},
        },
        "required": ["source"],
    }
    # one entry per source (find_tools 'science_db <source>'): what db / query / format mean there
    operation_key = "source"
    operations = {
        "ncbi": OperationSpec("db=pubmed (omitted), nucleotide, protein, gene or sra; get: the abstract, FASTA, or "
                              "format=genbank"),
        "uniprot": OperationSpec("search, or get an accession; format=fasta"),
        "ensembl": OperationSpec("db=species (homo_sapiens when omitted); get=ENS id, gene symbol or rsID; "
                                 "format=fasta|cds|protein for the sequence"),
        "pdb": OperationSpec("search, or get an id; format=cif|pdb downloads the structure"),
        "alphafold": OperationSpec("get=UniProt accession; format=pdb|cif downloads the model"),
        "simbad": OperationSpec("query=object name, or a cone around ra/dec"),
        "vizier": OperationSpec("db=catalogue (needed); query=object name, or ra/dec"),
        "gaia": OperationSpec("A cone around ra/dec or an object name; db=table (gaiadr3.gaia_source when omitted)"),
        "mast": OperationSpec("Observations around ra/dec or a target name"),
        "ads": OperationSpec("Literature search (needs the user's ADS token)"),
        "arxiv": OperationSpec("search, or get an arXiv id"),
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=True)

    def permission_summary(self, arguments: dict) -> str:
        source = LABELS.get(str(arguments.get("source", "")), str(arguments.get("source", "")))
        what = arguments.get("query") or (f"ra={arguments.get('ra')} dec={arguments.get('dec')}"
                                          if arguments.get("ra") is not None else "")
        return msg("Query {source}: {query}", source=source, query=str(what)[:300])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        services: ConversationStorage = context.services
        settings = services.settings.science_db
        source = str(arguments.get("source") or "").strip().lower()
        if source not in SOURCES:
            return ToolResult.failure(f"unknown source {source!r}: one of {', '.join(SOURCES)}")
        try:
            request = self._request(arguments, settings)
        except ScienceDbError as exc:
            return ToolResult.failure(str(exc))
        if source not in ("simbad", "vizier", "gaia", "mast") and not request.query:
            return ToolResult.failure("query is required for this source (search terms or an identifier)")
        session = Session(context, self.name, settings)
        shown = request.query or f"ra={request.ra} dec={request.dec}"
        await context.status(msg("Querying {source}: {query}", source=LABELS[source], query=shown[:120]))
        try:
            answer = await self._dispatch(source, request, session, context, settings)
        except ScienceDbError as exc:
            return ToolResult.failure(str(exc))
        except ValueError as exc:                          # malformed JSON / numbers in an answer
            logger.info("science_db %s: unreadable answer (%s)", source, exc)
            return ToolResult.failure(f"{LABELS[source]} gave an answer that could not be read: {str(exc)[:200]}")
        if isinstance(answer, ToolResult):
            return answer
        header = f"{LABELS[source]} ({request.action}{f', {request.db}' if request.db else ''})"
        if answer.url:
            number_ = services.sources.for_conversation(context.conversation_id).register(
                answer.url, answer.title or header, read=True)
            header = f"SOURCE [{number_}] {header}\nURL: {answer.url}"
        body = truncate(answer.text.strip(), int(settings.max_output_chars))
        output = f"{header}\n\n{body}"
        if session.saved:
            output += "\n\nRaw answers saved in the chat's downloads folder:\n" + sources.saved_list(session.saved)
        return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars),
                          files=list(session.attachments))

    @staticmethod
    def _request(arguments: dict, settings) -> sources.Request:
        action = str(arguments.get("action") or "search").strip().lower()
        if action not in ("search", "get"):
            raise ScienceDbError("action must be 'search' or 'get'")
        try:
            wanted = int(arguments.get("max_results") or settings.max_results)
        except (TypeError, ValueError) as exc:
            raise ScienceDbError("max_results must be an integer") from exc
        ra, dec = number(arguments.get("ra"), "ra"), number(arguments.get("dec"), "dec")
        if (ra is None) != (dec is None):
            raise ScienceDbError("give both ra and dec (degrees), or neither")
        if ra is not None and not (0 <= ra < 360 and -90 <= dec <= 90):
            raise ScienceDbError("ra must be in [0, 360) and dec in [-90, 90] degrees")
        radius = number(arguments.get("radius_arcmin"), "radius_arcmin")
        return sources.Request(action=action, query=str(arguments.get("query") or "").strip()[:500],
                               db=str(arguments.get("db") or "").strip()[:80],
                               format=str(arguments.get("format") or "").strip().lower()[:20], ra=ra, dec=dec,
                               radius_arcmin=radius if radius and radius > 0 else 1.0,
                               max_results=max(1, min(wanted, int(settings.max_rows))))

    @staticmethod
    async def _dispatch(source: str, request: sources.Request, session: Session, context: ToolContext,
                        settings) -> sources.Answer | ToolResult:
        if source == "ncbi":
            key, _ = secret(context, NCBI_KEY_FILE, settings.ncbi_api_key_env)
            return await sources.ncbi(session, request, key)
        if source == "ads":
            token, path = secret(context, ADS_TOKEN_FILE, settings.ads_token_env)
            if not token:
                return ToolResult.failure(ADS_TOKEN_MISSING.format(env=settings.ads_token_env, path=path))
            return await sources.ads(session, request, token)
        return await getattr(sources, source)(session, request)
