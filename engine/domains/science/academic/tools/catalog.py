"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.science.academic.tools.build import AcademicBuildTool
from engine.domains.science.academic.tools.integrity import AcademicIntegrityTool
from engine.domains.science.academic.tools.latex_check import AcademicLatexCheckTool
from engine.domains.science.academic.tools.matrix import AcademicMatrixTool
from engine.domains.science.academic.tools.paper import AcademicPaperTool
from engine.domains.science.academic.tools.references import AcademicReferencesTool
from engine.domains.science.academic.tools.review import AcademicReviewTool
from engine.domains.science.academic.tools.search import AcademicSearchTool
from engine.domains.science.academic.tools.venue import AcademicVenueTool
from engine.domains.science.academic.tools.zotero import AcademicZoteroTool


AGENT_TOOLS = (AcademicSearchTool, AcademicReferencesTool, AcademicZoteroTool, AcademicLatexCheckTool,
               AcademicBuildTool, AcademicPaperTool, AcademicMatrixTool, AcademicIntegrityTool, AcademicReviewTool,
               AcademicVenueTool)
