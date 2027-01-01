"""run_shell does what bash does with the same line: same files, same output (found 2026-12-26: `${name}` and `$$` replaced
before the shell read them, quotes added around a path inside the text of a file)."""

import asyncio
import subprocess

import pytest

from engine.core.platform.os_support import is_windows

SCRIPT = r"""name='a b'; list=(x 'y z')
cat > a.js <<'EOF'
const show = (n) => `$${n} ${name} $$ %h %%`;   // it's in @PROJECT@/data
EOF
cat > b.txt <<EOF
${name} \${name} ${#list[@]} ${list[1]} $((1 << 2))
EOF
printf 'all:\n\techo $(X) $$Y $@\n' > Makefile
for f in a.js Makefile; do printf '%s %s\n' "${f}" "${f%.*}"; done
printf 'è € 日本\r\nend' > "c d.txt"
echo "${name/b/-}" 'C:\new' | sed -E 's/(a) (.)/\2&\1$/'
"""


@pytest.mark.skipif(is_windows(), reason="bash")
def test_a_line_runs_as_bash_runs_it(services, tmp_path):
    from engine.tools.code.execution import RunShellTool
    from engine.tools.framework.base import ToolContext

    async def emit(_event):
        return None

    made, printed = {}, {}
    for kind in ("bash", "tool"):
        project = tmp_path / kind / "my project"
        project.mkdir(parents=True)
        command = SCRIPT.replace("@PROJECT@", str(project))
        if kind == "bash":
            printed[kind] = subprocess.run(["/bin/bash", "-c", command], cwd=project, capture_output=True, text=True).stdout
        else:
            chat = services.conversations.create_conversation()["id"]
            context = ToolContext(conversation_id=chat, model_name="m", services=services, emit=emit,
                                  project_root=project, computer_access=True)
            tool = RunShellTool()
            result = asyncio.run(tool.run(tool.expand_arguments({"command": command}, context), context))
            assert result.ok, result.output
            printed[kind] = result.output
        made[kind] = {path.name: path.read_bytes().replace(str(project).encode(), b"@") for path in project.iterdir()}
    assert made["tool"] == made["bash"] and len(made["bash"]) == 4
    assert printed["bash"].strip() in printed["tool"]
