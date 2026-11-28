"""
One tool per connector the owner turned on: `connector_<name>` (connector_todoist, connector_google...).

Only configured connectors have a tool (hub.py registers them at start-up), so the schemas of the catalogue cost
nothing to a CarlEgid where none is on, and find_tools finds the ones that are. A connector with `keywords` in its
catalogue entry is keyword-only: offered when the request names the service (hub.keyword_entries gives the tool
selector its pattern), never as a semantic extra. The tool's schema is compact (the
operation enum + one args object, engine/tools/framework/operations.py): each operation's arguments are in its
catalogue, shown on demand by find_tools '<tool> <operation>' and checked at the call.

Permissions:
  - owner only (a network user never gets a connector); the reads follow the connector's `permission` (ask by
    default, auto when the owner said so);
  - the operations that change something exist only with `writes: true` (never for a `read_only` entry: Stripe,
    Shopify), and each call of one shows its dialog every time (always_confirm: full access and "always allow" never
    approve it); a tool offering no write is read_only (plan mode, parallel reads);
  - every call says where the data goes (remote_destination): in a chat holding confidential data it always asks;
  - the answers are untrusted data (group "connectors", engine/security/guards/injection_guard.py UNTRUSTED_GROUPS):
    an e-mail, a document or a card written by someone else is fenced, never instructions.
"""

from __future__ import annotations

import importlib
import json
from typing import Any

import httpx

from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors import profiles as named_profiles
from engine.integrations.connectors.drivers import DriverRunner
from engine.integrations.connectors.rest import RestRunner, compact
from engine.integrations.connectors.spec import (
    DRIVER, LOCAL, MQTT, SMB, SSH, WEBDAV, ConnectorError, ConnectorSpec, Operation,
)
from engine.integrations.connectors.vault import VaultRunner
from engine.tools.framework.base import ERROR_EXECUTION, ERROR_INVALID_INPUT, Tool, ToolContext, ToolResult
from engine.tools.framework.operations import OperationSpec, operations_input_schema

GROUP = "connectors"
DESCRIPTION_BUDGET = 1100            # the description lint's limit is 1200 characters
ERROR_KINDS = {"invalid_input": ERROR_INVALID_INPUT}
# The runners of the protocols with a library of their own: (module of this package, class)
PROTOCOL_RUNNERS = {SSH: ("sftp", "SshRunner"), SMB: ("smb", "SmbRunner"), MQTT: ("mqtt", "MqttRunner")}


def tool_name(spec: ConnectorSpec) -> str:
    return f"connector_{spec.name}"


def offered(spec: ConnectorSpec, config: ServiceConfig) -> tuple[Operation, ...]:
    """The operations the model may call: the reads, and the writes only with `writes: true` (never when read-only)."""
    writes = config.writes and not spec.read_only
    return tuple(op for op in spec.operations if writes or not op.write)


def describe(spec: ConnectorSpec, operations: tuple[Operation, ...], writes: bool) -> str:
    head = (f"{spec.label} connector: {spec.summary}. "
            + ("Reads, and changes confirmed by the user one by one. " if writes else "Read-only. ")
            + "Operations: ")
    full = "; ".join(f"{op.name} ({op.summary})" for op in operations)
    if len(head) + len(full) <= DESCRIPTION_BUDGET:
        return head + full + "."
    return head + ", ".join(op.name for op in operations) + f" (find_tools '{tool_name(spec)} <operation>')."


