"""
PC-7.3, `/agents` in the terminal chat (carlegid_cli/session_commands.py): the custom agents, domain agents and
roles this user may call (GET /api/agents, a fake client here); with a name that agent answers the next messages,
the same as --agent NAME; "off" goes back to CarlEgid.
"""

from __future__ import annotations

from tests.support.cli_session_fakes import FakeClient, cli_session  # first: the CLI's path
from carlegid_cli.session_commands import SessionCommands

AGENTS = {"agents": [{"name": "mine", "description": "my agent"}], "domain_agents": [{"name": "physics", "label": "P"}],
          "roles": [{"name": "planner", "label": "Planner", "description": "plans"},
                    {"name": "tester", "label": "Tester", "description": "tests"}]}


class AgentsClient(FakeClient):
    def get(self, path: str):
        if path.startswith("/api/agents"):
            self.calls.append(("GET", path, None))
            return AGENTS
        return super().get(path)


def commands(*argv: str):
    client = AgentsClient()
    session, _ = cli_session(client, "chat", *argv)
    return client, session, SessionCommands(session, ask=lambda question: "yes")


def test_agents_lists_custom_domain_and_roles():
    client, session, run = commands("--chat", "c1")
    assert run.handles("agents")
    run.run("agents", "")
    text = session.err.getvalue()
    assert "@mine  [custom agent]  my agent" in text and "@physics  [domain agent]" in text
    assert "@planner  [role]  plans" in text and "@tester  [role]  tests" in text
    assert client.calls[-1] == ("GET", "/api/agents?conversation_id=c1", None)


def test_agents_name_chooses_the_agent_of_the_next_messages_and_off_goes_back():
    _, session, run = commands()
    run.run("agents", "@tester")
    assert session.agent == "tester" and "tester answers your next messages" in session.err.getvalue()
    run.run("agents", "nobody")
    assert session.agent == "tester" and "no agent named nobody" in session.err.getvalue()
    run.run("agents", "off")
    assert session.agent is None


def test_the_help_names_agents():
    from carlegid_cli.session_commands import HELP

    assert "/agents [name|off]" in HELP
