"""
The default tool catalogue (I217 M2 e): every built-in tool with the feature it belongs to (engine/app/features.py),
in the order the registry has always listed them (the schemas, the prompt cache and the schema-token baseline depend
on it). A tool's module is imported only when its feature runs, so a reduced profile never loads the others.

  TOOLS                      (feature, "module:Class") in catalogue order
  build(features=None)       the instances of the active features' tools (None = every tool, as before)
  feature_of(tool)           a tool's feature (the toolbox's "feature:<name>" groups, per project / job)
"""

from __future__ import annotations

import importlib
from typing import Iterable

TOOLS: tuple[tuple[str, str], ...] = (
    ("core", "engine.tools.orchestration.turn_control:FindToolsTool"),
    ("core", "engine.tools.orchestration.ask_user:AskUserTool"),
    ("core", "engine.tools.orchestration.turn_control:LoadInstructionsTool"),
    ("core", "engine.tools.web.web:WebSearchTool"),
    ("core", "engine.tools.web.deep_research:DeepResearchTool"),
    ("core", "engine.tools.web.web:FetchWebpageTool"),
    ("core", "engine.tools.orchestration.presentation:ViewWebpageTool"),
    ("core", "engine.tools.web.web:DownloadFileTool"),
    ("core", "engine.tools.web.web:LookAtImageUrlTool"),
    ("core", "engine.tools.personal.location:LocateMeTool"),
    ("core", "engine.tools.web.weather:WeatherTool"),
    ("core", "engine.tools.web.rss:ReadFeedTool"),
    ("core", "engine.tools.web.link_check:CheckLinksTool"),
    ("core", "engine.tools.orchestration.presentation:ShowToUserTool"),
    ("core", "engine.tools.files.show_data:ShowDataTool"),
    ("core", "engine.tools.media.player:PlayMediaTool"),
    ("core", "engine.tools.media.player:MediaControlTool"),
    ("coding", "engine.tools.code.execution:RunPythonTool"),
    ("coding", "engine.tools.code.python_session:PythonSessionTool"),
    ("coding", "engine.tools.code.python_session:ResetPythonSessionTool"),
    ("coding", "engine.tools.code.execution:RunShellTool"),
    ("coding", "engine.tools.code.execution:InstallPackageTool"),
    ("coding", "engine.tools.git.git:GitStatusTool"),
    ("coding", "engine.tools.git.git:GitDiffTool"),
    ("coding", "engine.tools.git.git:GitLogTool"),
    ("coding", "engine.tools.git.git:GitCommitTool"),
    ("coding", "engine.tools.git.git:GitBranchTool"),
    ("coding", "engine.tools.git.git:GitCloneTool"),
    ("coding", "engine.tools.git.git:GitStartBranchTool"),
    ("coding", "engine.tools.git.git:GitCommitPlanTool"),
    ("coding", "engine.tools.git.git:GitCommitChangesTool"),
    ("coding", "engine.tools.git.git:GitPushTool"),
    ("coding", "engine.tools.git.git:ChangelogEntryTool"),
    ("coding", "engine.tools.git.forge:ForgeIssueTool"),
    ("coding", "engine.tools.git.forge:ForgePrTool"),
    ("coding", "engine.tools.git.forge:ForgeCiTool"),
    ("coding", "engine.tools.git.forge:ForgeReviewTool"),
    ("core", "engine.tools.files.files:ListDirectoryTool"),
    ("core", "engine.tools.files.files:ReadFileTool"),
    ("core", "engine.tools.files.files:WriteFileTool"),
    ("desktop", "engine.tools.files.files:OpenPathTool"),
    ("core", "engine.tools.files.inspect:InspectFileTool"),
    ("core", "engine.tools.files.inspect:ExtractArchiveTool"),
    ("core", "engine.tools.files.ocr:OcrDocumentTool"),
    ("coding", "engine.tools.files.edit:EditFileTool"),
    ("coding", "engine.tools.files.edit:MultiEditTool"),
    ("coding", "engine.tools.files.symbol_edit:ReplaceSymbolTool"),
    ("coding", "engine.tools.files.patch:ApplyPatchTool"),
    ("coding", "engine.tools.files.search:SearchCodeTool"),
    ("coding", "engine.tools.files.search:FindFilesTool"),
    ("coding", "engine.tools.code.tests:RunTestsTool"),
    ("coding", "engine.tools.code.project_memory:ProjectMemoryTool"),
    ("coding", "engine.tools.code.app_check:CheckAppTool"),
    ("coding", "engine.tools.code.quality_gate:MutationTestTool"),
    ("coding", "engine.tools.code.quality_gate:GenerateSbomTool"),
    ("coding", "engine.tools.code.review_changes:ReviewChangesTool"),
    ("coding", "engine.tools.code.intel:FileOutlineTool"),
    ("coding", "engine.tools.code.intel:CodeNavigationTool"),
    ("coding", "engine.tools.code.related:FindRelatedTool"),
    ("coding", "engine.tools.code.graph:CodeGraphTool"),
    ("coding", "engine.tools.code.intel:LookupApiTool"),
    ("coding", "engine.tools.code.usage_examples:UsageExamplesTool"),
    ("coding", "engine.tools.code.intel:EditorContextTool"),
    ("coding", "engine.tools.code.project:OpenProjectTool"),
    ("coding", "engine.tools.code.project:CloseProjectTool"),
    ("coding", "engine.tools.code.worktree:EnterWorktreeTool"),
    ("coding", "engine.tools.code.worktree:ExitWorktreeTool"),
    ("coding", "engine.tools.code.project:UndoChangesTool"),
    ("coding", "engine.tools.code.candidates:TryCandidatesTool"),
    ("coding", "engine.tools.code.shell_session:ShellSessionTool"),
    ("coding", "engine.tools.code.wait:WaitForTool"),
    ("coding", "engine.tools.orchestration.arena:ArenaTool"),
    ("coding", "engine.tools.orchestration.container_task:ContainerTaskTool"),
    ("core", "engine.tools.personal.todos:UpdateTodosTool"),
    ("coding", "engine.tools.code.refactor:RefactorTool"),
    ("coding", "engine.tools.orchestration.team:TeamTaskTool"),
    ("coding", "engine.tools.orchestration.team:ProjectKnowledgeTool"),
    ("coding", "engine.tools.orchestration.explore:ExploreTool"),
    ("coding", "engine.tools.code.debugging:StartDebuggingTool"),
    ("coding", "engine.tools.code.debugging:GitBisectTool"),
    ("coding", "engine.tools.code.localize:LocalizeTool"),
    ("coding", "engine.tools.code.trace:TraceExecutionTool"),
    ("coding", "engine.tools.code.probe:ProbeFunctionTool"),
    ("coding", "engine.tools.code.minimize:MinimizeFailureTool"),
    ("coding", "engine.tools.media.understanding:SummarizeDocumentTool"),
    ("media", "engine.tools.media.understanding:AnalyzeVideoTool"),
    ("documents", "engine.tools.files.documents:CreateDocumentTool"),
    ("documents", "engine.tools.files.documents:CreateSpreadsheetTool"),
    ("documents", "engine.tools.files.documents:CompileLatexTool"),
    ("documents", "engine.tools.files.documents:ListFontsTool"),
    ("documents", "engine.tools.media.model3d:Create3DModelTool"),
    ("documents", "engine.tools.media.midi:CreateMidiTool"),
    ("documents", "engine.tools.formats.fritzing:EditFritzingTool"),
    ("documents", "engine.tools.formats.fritzing:CreateFritzingTool"),
    ("documents", "engine.tools.formats.geodata:CreateGeoFileTool"),
    ("documents", "engine.tools.formats.geodata:ConvertGeoFileTool"),
    ("documents", "engine.tools.media.notation:CreateScoreTool"),
    ("coding", "engine.tools.files.sqlite:QuerySqliteTool"),
    ("documents", "engine.tools.files.sqlite:EditSqliteTool"),
    ("documents", "engine.tools.media.photos:ConvertPhotoTool"),
    ("documents", "engine.tools.formats.cad:EditKicadTool"),
    ("documents", "engine.tools.formats.cad:CreateKicadSchematicTool"),
    ("documents", "engine.tools.formats.cad:CreateDxfTool"),
    ("media", "engine.tools.media.subtitles:SubtitlesTool"),
    ("voice", "engine.tools.media.speakers:SpeakersTool"),
    ("coding", "engine.tools.formats.pim:MailArchiveTool"),
    ("documents", "engine.tools.formats.pim:CalendarContactsTool"),
    ("documents", "engine.tools.formats.fiscal:FiscalFilesTool"),
    ("documents", "engine.tools.formats.signatures:DigitalSignatureTool"),
    ("documents", "engine.tools.formats.signatures:PecMailTool"),
    ("documents", "engine.tools.formats.signatures:PctCheckTool"),
    ("documents", "engine.tools.media.diagrams:CreateDiagramTool"),
    ("coding", "engine.tools.formats.medical_imaging:MedicalImageTool"),
    ("coding", "engine.tools.formats.medical_imaging:AnonymizeDicomTool"),
    ("coding", "engine.tools.formats.health:ReadHealthFileTool"),
    ("coding", "engine.tools.formats.scientific_files:ReadSlideTool"),
    ("documents", "engine.tools.formats.finance:FinancialFilesTool"),
    ("documents", "engine.tools.media.graphics:CreateSvgTool"),
    ("documents", "engine.tools.media.graphics:ConvertGraphicTool"),
    ("documents", "engine.tools.formats.legislation:LegislationTool"),
    ("documents", "engine.tools.media.musician_files:CreateChordSheetTool"),
    ("documents", "engine.tools.media.musician_files:ConvertTablatureTool"),
    ("documents", "engine.tools.media.musician_files:CreateDawProjectTool"),
    ("documents", "engine.tools.media.audio:AudioFileTool"),
    ("documents", "engine.tools.media.instruments:InstrumentTool"),
    ("documents", "engine.tools.formats.legal_documents:WordRevisionsTool"),
    ("documents", "engine.tools.formats.legal_documents:PdfRedactionCheckTool"),
    ("core", "engine.tools.web.science_databases:ScienceDbTool"),
    ("core", "engine.tools.code.math:MathTool"),
    ("coding", "engine.tools.code.octave:OctaveRunTool"),
    ("coding", "engine.tools.files.notebook:EditNotebookTool"),
    ("coding", "engine.domains.computing.julia.tools:JuliaSessionTool"),
    ("coding", "engine.domains.computing.julia.tools:JuliaPkgTool"),
    ("coding", "engine.domains.computing.julia.tools:JuliaCheckTool"),
    ("coding", "engine.domains.computing.julia.tools:JuliaPerfTool"),
    ("coding", "engine.tools.code.language_packs:LangCheckTool"),
    ("coding", "engine.tools.code.language_packs:SqlDatabaseTool"),
    ("coding", "engine.tools.code.python_dev:PythonDevTool"),
    ("core", "engine.tools.code.python_dev:SolutionSearchTool"),
    ("desktop", "engine.tools.desktop.control:TakeScreenshotTool"),
    ("desktop", "engine.tools.desktop.control:MouseClickTool"),
    ("desktop", "engine.tools.desktop.control:KeyboardTypeTool"),
    ("desktop", "engine.tools.desktop.control:KeyboardKeyTool"),
    ("desktop", "engine.tools.desktop.volume:SystemVolumeTool"),
    ("desktop", "engine.tools.desktop.hardware_sensors:HardwareSensorsTool"),
    ("browser", "engine.tools.web.browser:BrowserTool"),
    ("media", "engine.tools.media.vision:AnalyzeImageTool"),
    ("media", "engine.tools.media.camera:LookThroughCameraTool"),
    ("media", "engine.tools.media.microphone:ListenHereTool"),
    ("voice", "engine.tools.media.voice_reply:SpeakRepliesTool"),
    ("media", "engine.tools.media.generation:GenerateImageTool"),
    ("media", "engine.tools.media.image_edit:EditImageTool"),
    ("media", "engine.tools.media.image_edit:UpscaleImageTool"),
    ("media", "engine.tools.media.generation:GenerateVideoTool"),
    ("media", "engine.tools.media.video:ExtendVideoTool"),
    ("media", "engine.tools.media.video:AddAudioToVideoTool"),
    ("media", "engine.tools.media.video_resize:ResizeVideoTool"),   # GRK-19 a copy at another resolution
    ("media", "engine.tools.media.generation:GenerateMusicTool"),
    ("media", "engine.tools.media.generation:TextToAudioTool"),
    ("media", "engine.tools.media.separation:SeparateAudioTool"),       # vocals / stems (owner, 2026-12-08)
    ("voice", "engine.tools.media.generation:TranscribeAudioTool"),
    ("voice", "engine.tools.media.voices:SaveVoiceTool"),
    ("voice", "engine.tools.media.voices:ListVoicesTool"),
    ("voice", "engine.tools.media.voices:SpeakWithVoiceTool"),
    ("automations", "engine.tools.personal.email:SendEmailTool"),
    ("automations", "engine.tools.personal.email:ReadEmailTool"),
    ("core", "engine.tools.media.vision:AskModelTool"),
    ("core", "engine.tools.orchestration.delegation:DelegateTaskTool"),
    ("core", "engine.tools.orchestration.delegation:DelegateParallelTool"),
    ("core", "engine.tools.orchestration.agent_list:ListAgentsTool"),
    ("knowledge", "engine.tools.personal.knowledge:SearchDocumentsTool"),
    ("knowledge", "engine.tools.personal.knowledge_document:ReadDocumentTool"),
    ("knowledge", "engine.tools.personal.knowledge:AddKnowledgeSourceTool"),
    ("knowledge", "engine.tools.personal.knowledge:ListKnowledgeSourcesTool"),
    ("automations", "engine.tools.personal.calendar:CalendarAddEventTool"),
    ("automations", "engine.tools.personal.calendar:CalendarListEventsTool"),
    ("automations", "engine.tools.personal.calendar:CalendarDeleteEventTool"),
    ("automations", "engine.tools.personal.calendar:CalendarExportTool"),
    ("automations", "engine.tools.personal.calendar:ContactsSaveTool"),
    ("automations", "engine.tools.personal.calendar:ContactsFindTool"),
    ("automations", "engine.tools.personal.scheduling:ScheduleTaskTool"),
    ("automations", "engine.tools.personal.scheduling:ListScheduledTasksTool"),
    ("automations", "engine.tools.personal.scheduling:CancelScheduledTaskTool"),
    ("memory", "engine.tools.personal.memory:UpdateWorkingMemoryTool"),
    ("memory", "engine.tools.personal.memory:RememberTool"),
    ("memory", "engine.tools.personal.memory:RecallTool"),
    ("core", "engine.tools.personal.recall:RecallContextTool"),        # the chat's own trimmed context (core)
    ("memory", "engine.tools.personal.memory:ForgetTool"),
    ("memory", "engine.tools.personal.skills:SaveSkillTool"),
    ("memory", "engine.tools.personal.skills:SearchSkillsTool"),
    ("memory", "engine.tools.personal.memory:SearchConversationsTool"),
    ("memory", "engine.tools.personal.user_actions:AddUserActionTool"),
    ("memory", "engine.tools.personal.user_actions:ListUserActionsTool"),
    ("channels", "engine.tools.personal.phone_message:SendToPhoneTool"),
    ("core", "engine.tools.web.mcp_web_tools:FindMcpServersTool"),        # MCP-W (engine/integrations/mcp_web.py)
    ("core", "engine.tools.web.mcp_web_tools:AddMcpServerTool"),
    ("mcp", "engine.tools.web.mcp_resources:McpResourcesTool"),           # resources and prompts of a connector
    ("core", "engine.tools.orchestration.workflow:RunWorkflowTool"),      # T26 scripted multi-agent workflows
    ("documents", "engine.tools.formats.document_edit:EditDocumentTool"),   # Pages / Word / ODT edits (a new copy)
    ("documents", "engine.tools.formats.sh3d_edit:Sh3dEditTool"),     # Sweet Home 3D edits (a new copy beside it)
    ("core", "engine.tools.artifacts.artifact_publish:ArtifactPublishTool"),   # artifacts (docs/ARTIFACTS.md §6)
    ("core", "engine.tools.artifacts.artifact_read:ArtifactReadTool"),
    ("core", "engine.tools.artifacts.artifact_list:ArtifactListTool"),
    ("core", "engine.tools.artifacts.artifact_data:ArtifactDataTool"),       # an artifact's shared database
    ("core", "engine.tools.artifacts.artifact_comments:ArtifactCommentsTool"),   # an artifact's comment threads
    ("core", "engine.tools.artifacts.chart_check:ChartCheckTool"),      # RG-1 readable chart colours (read-only)
    ("documents", "engine.tools.formats.pdf_ops:PdfOpsTool"),          # RG-2 the PDF toolkit (a new file beside it)
    ("documents", "engine.tools.formats.pdf_ops:PdfInfoTool"),         # RG-2 a PDF's structure (read-only)
    ("coding", "engine.tools.code.inspect_binary:InspectBinaryTool"),   # RG-12 read-only binary / app inspection
    ("core", "engine.tools.personal.diagnose:DiagnoseTurnTool"),       # SG-3 why a past turn came out wrong (read-only)
)


def build(features: Iterable[str] | None = None) -> list:
    """New instances of the catalogue's tools, in order; `features` limits them to those features (None = all)."""
    wanted = None if features is None else set(features)
    tools = []
    for feature, spec in TOOLS:
        if wanted is None or feature in wanted:
            module, name = spec.split(":")
            tools.append(getattr(importlib.import_module(module), name)())
    return tools


_BY_CLASS: dict[str, str] = {spec.rsplit(":", 1)[1]: feature for feature, spec in TOOLS}


def feature_of(tool) -> str | None:
    """The feature a tool belongs to: its catalogue entry, "agents" for a domain agent's tool, None for a tool added
    at run time from elsewhere (an MCP connector's, a runner's own chat tools: core); a tool that declares
    `requires_feature` (the fine-tuning tools: "finetuning") belongs to that feature."""
    own = getattr(tool, "requires_feature", None)
    if isinstance(own, str):
        return own
    found = _BY_CLASS.get(type(tool).__name__)
    if found is not None:
        return found
    module = type(tool).__module__
    if module.startswith("engine.domains."):
        return "agents"
    return "core" if module.startswith("engine.") else None