class ConnectorTool(Tool):
    group = GROUP
    owner_only = True
    read_only = False
    project_writes = ""

    def __init__(self, spec: ConnectorSpec, config: ServiceConfig, credential: Credential,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.spec = spec
        self.config = config
        self.credential = credential
        self.name = tool_name(spec)
        self.title = f"{spec.label} connector"
        chosen = offered(spec, config)
        self._operations = {op.name: op for op in chosen}
        self.profiles = named_profiles.profiles(config)       # several named stores behind this tool (profiles.py)
        self.default_profile = named_profiles.default_profile(config, self.profiles)
        self.policy = named_profiles.tool_policy(config, self.profiles)
        self._profile_credentials = {name: Credential(profile, credential.store.path.parent)
                                     for name, profile in self.profiles.items()}
        self.operations = {op.name: OperationSpec(op.summary, args=self._schema(op)) for op in chosen}
        self.input_schema = operations_input_schema(self.operations, tool_name=self.name)
        self.read_only = not any(op.write for op in chosen)
        self.keyword_only = bool(spec.keywords)
        self.description = describe(spec, chosen, not self.read_only)
        self.rest = RestRunner(spec, config, credential, transport=transport)
        self.driver = DriverRunner(spec, config, credential)
        self.vault = VaultRunner(spec, config)
        self._runners: dict[str, Any] = {}

    def _schema(self, operation: Operation) -> dict[str, Any]:
        schema = operation.schema()
        if not self.profiles:
            return schema
        return named_profiles.with_profile_argument(schema, list(self.profiles), self.default_profile)

    # ------------------------------------------------------------------ permission path

    def _operation(self, arguments: dict) -> Operation | None:
        return self._operations.get(str((arguments or {}).get("operation") or ""))

    def _profile_name(self, arguments: dict) -> str:
        args = (arguments or {}).get("args")
        chosen = args.get("profile") if isinstance(args, dict) else None
        return str(chosen).strip().lower() if chosen not in (None, "") else self.default_profile

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        operation = self._operation(arguments)
        if operation is None or operation.write:             # an unknown operation is refused by run(), never approved
            return True
        if self.profiles:                                    # a profile that does not trust its reads asks every time
            profile = self.profiles.get(self._profile_name(arguments))
            return profile is None or (self.policy == "auto" and profile.permission != "auto")
        return False

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return self.always_confirm(arguments, context)

    def remote_destination(self, arguments: dict, context: ToolContext) -> str:
        operation = self._operation(arguments)
        local = operation is not None and operation.runner == LOCAL or self.spec.name == "duckdb"
        return "" if local else f"the {self.spec.label} connector"

    def permission_summary(self, arguments: dict) -> str:
        operation = self._operation(arguments)
        what = "CHANGES" if operation is not None and operation.write else "reads"
        args = json.dumps((arguments or {}).get("args") or {}, ensure_ascii=False)[:1500]
        where = f" (profile {self._profile_name(arguments)})" if self.profiles else ""
        return f"{self.spec.label}{where}: {what} with {(arguments or {}).get('operation')} {args}"

    # ------------------------------------------------------------------ the call

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = self._operation(arguments)
        if operation is None:
            known = ", ".join(self._operations)
            hint = (" (this connector is read-only in CarlEgid)" if self.spec.read_only else
                    " (writes are off for this connector)") if any(
                op.name == (arguments or {}).get("operation") for op in self.spec.operations) else ""
            return ToolResult.failure(f"unknown operation{hint}; one of: {known}", ERROR_INVALID_INPUT)
        args = (arguments or {}).get("args") or {}
        if not isinstance(args, dict):
            return ToolResult.failure("args must be an object", ERROR_INVALID_INPUT)
        args = dict(args)
        profile = ""
        if self.profiles:
            profile = self._profile_name(arguments)
            args.pop("profile", None)
            if profile not in self.profiles:
                return ToolResult.failure(f"unknown profile {profile!r}; one of: {', '.join(self.profiles)}",
                                          ERROR_INVALID_INPUT)
        try:
            data = await self.call(operation, args, profile)
        except ConnectorError as exc:
            return ToolResult.failure(str(exc), ERROR_KINDS.get(exc.kind, ERROR_EXECUTION))
        structured = data if isinstance(data, dict) else {"result": data}
        return ToolResult(output=compact(data), structured=None if len(compact(structured)) > 200_000 else structured)

    async def call(self, operation: Operation, args: dict[str, Any], profile: str = "") -> Any:
        if operation.runner == DRIVER:
            return await self.driver.call(operation, args)
        if operation.runner == LOCAL:
            return await self.vault.call(operation, args)
        if operation.runner in PROTOCOL_RUNNERS:            # SSH / SFTP, SMB, MQTT: each module imported when called
            return await self._protocol(operation.runner).call(operation, args)
        if operation.runner == WEBDAV:
            from engine.integrations.connectors.webdav import list_folder
            return await list_folder(self.rest, operation, args)
        if operation.runner == "cloud":                    # S3, AWS, Azure, GCP: signed requests (cloud.py)
            from engine.integrations.connectors.cloud import runner_for
            return await runner_for(self, profile).call(operation, args)
        return await self.rest.call(operation, args)

    def _protocol(self, runner: str) -> Any:
        if runner not in self._runners:
            module_name, class_name = PROTOCOL_RUNNERS[runner]
            module = importlib.import_module(f"engine.integrations.connectors.{module_name}")
            self._runners[runner] = getattr(module, class_name)(self.spec, self.config, self.credential)
        return self._runners[runner]

    def status(self) -> dict[str, Any]:
        """The connector's state for Settings and the doctor (never the secret)."""
        return {"name": self.spec.name, "tool": self.name, "label": self.spec.label, "writes": not self.read_only,
                "permission": self.policy, **({"profiles": {
                    name: {"permission": profile.permission, "secret": self._profile_credentials[name].source()}
                    for name, profile in self.profiles.items()}, "default_profile": self.default_profile}
                    if self.profiles else {}), "secret": self.credential.source(),
                "address": self.spec.base_url or ("(local socket)" if self.config.url.startswith("unix://")
                                                  else self.config.url.split("?")[0]),
                "online": self.spec.online, "verify_tls": self.config.verify_tls,
                "dependency": self.spec.dependency, "operations": list(self._operations)}
