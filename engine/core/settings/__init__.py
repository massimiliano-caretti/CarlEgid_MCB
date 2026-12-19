"""
Loading of the engine configuration.

Reads `config/settings.yaml` and exposes it as typed objects (dataclasses),
with the paths already resolved (expansion of "~" and paths relative to the project).
A single shared instance is obtained with `get_settings()`.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: agent, config_files, data, everyday, formats, integrations, models, safety,
# science_engineering, voice, root, loading. Every name of the old module stays importable from here: its imports,
# then its definitions (re-exports).
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from engine.core.settings.agent import (
    AgentSettings,
    LoopSettings,
)
from engine.core.settings.config_files import (
    DEFAULT_CONFIG_PATH,
    LOCAL_CONFIG_SUFFIX,
    PROJECT_ROOT,
    load_raw_config,
    local_config_path,
    merge_config,
    resolve_executable,
    resolve_path,
)
from engine.core.settings.data import (
    BackupSettings,
    BatchJobSettings,
    KnowledgeSettings,
    MemorySettings,
    StorageSettings,
)
from engine.core.settings.features import FeaturesSettings  # noqa: F401
from engine.core.settings.performance import PerformanceSettings, TelemetrySettings  # noqa: F401
from engine.core.settings.everyday import (
    HistorySettings,
    PresenceSettings,
    WritingSettings,
)
from engine.core.settings.domain_agents import (
    AcademicSettings,
    CookingSettings,
    FitnessSettings,
    GarminSettings,
    MusicSettings,
    PersonalFinanceSettings,
    PsychologySettings,
    SocialScienceSettings,
    ArgusSettings,
    SocietySettings,
    TeacherSettings,
    TranslationSettings,
    TravelSettings,
    _default_emergency_numbers,
    _default_staples,
)
from engine.core.settings.formats import (
    CadSettings,
    DiagramsSettings,
    FinanceSettings,
    FiscalSettings,
    FritzingSettings,
    GeoSettings,
    GraphicsSettings,
    HealthSettings,
    JuliaSettings,
    LangpacksSettings,
    LegalDocsSettings,
    LegislationSettings,
    MathSettings,
    MedImagingSettings,
    MidiSettings,
    Model3DSettings,
    Scene3DSettings,
    MusicFilesSettings,
    NotationSettings,
    PhotoSettings,
    PimSettings,
    PythonPackSettings,
    ScienceSettings,
    SignaturesSettings,
    SqliteSettings,
    SubtitleSettings,
    VideoSettings,
)
from engine.core.settings.integrations import (
    BrowserAgentSettings,
    CameraSettings,
    ComfyUISettings,
    EmailSettings,
    HomeAssistantSettings,
    LocationSettings,
    ScienceDbSettings,
)
from engine.core.settings.models import (
    EditorCompletionSettings,
    EnginesSettings,
    LlamaCppSettings,
    ModelFoldersSettings,
    RemoteModelsSettings,
    OllamaSettings,
    ResidencySettings,
    RouterSettings,
    SteeringSettings,
    VirtualContextSettings,
    WebSettings,
)
from engine.core.settings.assets3d import Assets3DSettings
from engine.core.settings.lab import LabSettings, ReasoningSettings
from engine.core.settings.games import GamesSettings
from engine.core.settings.llm_wiki import LlmWikiSettings
from engine.core.settings.agent_tool_runs import DesktopAgentSettings
from engine.core.settings.safety import (
    DEFAULT_DELETION_SNAPSHOT_SKIP,
    AuthSettings,
    SafetySettings,
    ToolsSettings,
)
from engine.core.settings.science_engineering import (
    AeronauticsSettings,
    AgricultureSettings,
    AstronauticsSettings,
    AstronomySettings,
    BioinformaticsSettings,
    BiologySettings,
    ChemistrySettings,
    ElectricalSettings,
    ElectronicsSettings,
    FabricationSettings,
    GeographySettings,
    MathematicsSettings,
    MlResearchSettings,
    OctaveSettings,
    PhysicsSettings,
    RoboticsSettings,
    SecurityAgentSettings,
    SysadminSettings,
    VehiclesSettings,
)
from engine.core.settings.voice import (
    AudioSettings,
    SpeechSettings,
)
from engine.core.settings.root import (
    InterfaceSettings,
    MediaSettings,
    PathSettings,
    ServerSettings,
    Settings,
    UpdatesSettings,
)
from engine.core.settings.loading import (
    INTEGRATION_DEFAULTS,
    _build_settings,
    _construct_settings,
    _section,
    integration_options,
    unknown_keys,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "get_settings": "loading",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
