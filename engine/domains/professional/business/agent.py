"""
The "business" domain agent: small business and freelance work — business plans with financial projections,
pricing and margins, market sizing, competitor tables, marketing plans and content calendars, quotes and Italian
electronic invoices, CRM-lite, KPI dashboards from shop / ads / analytics exports.

Offered on demand only (engine/domains/framework/on_demand.py): words of the trade (business plan, punto di pareggio, markup,
TAM / SAM / SOM, pipeline di vendita, ROAS, Shopify, Google Ads...), the names of the shop and ad exports
(orders_export*.csv, *-Campaigns-*.csv) or "@business". Its tools are in engine/domains/professional/business/tools.py and competitor_tool.py (logic in
engine/domains/professional/business); the method is in business.md. The quick calculator (business_calc) stays in the main loop
as a keyword-only tool. Electronic invoices go through engine/formats/fiscal (fiscal_files create_invoice, then the offline
XSD check); regime forfettario and personal taxes belong to the Personal Finance agent, the copy of a campaign to
Writing (writing) and its visuals to Graphic Design (graphics), both callable as helpers.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PATH, Dependency, OnlineService
from engine.formats.fiscal.schema import DEFAULT_NAME, DSIG_NAME, DSIG_URL, XSD_URL
from engine.domains.professional.business.competitor_tool import BusinessCompetitorsTool
from engine.domains.professional.business.tools import AGENT_TOOLS, BusinessCalcTool  # noqa: F401  (main_tools: the .md)

EUROSTAT = OnlineService(
    "eurostat", "Eurostat (public statistics API)",
    "population, enterprises, prices, e-commerce and tourism figures for market sizing", consent=False,
    note="Public data, reuse allowed with attribution: only the dataset code and the filters are sent.")

ENGINE_PIP = "python -m pip install {name}   (in CarlEgid's engine environment)"
XSD_DIR = "~/.local/share/carlegid/fiscal"
WINDOWS_DIR = "$HOME\\.local\\share\\carlegid\\fiscal"


def _download(url: str, name: str) -> dict[str, str]:
    unix = f"mkdir -p {XSD_DIR} && curl -L -o {XSD_DIR}/{name} '{url}'"
    return {"linux": unix, "macos": unix,
            "windows": f"New-Item -ItemType Directory -Force {WINDOWS_DIR}; Invoke-WebRequest '{url}' -OutFile "
                       f"{WINDOWS_DIR}\\{name}"}


AGENT = load_agent(
    Path(__file__).with_name("business.md"),
    agent_tools=(*AGENT_TOOLS, BusinessCompetitorsTool),
    dependencies=(
        Dependency("openpyxl", "openpyxl", ENGINE, "openpyxl", "Excel .xlsx exports read and plans written",
                   "MIT", {"any": ENGINE_PIP.format(name="openpyxl")}, url="https://openpyxl.readthedocs.io"),
        Dependency("lxml", "lxml", ENGINE, "lxml", "FatturaPA validation against the official XSD (offline)",
                   "BSD-3-Clause", {"any": ENGINE_PIP.format(name="lxml")}, url="https://lxml.de"),
        Dependency("fatturapa_xsd", "FatturaPA XSD schema (v1.2.2)", PATH, f"{XSD_DIR}/{DEFAULT_NAME}",
                   "the official schema of the electronic invoice, for the offline schema check",
                   "public technical specification (Agenzia delle Entrate / SOGEI), free to use",
                   _download(XSD_URL, DEFAULT_NAME), url=XSD_URL),
        Dependency("xmldsig_xsd", "XML-Signature schema (W3C)", PATH, f"{XSD_DIR}/{DSIG_NAME}",
                   "imported by the FatturaPA XSD (resolved locally, never fetched)", "W3C Software License",
                   _download(DSIG_URL, DSIG_NAME), url=DSIG_URL),
    ),
    online=(EUROSTAT,),
)
