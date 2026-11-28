"""
Definitions of the computing tools (julia, security, sysadmin: their tool_schemas.py modules): the schemas are the
real contract under strict argument validation. Calls real models make must validate; calls run() refuses anyway are
refused by the schema with the expected shape.
"""

from __future__ import annotations

import pytest

from engine.domains.computing.julia import tools as julia
from engine.domains.computing.security import tools as security
from engine.domains.computing.sysadmin import tools as sysadmin
from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.operations import operation_specs

TOOLS = (*julia.PACK_TOOLS, *julia.AGENT_TOOLS, *security.MAIN_TOOLS, *security.AGENT_TOOLS, *sysadmin.MAIN_TOOLS,
         *sysadmin.AGENT_TOOLS)


def _check(tool_class, arguments):
    tool = tool_class()
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


def test_every_schema_is_valid_json_schema_and_every_catalogue_matches_the_action_enum():
    from jsonschema import Draft202012Validator

    for tool_class in TOOLS:
        tool = tool_class()
        definition = tool.definition()
        Draft202012Validator.check_schema(definition.input_schema)
        assert len(definition.description) <= 1200, tool.name
        specs = operation_specs(tool)
        for spec in specs.values():
            Draft202012Validator.check_schema(dict(spec.args))
        if specs:
            assert list(specs) == definition.input_schema["properties"]["action"]["enum"], tool.name


