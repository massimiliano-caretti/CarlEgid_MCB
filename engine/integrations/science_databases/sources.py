"""
One query function per scientific database, all read-only, all through client.Session (rate limit, size gate, raw
answer saved). Each returns an Answer: compact text for the model plus the main source URL to cite.

Endpoints (documented public interfaces):
  ncbi       https://eutils.ncbi.nlm.nih.gov/entrez/eutils/  esearch + esummary (search), efetch (abstracts, FASTA /
             GenBank files), esummary (gene, SRA run metadata); api_key from the environment / data/secrets
  uniprot    https://rest.uniprot.org/uniprotkb/  search, entry (JSON), FASTA file
  ensembl    https://rest.ensembl.org/  lookup (id / symbol), variation (rsID), sequence (FASTA file)
  pdb        https://search.rcsb.org/rcsbsearch/v2/query (full-text search), https://data.rcsb.org (entry metadata,
             GraphQL for the search hits), https://files.rcsb.org/download/ (structure file)
  alphafold  https://alphafold.ebi.ac.uk/api/prediction/<UniProt accession>  metadata + model file (same host only)
  simbad     https://simbad.cds.unistra.fr/simbad/sim-id and sim-coo (ASCII output: coordinates, type, magnitudes)
  vizier     https://vizier.cds.unistra.fr/viz-bin/asu-tsv  one catalogue around a position or an object name
  gaia       https://gea.esac.esa.int/tap-server/tap/sync  bounded ADQL cone search (fixed columns, no free ADQL)
  mast       https://mast.stsci.edu/api/v0/invoke  name lookup + CAOM cone search of observations
  ads        https://api.adsabs.harvard.edu/v1/search/query  only with the user's token
  arxiv      https://export.arxiv.org/api/query  search and abstracts (Atom)
Names resolved to coordinates (Gaia) with CDS Sesame: https://cds.unistra.fr/cgi-bin/nph-sesame/-oI/A?<name>.
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from engine.integrations.science_databases.client import ScienceDbError, Session

NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
UNIPROT = "https://rest.uniprot.org/uniprotkb/"
ENSEMBL = "https://rest.ensembl.org/"
RCSB_SEARCH = "https://search.rcsb.org/rcsbsearch/v2/query"
RCSB_DATA = "https://data.rcsb.org/"
RCSB_FILES = "https://files.rcsb.org/download/"
ALPHAFOLD = "https://alphafold.ebi.ac.uk/api/prediction/"
ALPHAFOLD_HOST = "alphafold.ebi.ac.uk"
SIMBAD = "https://simbad.cds.unistra.fr/simbad/"
VIZIER = "https://vizier.cds.unistra.fr/viz-bin/asu-tsv"
GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap/sync"
MAST = "https://mast.stsci.edu/api/v0/invoke"
ADS = "https://api.adsabs.harvard.edu/v1/search/query"
ARXIV = "https://export.arxiv.org/api/query"
SESAME = "https://cds.unistra.fr/cgi-bin/nph-sesame/-oI/A?"

NCBI_DATABASES = {"nucleotide": "nuccore", "nuccore": "nuccore", "protein": "protein", "pubmed": "pubmed",
                  "sra": "sra", "gene": "gene"}
GAIA_TABLES = ("gaiadr3.gaia_source", "gaiaedr3.gaia_source", "gaiadr2.gaia_source")
# EDR3 has no radial_velocity column, only DR2's copied as dr2_radial_velocity (review 2026-10-29)
GAIA_RADIAL_VELOCITY = {"gaiaedr3.gaia_source": "dr2_radial_velocity AS radial_velocity"}
IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,59}$")
ARXIV_ID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z-]+(\.[A-Z]{2})?/\d{7})(v\d+)?$")
SPECIES = re.compile(r"^[a-z_]{3,60}$")
VIZIER_CATALOGUE = re.compile(r"^[A-Za-z0-9/+._-]{1,60}$")
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV_NS = "{http://arxiv.org/schemas/atom}"


@dataclass
class Answer:
    text: str
    url: str = ""
    title: str = ""


@dataclass
class Request:
    """The arguments of one call, validated by the tool."""
    action: str            # search | get
    query: str
    db: str
    format: str
    ra: float | None
    dec: float | None
    radius_arcmin: float
    max_results: int


def identifier(value: str, what: str = "identifier") -> str:
    value = value.strip()
    if not IDENTIFIER.match(value):
        raise ScienceDbError(f"invalid {what}: {value[:80]!r} (letters, digits, '_', '.', ':', '-')")
    return value


def clean(text, limit: int = 300) -> str:
    """One line of plain text (markup and repeated spaces removed), cut at `limit` characters."""
    text = re.sub(r"<[^>]+>", "", html.unescape(str(text or "")))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def first_lines(text: str, count: int) -> str:
    lines = [line.rstrip() for line in text.splitlines() if line.strip()]
    shown = "\n".join(lines[:count])
    return shown + (f"\n... ({len(lines) - count} more lines in the saved file)" if len(lines) > count else "")


def fasta_summary(text: str) -> str:
    """Headers and lengths of the records of a FASTA text."""
    records: list[tuple[str, int]] = []
    for line in text.splitlines():
        if line.startswith(">"):
            records.append((clean(line[1:], 200), 0))
        elif records:
            records[-1] = (records[-1][0], records[-1][1] + len(line.strip()))
    if not records:
        return first_lines(text, 10)
    lines = [f"> {header} ({length} residues)" for header, length in records[:20]]
    if len(records) > 20:
        lines.append(f"... {len(records) - 20} more records")
    return "\n".join(lines)


def downloaded(fetched, what: str) -> str:
    return f"{what} saved to {fetched.saved} ({len(fetched.data) / 1024:.1f} KB)." if fetched.saved else ""


def suffix(value: str) -> str:
    return re.sub(r"[^\w]+", "_", value)[:40]


# --------------------------------------------------------------------------- #
# NCBI E-utilities
# --------------------------------------------------------------------------- #

def ncbi_parameters(session: Session, key: str) -> dict:
    parameters = {"tool": "carlegid"}
    if session.settings.ncbi_email:
        parameters["email"] = session.settings.ncbi_email
    if key:
        parameters["api_key"] = key
    return parameters


async def ncbi(session: Session, request: Request, key: str = "") -> Answer:
    db = NCBI_DATABASES.get((request.db or "pubmed").lower())
    if db is None:
        raise ScienceDbError(f"unknown NCBI database {request.db!r}: one of {', '.join(sorted(NCBI_DATABASES))}")
    base, rate = ncbi_parameters(session, key), ("ncbi_key" if key else "ncbi")
    if request.action == "search":
        found = await session.get("ncbi", NCBI + "esearch.fcgi", rate_key=rate, params={
            **base, "db": db, "term": request.query, "retmax": request.max_results, "retmode": "json"})
        result = found.json_object().get("esearchresult", {})
        ids, count = result.get("idlist") or [], result.get("count", "0")
        if not ids:
            return Answer(f"No {db} records found for {request.query!r} (count {count}).", found.url)
        summary = await session.get("ncbi", NCBI + "esummary.fcgi", rate_key=rate, save=f"{db}_search_{request.query}",
                                    params={**base, "db": db, "id": ",".join(ids), "retmode": "json"})
        records = summary.json_object().get("result", {})
        lines = [f"{count} {db} records match; first {len(ids)}:"]
        lines += [ncbi_line(db, uid, records.get(uid) or {}) for uid in records.get("uids", ids)]
        return Answer("\n".join(lines), summary.url, f"NCBI {db}: {request.query}")
    uid = identifier(request.query, "NCBI identifier")
    if db == "pubmed":
        fetched = await session.get("ncbi", NCBI + "efetch.fcgi", rate_key=rate, save=f"pubmed_{uid}", extension=".txt",
                                    params={**base, "db": db, "id": uid, "rettype": "abstract", "retmode": "text"})
        return Answer(fetched.text.strip(), f"https://pubmed.ncbi.nlm.nih.gov/{uid}/", f"PubMed {uid}")
    if db in ("nuccore", "protein"):
        genbank = request.format.lower() in ("genbank", "gb", "gbk", "gp")
        rettype = ("gb" if db == "nuccore" else "gp") if genbank else "fasta"
        fetched = await session.get("ncbi", NCBI + "efetch.fcgi", rate_key=rate, save=f"{db}_{uid}",
                                    extension=".gb" if genbank else ".fasta", attach=True,
                                    params={**base, "db": db, "id": uid, "rettype": rettype, "retmode": "text"})
        body = first_lines(fetched.text, 25) if genbank else fasta_summary(fetched.text)
        return Answer(f"{body}\n{downloaded(fetched, 'File')}".strip(), fetched.url, f"NCBI {db} {uid}")
    summary = await session.get("ncbi", NCBI + "esummary.fcgi", rate_key=rate, save=f"{db}_{uid}",
                                params={**base, "db": db, "id": uid, "retmode": "json"})
    records = summary.json_object().get("result", {})
    uids = records.get("uids") or [uid]
    return Answer("\n".join(ncbi_line(db, item, records.get(item) or {}) for item in uids), summary.url,
                  f"NCBI {db} {uid}")


def ncbi_line(db: str, uid: str, record: dict) -> str:
    if record.get("error"):
        return f"{uid}: {clean(record['error'])}"
    if db == "pubmed":
        authors = [a.get("name", "") for a in record.get("authors") or [] if isinstance(a, dict)]
        names = ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else "")
        doi = next((i.get("value") for i in record.get("articleids") or [] if i.get("idtype") == "doi"), "")
        return (f"PMID {uid}: {clean(record.get('title'), 250)} - {names} - {clean(record.get('source'), 60)} "
                f"{clean(record.get('pubdate'), 20)}{f' doi:{doi}' if doi else ''}")
    if db == "gene":
        organism = (record.get("organism") or {}).get("scientificname", "")
        return (f"Gene {uid}: {clean(record.get('name'), 40)} - {clean(record.get('description'), 160)} [{organism}] "
                f"chr {clean(record.get('chromosome'), 10)} {clean(record.get('maplocation'), 30)}; "
                f"{clean(record.get('summary'), 300)}")
    if db == "sra":
        expxml, runs = html.unescape(str(record.get("expxml") or "")), html.unescape(str(record.get("runs") or ""))
        title = re.search(r"<Title>(.*?)</Title>", expxml, re.S)
        platform = re.search(r'instrument_model="([^"]+)"', expxml)
        organism = re.search(r'ScientificName="([^"]+)"', expxml)
        study = re.search(r'<Study acc="([^"]+)"', expxml)
        accessions = re.findall(r'acc="([SED]RR\d+)"', runs)
        bases = sum(int(b) for b in re.findall(r'total_bases="(\d+)"', runs))
        return (f"SRA {uid}: {clean(title.group(1) if title else '', 200)} | {platform.group(1) if platform else '?'} | "
                f"{organism.group(1) if organism else '?'} | study {study.group(1) if study else '?'} | runs "
                f"{', '.join(accessions[:10]) or '?'}{' ...' if len(accessions) > 10 else ''} | {bases / 1e9:.2f} Gbases")
    unit = "aa" if db == "protein" else "bp"
    return (f"{record.get('accessionversion') or record.get('caption') or uid}: {clean(record.get('title'), 250)} "
            f"({record.get('slen', '?')} {unit}, taxid {record.get('taxid', '?')}, updated {record.get('updatedate', '?')})")


# --------------------------------------------------------------------------- #
# UniProt
# --------------------------------------------------------------------------- #

def uniprot_name(entry: dict) -> str:
    description = entry.get("proteinDescription") or {}
    name = (description.get("recommendedName") or {}).get("fullName") or {}
    if not name and description.get("submissionNames"):
        name = description["submissionNames"][0].get("fullName") or {}
    return name.get("value", "")


def uniprot_gene(entry: dict) -> str:
    genes = entry.get("genes") or []
    return ((genes[0].get("geneName") or {}).get("value", "")) if genes else ""


def uniprot_status(entry: dict) -> str:
    kind = str(entry.get("entryType", "")).lower()
    return "unreviewed (TrEMBL)" if "unreviewed" in kind else "reviewed (Swiss-Prot)" if "reviewed" in kind else "?"


async def uniprot(session: Session, request: Request) -> Answer:
    if request.action == "search":
        found = await session.get("uniprot", UNIPROT + "search", save=f"search_{request.query}", params={
            "query": request.query, "format": "json", "size": request.max_results,
            "fields": "accession,id,protein_name,gene_names,organism_name,length,reviewed"})
        results = found.json_object().get("results") or []
        if not results:
            return Answer(f"No UniProtKB entries for {request.query!r}.", found.url)
        lines = [f"{e.get('primaryAccession')} {e.get('uniProtkbId', '')} - {clean(uniprot_name(e), 120)} | gene "
                 f"{uniprot_gene(e) or '-'} | {(e.get('organism') or {}).get('scientificName', '?')} | "
                 f"{(e.get('sequence') or {}).get('length', '?')} aa | {uniprot_status(e)}"
                 for e in results]
        return Answer("\n".join(lines), found.url, f"UniProt: {request.query}")
    accession = identifier(request.query, "UniProt accession")
    if request.format.lower() in ("fasta", "fa"):
        fetched = await session.get("uniprot", f"{UNIPROT}{quote(accession)}.fasta", save=accession,
                                    extension=".fasta", attach=True)
        return Answer(f"{fasta_summary(fetched.text)}\n{downloaded(fetched, 'FASTA')}".strip(), fetched.url,
                      f"UniProt {accession}")
    fetched = await session.get("uniprot", f"{UNIPROT}{quote(accession)}.json", save=accession)
    entry = fetched.json_object()
    comments = entry.get("comments") or []
    function = next((c.get("texts", [{}])[0].get("value", "") for c in comments
                     if c.get("commentType") == "FUNCTION" and c.get("texts")), "")
    location = next((", ".join((loc.get("location") or {}).get("value", "") for loc in c.get("subcellularLocations") or [])
                     for c in comments if c.get("commentType") == "SUBCELLULAR LOCATION"), "")
    references = entry.get("uniProtKBCrossReferences") or []
    pdb = [r.get("id") for r in references if r.get("database") == "PDB"]
    keywords = [k.get("name") for k in entry.get("keywords") or []]
    lines = [f"{entry.get('primaryAccession')} {entry.get('uniProtkbId', '')} ({entry.get('entryType', '')})",
             f"Protein: {clean(uniprot_name(entry), 200)}", f"Gene: {uniprot_gene(entry) or '-'}",
             f"Organism: {(entry.get('organism') or {}).get('scientificName', '?')}",
             f"Length: {(entry.get('sequence') or {}).get('length', '?')} aa",
             f"Function: {clean(function, 900) or '-'}"]
    if location:
        lines.append(f"Subcellular location: {clean(location, 200)}")
    if keywords:
        lines.append(f"Keywords: {', '.join(keywords[:15])}")
    if pdb:
        lines.append(f"PDB structures ({len(pdb)}): {', '.join(pdb[:15])}{' ...' if len(pdb) > 15 else ''}")
    if any(r.get("database") == "AlphaFoldDB" for r in references):
        lines.append("AlphaFold DB model available (source alphafold).")
    return Answer("\n".join(lines), f"https://www.uniprot.org/uniprotkb/{accession}/entry", f"UniProt {accession}")


# --------------------------------------------------------------------------- #
# Ensembl
# --------------------------------------------------------------------------- #

ENSEMBL_SEQUENCE_TYPES = {"fasta": "genomic", "genomic": "genomic", "cds": "cds", "cdna": "cdna", "protein": "protein"}


async def ensembl(session: Session, request: Request) -> Answer:
    species = (request.db or "homo_sapiens").strip().lower().replace(" ", "_")
    if not SPECIES.match(species):
        raise ScienceDbError(f"invalid Ensembl species {request.db!r} (e.g. homo_sapiens, mus_musculus)")
    query = identifier(request.query, "Ensembl identifier, gene symbol or rsID")
    json_type = {"content-type": "application/json"}
    if re.match(r"^rs\d+$", query, re.I):
        fetched = await session.get("ensembl", f"{ENSEMBL}variation/{species}/{quote(query)}", params=json_type,
                                    save=query)
        record = fetched.json_object()
        mappings = record.get("mappings") or []
        places = "; ".join(f"{m.get('location')} {m.get('allele_string')} ({m.get('assembly_name')})" for m in mappings[:4])
        lines = [f"{record.get('name', query)}: {record.get('var_class', '?')}, most severe consequence "
                 f"{record.get('most_severe_consequence', '?')}",
                 f"Mappings: {places or '-'}",
                 f"Minor allele {record.get('minor_allele') or '-'} MAF {record.get('MAF') or '-'}",
                 f"Clinical significance: {', '.join(record.get('clinical_significance') or []) or '-'}"]
        if record.get("synonyms"):
            lines.append(f"Synonyms: {', '.join(map(str, record['synonyms'][:10]))}")
        return Answer("\n".join(lines), f"https://www.ensembl.org/{species}/Variation/Explore?v={query}", f"Ensembl {query}")
    if re.match(r"^ENS[A-Z]*\d{6,}", query, re.I):
        url = f"{ENSEMBL}lookup/id/{quote(query)}"
    else:
        url = f"{ENSEMBL}lookup/symbol/{species}/{quote(query)}"
    sequence_type = ENSEMBL_SEQUENCE_TYPES.get(request.format.lower()) if request.action == "get" else None
    found = await session.get("ensembl", url, params=json_type, save="" if sequence_type else f"lookup_{query}")
    record = found.json_object()
    line = (f"{record.get('id')} {record.get('display_name', '')} - {record.get('object_type', '')} "
            f"{record.get('biotype', '')} [{record.get('species', species)}, {record.get('assembly_name', '')}] "
            f"chr {record.get('seq_region_name')}:{record.get('start')}-{record.get('end')} strand {record.get('strand')}"
            f"\n{clean(record.get('description'), 300)}").strip()
    if not sequence_type:
        return Answer(line, f"https://www.ensembl.org/id/{record.get('id', query)}", f"Ensembl {query}")
    stable_id = identifier(str(record.get("id") or query), "Ensembl identifier")
    fetched = await session.get("ensembl", f"{ENSEMBL}sequence/id/{quote(stable_id)}", save=f"{stable_id}_{sequence_type}",
                                extension=".fasta", attach=True,
                                params={"type": sequence_type, "content-type": "text/x-fasta", "multiple_sequences": 1})
    return Answer(f"{line}\n{fasta_summary(fetched.text)}\n{downloaded(fetched, 'FASTA')}".strip(), fetched.url,
                  f"Ensembl {stable_id}")


# --------------------------------------------------------------------------- #
# RCSB PDB and AlphaFold DB
# --------------------------------------------------------------------------- #

PDB_FORMATS = {"cif": ".cif", "mmcif": ".cif", "pdb": ".pdb", "bcif": ".bcif"}
SEARCH_GRAPHQL = ("query($ids:[String!]!){entries(entry_ids:$ids){rcsb_id struct{title} exptl{method} "
                  "rcsb_entry_info{resolution_combined} rcsb_accession_info{initial_release_date}}}")


async def pdb(session: Session, request: Request) -> Answer:
    if request.action == "search":
        found = await session.post("pdb", RCSB_SEARCH, accept_status=(204,), json_body={
            "query": {"type": "terminal", "service": "full_text", "parameters": {"value": request.query}},
            "return_type": "entry", "request_options": {"paginate": {"start": 0, "rows": request.max_results}}})
        hits = found.json_object() if found.status != 204 and found.data else {}
        ids = [hit.get("identifier") for hit in hits.get("result_set") or [] if hit.get("identifier")]
        if not ids:
            return Answer(f"No PDB entries for {request.query!r}.", found.url)
        details = await session.post("pdb", RCSB_DATA + "graphql", save=f"search_{request.query}",
                                     json_body={"query": SEARCH_GRAPHQL, "variables": {"ids": ids}})
        entries = (details.json_object().get("data") or {}).get("entries") or []
        lines = [f"{hits.get('total_count', len(ids))} entries match; first {len(ids)}:"]
        for entry in entries:
            resolution = (entry.get("rcsb_entry_info") or {}).get("resolution_combined") or []
            lines.append(f"{entry.get('rcsb_id')}: {clean((entry.get('struct') or {}).get('title'), 200)} | "
                         f"{', '.join(m.get('method', '') for m in entry.get('exptl') or [])} | "
                         f"{f'{resolution[0]} Å' if resolution else '-'} | released "
                         f"{str((entry.get('rcsb_accession_info') or {}).get('initial_release_date', '?'))[:10]}")
        return Answer("\n".join(lines), "https://www.rcsb.org/search", f"RCSB PDB: {request.query}")
    entry_id = identifier(request.query, "PDB id").upper()
    extension = PDB_FORMATS.get(request.format.lower())
    if extension:
        fetched = await session.get("pdb", f"{RCSB_FILES}{quote(entry_id)}{extension}", save=entry_id,
                                    extension=extension, attach=True)
        return Answer(f"{first_lines(fetched.text, 8) if extension != '.bcif' else ''}\n"
                      f"{downloaded(fetched, 'Structure')}".strip(), fetched.url, f"PDB {entry_id}")
    fetched = await session.get("pdb", f"{RCSB_DATA}rest/v1/core/entry/{quote(entry_id)}", save=entry_id)
    entry = fetched.json_object()
    info = entry.get("rcsb_entry_info") or {}
    citation = (entry.get("citation") or [{}])[0]
    lines = [f"{entry_id}: {clean((entry.get('struct') or {}).get('title'), 300)}",
             f"Method: {', '.join(m.get('method', '') for m in entry.get('exptl') or []) or '-'}; resolution "
             f"{', '.join(map(str, info.get('resolution_combined') or [])) or '-'} Å",
             f"Keywords: {clean((entry.get('struct_keywords') or {}).get('pdbx_keywords'), 120) or '-'}",
             f"Polymer entities: {info.get('polymer_entity_count', '?')}; molecular weight "
             f"{info.get('molecular_weight', '?')} kDa; deposited atoms {info.get('deposited_atom_count', '?')}",
             f"Released: {str((entry.get('rcsb_accession_info') or {}).get('initial_release_date', '?'))[:10]}"]
    if citation:
        lines.append(f"Citation: {clean(citation.get('title'), 250)} - {clean(citation.get('rcsb_journal_abbrev') or citation.get('journal_abbrev'), 60)} "
                     f"{citation.get('year', '')}{' doi:' + citation['pdbx_database_id_DOI'] if citation.get('pdbx_database_id_DOI') else ''}")
    lines.append("Structure file: action=get with format=cif (or pdb).")
    return Answer("\n".join(lines), f"https://www.rcsb.org/structure/{entry_id}", f"PDB {entry_id}")


async def alphafold(session: Session, request: Request) -> Answer:
    accession = identifier(request.query, "UniProt accession")
    extension = {"pdb": ".pdb", "cif": ".cif", "mmcif": ".cif"}.get(request.format.lower())
    found = await session.get("alphafold", f"{ALPHAFOLD}{quote(accession)}", save="" if extension else accession)
    models = found.json()
    if not isinstance(models, list) or not models:
        return Answer(f"No AlphaFold DB prediction for {accession}.", found.url)
    lines = [f"{m.get('entryId')} - {clean(m.get('uniprotDescription'), 150)} ({m.get('organismScientificName', '?')}) "
             f"gene {m.get('gene') or '-'} | model v{m.get('latestVersion', '?')} ({str(m.get('modelCreatedDate', ''))[:10]}) | "
             f"mean pLDDT {m.get('globalMetricValue', '?')} | residues {m.get('uniprotStart', '?')}-{m.get('uniprotEnd', '?')}"
             for m in models[:5]]
    if extension:
        url = str(models[0].get("cifUrl" if extension == ".cif" else "pdbUrl") or "")
        if not url.startswith(f"https://{ALPHAFOLD_HOST}/"):
            raise ScienceDbError("the AlphaFold DB answer gave no model file on its own site")
        fetched = await session.get("alphafold", url, save=f"{models[0].get('entryId', accession)}", extension=extension,
                                    attach=True)
        lines.append(downloaded(fetched, "Model"))
    else:
        lines.append("Model file: action=get with format=pdb or cif.")
    return Answer("\n".join(lines), f"https://alphafold.ebi.ac.uk/entry/{accession}", f"AlphaFold DB {accession}")


# --------------------------------------------------------------------------- #
# Astronomy: SIMBAD, VizieR, Gaia, MAST
# --------------------------------------------------------------------------- #

def bounded_radius(session: Session, request: Request) -> float:
    return max(0.01, min(float(request.radius_arcmin or 1.0), float(session.settings.max_radius_arcmin)))


async def simbad(session: Session, request: Request) -> Answer:
    common = {"output.format": "ASCII", "obj.bibsel": "off", "obj.notesel": "off", "obj.messel": "off"}
    if request.ra is not None and request.dec is not None:
        radius = bounded_radius(session, request)
        fetched = await session.get("simbad", SIMBAD + "sim-coo", save=f"cone_{request.ra}_{request.dec}", extension=".txt",
                                    params={**common, "Coord": f"{request.ra} {request.dec}", "CooFrame": "ICRS",
                                            "Radius": radius, "Radius.unit": "arcmin"})
        title = f"SIMBAD cone {request.ra} {request.dec} r={radius}'"
    else:
        if not request.query:
            raise ScienceDbError("SIMBAD needs an object name (query) or ra/dec")
        fetched = await session.get("simbad", SIMBAD + "sim-id", save=f"object_{request.query}", extension=".txt",
                                    params={**common, "Ident": request.query})
        title = f"SIMBAD {request.query}"
    return Answer(first_lines(fetched.text, 40 + 2 * request.max_results), fetched.url, title)


async def resolve_name(session: Session, name: str) -> tuple[float, float]:
    """ICRS coordinates (degrees) of an object name with CDS Sesame."""
    fetched = await session.get("sesame", SESAME + quote(name))
    match = re.search(r"^%J\s+([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)", fetched.text, re.M)
    if not match:
        raise ScienceDbError(f"the name {name!r} was not resolved to coordinates (Sesame): give ra/dec in degrees")
    return float(match.group(1)), float(match.group(2))


async def position(session: Session, request: Request) -> tuple[float, float]:
    if request.ra is not None and request.dec is not None:
        return request.ra, request.dec
    if not request.query:
        raise ScienceDbError("give ra/dec in degrees or an object name (query)")
    return await resolve_name(session, request.query)


def tsv_rows(text: str, count: int) -> str:
    """VizieR TSV: the comment lines dropped, header + units + first `count` rows kept."""
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    shown = lines[:count + 3]
    rows = max(0, len(lines) - 3)
    return "\n".join(shown) + (f"\n... {rows - count} more rows in the saved file" if rows > count else "")


async def vizier(session: Session, request: Request) -> Answer:
    catalogue = (request.db or "").strip()
    if not VIZIER_CATALOGUE.match(catalogue):
        raise ScienceDbError("give the VizieR catalogue in db (e.g. I/355/gaiadr3, II/246/out for 2MASS, I/239/hip_main)")
    parameters = {"-source": catalogue, "-out.max": request.max_results}
    if request.ra is not None and request.dec is not None:
        parameters["-c"] = f"{request.ra} {request.dec}"
    elif request.query:
        parameters["-c"] = request.query                  # VizieR resolves object names itself
    if "-c" in parameters:
        parameters.update({"-c.rm": bounded_radius(session, request), "-out.add": "_r", "-sort": "_r"})
    fetched = await session.get("vizier", VIZIER, params=parameters, save=f"{catalogue}_{request.query or 'rows'}",
                                extension=".tsv")
    body = tsv_rows(fetched.text, request.max_results)
    return Answer(body or "No rows.", fetched.url, f"VizieR {catalogue}")


async def gaia(session: Session, request: Request) -> Answer:
    table = (request.db or GAIA_TABLES[0]).strip().lower()
    if table not in GAIA_TABLES:
        raise ScienceDbError(f"Gaia table {request.db!r} not offered: one of {', '.join(GAIA_TABLES)}")
    ra, dec = await position(session, request)
    radius = bounded_radius(session, request)
    adql = (f"SELECT TOP {int(request.max_results)} source_id, ra, dec, parallax, parallax_error, pmra, pmdec, "
            f"phot_g_mean_mag, bp_rp, {GAIA_RADIAL_VELOCITY.get(table, 'radial_velocity')}, "
            f"DISTANCE(POINT('ICRS', ra, dec), POINT('ICRS', {ra:.8f}, {dec:.8f})) * 3600 AS dist_arcsec "
            f"FROM {table} WHERE 1 = CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra:.8f}, {dec:.8f}, "
            f"{radius / 60:.8f})) ORDER BY dist_arcsec")
    fetched = await session.post("gaia", GAIA_TAP, save=f"cone_{ra:.4f}_{dec:.4f}", extension=".csv",
                                 data={"REQUEST": "doQuery", "LANG": "ADQL", "FORMAT": "csv", "QUERY": adql})
    lines = [line for line in fetched.text.splitlines() if line.strip()]
    header = f"Gaia {table} cone at ra={ra:.6f} dec={dec:.6f}, radius {radius}' ({max(0, len(lines) - 1)} sources):"
    return Answer(header + "\n" + "\n".join(lines[:request.max_results + 1]), fetched.url, f"Gaia {table}")


async def mast(session: Session, request: Request) -> Answer:
    import json

    if request.ra is not None and request.dec is not None:
        ra, dec = request.ra, request.dec
    elif request.query:
        lookup = await session.post("mast", MAST, data={"request": json.dumps(
            {"service": "Mast.Name.Lookup", "params": {"input": request.query, "format": "json"}})})
        resolved = (lookup.json_object().get("resolvedCoordinate") or [{}])[0]
        if "ra" not in resolved:
            raise ScienceDbError(f"MAST did not resolve {request.query!r}: give ra/dec in degrees")
        ra, dec = float(resolved["ra"]), float(resolved["decl"])
    else:
        raise ScienceDbError("give ra/dec in degrees or a target name (query)")
    radius = bounded_radius(session, request)
    fetched = await session.post("mast", MAST, save=f"observations_{request.query or f'{ra}_{dec}'}", data={
        "request": json.dumps({"service": "Mast.Caom.Cone", "params": {"ra": ra, "dec": dec, "radius": radius / 60},
                               "format": "json", "pagesize": request.max_results, "page": 1})})
    answer = fetched.json_object()
    rows = answer.get("data") or []
    total = (answer.get("paging") or {}).get("rowsTotal", len(rows))
    lines = [f"MAST observations within {radius}' of ra={ra:.6f} dec={dec:.6f}: {total} (first {len(rows)})"]
    for row in rows:
        lines.append(f"{row.get('obs_collection')} {row.get('instrument_name')} | {clean(row.get('target_name'), 40)} | "
                     f"obs_id {row.get('obs_id')} | {row.get('dataproduct_type')} | exp {row.get('t_exptime')} s | "
                     f"filters {clean(row.get('filters'), 40)} | proposal {row.get('proposal_id', '-')}")
    return Answer("\n".join(lines), "https://mast.stsci.edu/portal/Mashup/Clients/Mast/Portal.html", "MAST")


# --------------------------------------------------------------------------- #
# Literature: NASA ADS, arXiv
# --------------------------------------------------------------------------- #

async def ads(session: Session, request: Request, token: str) -> Answer:
    fields = "bibcode,title,author,year,pub,citation_count,doi"
    query = request.query
    if request.action == "get":
        query, fields = f"bibcode:\"{identifier(request.query, 'bibcode')}\"", fields + ",abstract,keyword"
    found = await session.get("ads", ADS, headers={"Authorization": f"Bearer {token}"},
                              save=f"{request.action}_{request.query}",
                              params={"q": query, "fl": fields, "rows": request.max_results})
    documents = (found.json_object().get("response") or {}).get("docs") or []
    if not documents:
        return Answer(f"No NASA ADS records for {request.query!r}.", found.url)
    lines = []
    for document in documents:
        authors = document.get("author") or []
        lines.append(f"{document.get('bibcode')}: {clean((document.get('title') or [''])[0], 220)} - "
                     f"{'; '.join(authors[:3])}{' et al.' if len(authors) > 3 else ''} - {clean(document.get('pub'), 60)} "
                     f"{document.get('year', '')} | cited {document.get('citation_count', 0)}"
                     f"{' doi:' + document['doi'][0] if document.get('doi') else ''}")
        if document.get("abstract"):
            lines.append(f"Abstract: {clean(document['abstract'], 2500)}")
    return Answer("\n".join(lines), f"https://ui.adsabs.harvard.edu/search/q={quote(request.query)}", "NASA ADS")


def parse_atom(data: bytes) -> ElementTree.Element:
    """The Atom answer, parsed like every untrusted XML (format_safety: entity declarations refused in the WHOLE
    answer, not only in its first bytes: a prolog can be padded with comments)."""
    from engine.formats.common.safety import UnsafeDocument, safe_xml

    try:
        return safe_xml(data)
    except UnsafeDocument as exc:
        raise ScienceDbError(f"the arXiv answer declares a DTD / entities: refused ({exc})") from exc
    except ElementTree.ParseError as exc:
        raise ScienceDbError(f"the arXiv answer is not valid Atom XML: {exc}") from exc


async def arxiv(session: Session, request: Request) -> Answer:
    if request.action == "get":
        paper = request.query.strip().removeprefix("arXiv:").removeprefix("arxiv:")
        if not ARXIV_ID.match(paper):
            raise ScienceDbError(f"invalid arXiv id {request.query!r} (e.g. 2301.01234 or hep-th/9901001)")
        parameters = {"id_list": paper, "max_results": 1}
    else:
        search = request.query if re.match(r"^(all|ti|au|abs|cat|co|jr|rn|id):", request.query) else f"all:{request.query}"
        parameters = {"search_query": search, "start": 0, "max_results": request.max_results, "sortBy": "relevance"}
    fetched = await session.get("arxiv", ARXIV, params=parameters, save=f"{request.action}_{request.query}",
                                extension=".xml")
    root = parse_atom(fetched.data)
    entries = root.findall(f"{ATOM}entry")
    lines = []
    for entry in entries:
        paper_id = (entry.findtext(f"{ATOM}id") or "").rsplit("/abs/", 1)[-1]
        if not paper_id or entry.findtext(f"{ATOM}title") in (None, "Error"):
            continue
        authors = [clean(a.findtext(f"{ATOM}name"), 60) for a in entry.findall(f"{ATOM}author")]
        category = entry.find(f"{ARXIV_NS}primary_category")
        lines.append(f"arXiv:{paper_id} [{category.get('term') if category is not None else '?'}] "
                     f"{clean(entry.findtext(f'{ATOM}title'), 220)} - {', '.join(authors[:3])}"
                     f"{' et al.' if len(authors) > 3 else ''} - {(entry.findtext(f'{ATOM}published') or '')[:10]}")
        if request.action == "get":
            lines.append(f"Abstract: {clean(entry.findtext(f'{ATOM}summary'), 3000)}")
            lines.append(f"PDF: https://arxiv.org/pdf/{paper_id}")
    if not lines:
        return Answer(f"No arXiv papers for {request.query!r}.", fetched.url)
    url = f"https://arxiv.org/abs/{request.query.strip()}" if request.action == "get" else fetched.url
    return Answer("\n".join(lines), url, f"arXiv: {request.query}")


def saved_list(paths: list[Path]) -> str:
    return "\n".join(f"- {path} (source URL and date in {path.name}.source.json)" for path in paths)
