"""
carlegid_sdk: CarlEgid from scripts, other projects, folders and notebooks (docs/SDK_PLAN.md). Standard library only,
Python 3.10+; every call goes through the engine's HTTP API (permissions, sandbox and network gate stay the engine's).

    from carlegid_sdk import CarlEgidOptions, query

    async for message in query("Summarise README.md", CarlEgidOptions(cwd="~/project")):
        print(message)

carlegid_client (the small HTTP client, kept as it was) is the transport underneath and stays importable.
Distribution: carlegid-sdk (`pip install ./integrations/python-client`); the old name carlegid-client is an alias
(integrations/python-client/carlegid-client-alias). Command: `carlegid-sdk tool new | register` (cli.py). Changes: CHANGELOG.md.
"""

from carlegid_client import CarlEgidClient as HttpClient, CarlEgidError
from carlegid_sdk.compat import CarlEgidCompatibilityWarning, Renamed
from carlegid_sdk.folders import FolderReport, for_each_file
from carlegid_sdk.nightly import NightlyJob, tonight
from carlegid_sdk.messages import (AssistantMessage, ErrorMessage, Message, PermissionRequest, RawEvent, ResultMessage,
                                   StatusMessage, SystemMessage, TextDelta, ToolResult, ToolUse, Usage, parse_event)
from carlegid_sdk.notebook import ComparisonTable, TraceView, compare, repeatable, trace
from carlegid_sdk.options import CarlEgidOptions, Policy
from carlegid_sdk.permissions import Allow, Ask, Deny, ToolPermissionContext
from carlegid_sdk.session import AsyncCarlEgid, CarlEgidClient, Transport, query
from carlegid_sdk.structured import StructuredOutputError, StructuredResult, ask_structured
from carlegid_sdk.tools import SdkMcpServer, SdkTool, create_mcp_server, tool
from carlegid_sdk.turn_result import TurnResult
from carlegid_sdk.version import __version__

__all__ = ["Allow", "Ask", "AssistantMessage", "AsyncCarlEgid", "ComparisonTable", "Deny", "ErrorMessage",
           "FolderReport", "CarlEgidClient", "CarlEgidCompatibilityWarning", "CarlEgidError", "CarlEgidOptions",
           "HttpClient", "Message", "NightlyJob", "PermissionRequest", "Policy", "RawEvent", "Renamed", "ResultMessage", "SdkMcpServer",
           "SdkTool", "StatusMessage", "StructuredOutputError", "StructuredResult", "SystemMessage", "TextDelta",
           "ToolPermissionContext", "ToolResult", "TraceView", "ToolUse", "Transport", "TurnResult", "Usage",
           "ask_structured", "compare", "__version__", "create_mcp_server", "for_each_file", "parse_event", "query", "repeatable", "tonight", "tool", "trace"]
