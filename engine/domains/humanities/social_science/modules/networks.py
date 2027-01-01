"""Social network analysis: Gephi / GraphML / Pajek files, metrics computed, conversions."""

from __future__ import annotations

from engine.domains.humanities.social_science.modules import SocialModule
from engine.domains.humanities.social_science.modules.deps import NETWORKX
from engine.domains.humanities.social_science.tools import SocialNetworkTool

MODULE = SocialModule(
    key="networks",
    label="Social network analysis",
    summary=("networks read from Gephi GEXF, GraphML and Pajek files, their metrics computed (density, components, "
             "degree, betweenness, closeness, clustering), conversions between the formats"),
    programs={
        "Gephi": "transparent for files: GEXF / GraphML read and written, metrics computed here (layouts stay in "
                 "Gephi)",
        "SocNetV": "transparent for files: GraphML + the same metrics",
        "igraph / NetworkX": "transparent: available in run_python for communities and large graphs",
    },
    tools=(SocialNetworkTool,),
    registered_tools=("run_python",),
    triggers=("Gephi", "SocNetV", "analisi delle reti sociali", "social network analysis", "rete sociale",
              "sociogramma", "sociogram", "centralità di intermediazione", "betweenness centrality", "Pajek",
              "GraphML", "GEXF"),
    files=(".gexf", ".graphml"),
    examples=("calcola la centralità dei nodi della rete in rete_scuola.gexf",
              "convert this Pajek network to GraphML and give me the density"),
    dependencies=(NETWORKX,),
    file_formats=("GEXF (read / write)", "GraphML (read / write)", "Pajek .net (read / write)"),
    playbook="""### Module networks
social_network action=metrics gives the computed metrics (unweighted betweenness, Wasserman-Faust closeness);
communities (Louvain / Leiden) or weighted paths: run_python with networkx / igraph, printing the numbers.""",
)
