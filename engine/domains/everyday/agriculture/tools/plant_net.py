"""The AgriPlantNetTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.agriculture import tool_schemas as schemas
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult, resolve_target
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.everyday.agriculture.tools.common import _declared, _options, _require, _result, _with_quarantine
from engine.core.service_views import SettingsView


class AgriPlantNetTool(DomainTool):
    name = "agri_plantnet"
    group = "web"
    read_only = True
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    description = (
        "Identifies a plant from a photo with the Pl@ntNet API (my-api.plantnet.org): the PHOTO IS SENT to Pl@ntNet "
        "after the user's consent, with the user's own API key (environment variable PLANTNET_API_KEY or CarlEgid's "
        "secrets file; without a key nothing is sent). Returns the top candidates with Pl@ntNet's scores, common "
        "names and family, and the EU quarantine-pest warning when one matches. Uses httpx when installed "
        "(availability: see doctor / capability discovery). Try agri_identify (offline) first."
    )
    annotations = ToolAnnotations(open_world_hint=True)
    input_schema = schemas.PLANTNET_SCHEMA

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        return "Pl@ntNet (my-api.plantnet.org)"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.agriculture import AgricultureError, identify
        from engine.integrations.channels.base import SecretStore

        problem = _require(context, ["httpx"])
        if problem:
            return ToolResult.failure(problem)
        image = resolve_target(str(arguments.get("path") or ""), self.path_base(context))
        if not image.is_file():
            return ToolResult.failure(f"photo not found: {image}")
        services: SettingsView = context.services
        store = SecretStore(Path(services.settings.paths.data_dir) / "secrets", "plantnet_api_key",
                            "PLANTNET_API_KEY")
        key = store.token()
        if not key:
            return ToolResult.failure("No Pl@ntNet API key: the user creates a free one at https://my.plantnet.org "
                                      "and sets the environment variable PLANTNET_API_KEY (or the file "
                                      f"{store.path}, readable only by the user). Nothing was sent.")
        refusal = await _declared(context, "plantnet", f"send the photo {image.name} to Pl@ntNet for identification")
        if refusal:
            return ToolResult.failure(refusal)
        top_k = max(1, min(20, int(arguments.get("top_k") or _options(context).top_k)))
        language = str(getattr(context, "language", "") or "en").split("-")[0].split("_")[0].lower() or "en"
        try:                    # the common names in the chat's language, not always English (review 2026-10-29)
            candidates = await identify.plantnet(image, key, str(arguments.get("organ") or "auto"),
                                                 str(arguments.get("project") or "all"), language, top_k,
                                                 url_template=getattr(_options(context), "plantnet_url",
                                                                      identify.PLANTNET_URL))
        except AgricultureError as exc:
            return ToolResult.failure(str(exc))
        except Exception as exc:
            return ToolResult.failure(f"Pl@ntNet not reached: {exc}")
        candidates, notes = _with_quarantine(candidates, context)
        notes += ["source: Pl@ntNet (plantnet.org); scores are Pl@ntNet's, not certainties",
                  "confirm with an expert before acting"]
        return _result("agri plantnet", {"candidates": candidates}, context, notes)
