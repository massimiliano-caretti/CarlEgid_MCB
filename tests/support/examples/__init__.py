"""
Executable examples of the canonical tool model (docs/TOOL_MODEL.md "Executable examples"), run by
tests/unit/tools/framework/test_tool_examples.py:

  tools.py          (a) ExampleUnitsTool: a static tool with input_schema, annotations and an operation catalogue
                    (b) ExampleWordCountTool: a tool with output_schema that fills ToolResult.structured
  invoke_example.py (c) one call through engine/agents/loop/invoke.invoke_tool (the checked path for calls that do not
                        come from a model's turn)
  mcp_example.py    (d) `carlegid mcp-serve` (the CLI's real McpServer) in process, its engine side answered by the
                        engine's own mcp_server functions: initialize, tools/list and tools/call of the example tools

They are minimal on purpose: copy one as the starting point of a new tool.
"""