@pytest.mark.parametrize("tool_class, arguments", [
    (julia.JuliaSessionTool, {"code": "x = 1 + 1"}),
    (julia.JuliaSessionTool, {"action": "status"}),
    (julia.JuliaSessionTool, {"action": "reset"}),
    (julia.JuliaPkgTool, {"action": "status"}),
    (julia.JuliaPkgTool, {"action": "add", "packages": "DataFrames, CSV"}),
    (julia.JuliaPkgTool, {"action": "update"}),
    (julia.JuliaPkgTool, {"action": "compat", "environment": "project"}),
    (julia.JuliaCheckTool, {"action": "test", "filter": "parser"}),
    (julia.JuliaCheckTool, {"action": "format_check", "path": "src"}),
    (julia.JuliaPerfTool, {"action": "benchmark", "expression": "mysum($v)", "seconds": "2"}),
    (julia.JuliaPerfTool, {"action": "threads"}),
    (julia.JuliaSearchTool, {"query": "MethodError no method matching"}),
    (julia.JuliaReferenceTool, {"action": "run", "language": "octave", "code": "disp(1)"}),
    (julia.JuliaReferenceTool, {"action": "compare", "reference": [[1, 2], [3, 4]], "ported": "1 2 3 4"}),
    (julia.JuliaReferenceTool, {"action": "compare", "reference": 1.5, "ported": 1.5, "rtol": 0, "atol": "0"}),
    (security.SecAuditTool, {}),
    (security.SecAuditTool, {"checks": ["firewall", "ports"]}),
    (security.SecAuditTool, {"checks": "firewall"}),
    (security.SecReadTool, {"path": "scan.xml"}),
    (security.SecVulnsTool, {"action": "status"}),
    (security.SecVulnsTool, {"action": "scan", "target": "system"}),
    (security.SecVulnsTool, {"action": "scan", "sarif": "true"}),
    (security.SecVulnDbTool, {"ecosystems": ["pypi", "npm"]}),
    (security.SecMalwareTool, {"action": "scan", "path": "~/Downloads"}),
    (security.SecHardeningTool, {"action": "lynis"}),
    (security.SecNetScanTool, {"action": "networks"}),
    (security.SecNetScanTool, {"action": "scan", "target": "192.168.1.0/24", "profile": "services",
                               "top_ports": "50"}),
    (security.SecPasswordTool, {"password": "hunter2"}),
    (security.SecPasswordTool, {"password": "hunter2", "sha1": ""}),
    (security.SecPasswordTool, {"sha1": "5BAA61E4C9B93F3F0682250B6CF8331B7EE68FD8"}),
    (sysadmin.SysOverviewTool, {}),
    (sysadmin.SysServicesTool, {"name": "docker"}),
    (sysadmin.SysLogsTool, {"hours": "24", "priority": "ERR"}),
    (sysadmin.SysDisksTool, {"mode": "folders", "path": "~", "seconds": 30}),
    (sysadmin.SysNetworkTool, {"target": "example.org", "port": "443"}),
    (sysadmin.SysPackagesTool, {"package": "curl"}),
    (sysadmin.SysConfigTool, {"path": "/etc/fstab"}),
    (sysadmin.SysFixTool, {"action": "restart_service", "name": "docker"}),
    (sysadmin.SysFixTool, {"action": "restart_service", "service": "docker"}),
    (sysadmin.SysFixTool, {"action": "install_package", "package": "htop", "manager": "APT"}),
    (sysadmin.SysFixTool, {"action": "remove_package", "name": "htop"}),
    (sysadmin.SysFixTool, {"action": "end_process", "pid": "1234", "force": "true"}),
    (sysadmin.SysFixTool, {"action": "vacuum_journal", "size": "500M"}),
    (sysadmin.SysFixTool, {"action": "flush_dns"}),
    (sysadmin.SysFixTool, {"action": "edit_config", "path": "/etc/fstab", "find": "defaults", "replace": "noatime"}),
])
def test_calls_real_models_make_still_validate(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert not check.violations, check.violations


@pytest.mark.parametrize("tool_class, arguments", [
    # values run() reads as its default or ignores: the schema must not refuse them
    (julia.JuliaPkgTool, {"action": "status", "environment": "global"}),            # anything but default: project
    (julia.JuliaSearchTool, {"query": "broadcasting", "where": "stackoverflow"}),   # unknown site: all
    (security.SecAuditTool, {"checks": ["firewall", "antivirus"]}),                 # unknown checks ignored
    (security.SecVulnsTool, {"action": "scan", "target": "folder"}),                # anything else: project
    (sysadmin.SysLogsTool, {"priority": "debug"}),
    (sysadmin.SysLogsTool, {"priority": "3"}),
    (sysadmin.SysLogsTool, {"priority": "loud"}),                                    # unknown: warning
    (sysadmin.SysDisksTool, {"mode": "summary"}),                                    # unknown: usage
    (sysadmin.SysFixTool, {"action": "restart_service", "name": "docker", "scope": "global"}),
])
def test_values_the_code_defaults_or_ignores_validate(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert not check.violations, check.violations


@pytest.mark.parametrize("tool_class, arguments", [
    (julia.JuliaSessionTool, {"action": "run"}),                       # run() fails: empty code
    (julia.JuliaPkgTool, {"action": "add"}),                             # pkg_program: add needs the names
    (julia.JuliaPerfTool, {"action": "profile"}),                        # needs the expression
    (julia.JuliaReferenceTool, {"action": "run", "code": "disp(1)"}),    # language octave or r
    (julia.JuliaReferenceTool, {"action": "compare", "reference": [1]}),
    (julia.JuliaReferenceTool, {"action": "compare", "reference": 1, "ported": 1, "rtol": -1}),
    (security.SecVulnDbTool, {"ecosystems": []}),
    (security.SecMalwareTool, {"action": "scan"}),
    (security.SecNetScanTool, {"action": "scan"}),
    (security.SecPasswordTool, {"sha1": "not-a-hash"}),
    (sysadmin.SysFixTool, {"action": "end_process"}),
    (sysadmin.SysFixTool, {"action": "edit_config", "path": "/etc/fstab", "find": "", "replace": "x"}),
    (sysadmin.SysFixTool, {"action": "renew_dhcp"}),
    (sysadmin.SysFixTool, {"action": "install_package", "package": "x", "manager": "pip"}),   # FixError
    (security.SecReadTool, {"path": "a.txt", "format": "pdf"}),          # readers: not a security format
    (security.SecNetScanTool, {"action": "scan", "target": "10.0.0.1", "profile": "aggressive"}),
])
def test_calls_run_refuses_anyway_are_refused_with_the_shape(tool_class, arguments):
    check = _check(tool_class, arguments)
    assert check.violations and check.expected


def test_package_names_split_a_one_item_list_the_argument_check_made():
    check = _check(julia.JuliaPkgTool, {"action": "add", "packages": "DataFrames, CSV@1.10"})
    assert julia.package_names(check.arguments["packages"]) == ["DataFrames", "CSV@1.10"]
    assert julia.package_names("Plots Makie") == ["Plots", "Makie"]
    assert julia.package_names(None) == []


def test_compare_honours_a_zero_tolerance():
    import asyncio
    from types import SimpleNamespace

    tool = julia.JuliaReferenceTool()
    context = SimpleNamespace()
    exact = asyncio.run(tool.run({"action": "compare", "reference": [1.0], "ported": [1.0 + 1e-13], "rtol": 0,
                                  "atol": 0}, context))
    assert '"equal": false' in exact.output
    loose = asyncio.run(tool.run({"action": "compare", "reference": [1.0], "ported": [1.0 + 1e-13]}, context))
    assert '"equal": true' in loose.output


def test_annotations_state_only_verified_hints():
    hints = {tool_class.name: tool_class().definition().annotations.to_mcp() for tool_class in TOOLS}
    assert hints["sys_fix"]["destructiveHint"] is True and hints["sys_fix"]["openWorldHint"] is True
    assert hints["sys_overview"] == {"readOnlyHint": True, "idempotentHint": True, "openWorldHint": False}
    assert hints["sys_network"]["openWorldHint"] is True
    assert "openWorldHint" not in hints["sys_packages"]                  # winget may query its sources
    assert hints["sec_password"]["openWorldHint"] is True and hints["sec_password"]["readOnlyHint"] is True
    assert hints["sec_audit"]["openWorldHint"] is False
    assert hints["julia_search"] == {"readOnlyHint": True, "openWorldHint": True}
