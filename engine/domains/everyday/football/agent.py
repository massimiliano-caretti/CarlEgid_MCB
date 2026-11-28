"""
The "football" domain agent (Football slip, Serie A / B): match probabilities, value against the bookmakers and the
betting slip, every number computed in engine/domains/everyday/football (the method in football.md, the tools in
tools/). Its tools are CarlEgid tools like the others, so CarlEgid's MCP server offers them to MCP clients too.

Data: football-data.co.uk (free, no account), kept in <data_dir>/football/football-data and refreshed by
football_data update; what the backtest measured in <data_dir>/football/learned.json (defaults in learned.py).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.football.report_check import problems
from engine.domains.framework.agent_files import load_agent
from engine.domains.everyday.football.tools import AGENT_TOOLS, FOOTBALL_DATA, TOTOCALCIO_SITE

AGENT = load_agent(Path(__file__).with_name("football.md"), agent_tools=AGENT_TOOLS, online=(FOOTBALL_DATA, TOTOCALCIO_SITE),
                   report_check=problems)
