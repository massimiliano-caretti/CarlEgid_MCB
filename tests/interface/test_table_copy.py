"""
GRK-21, "Copy table" on a table of an answer (interface/js/utils/table_copy.js): the HTML form is rebuilt from the
cells' text only (nothing of the page's markup, escaped), the plain form is TSV with one line per row and no tab or
line break left inside a cell; the button is added once per table, only to a complete part of the answer.
"""

from __future__ import annotations

from tests.interface.test_review_interface import JS, needs_node, run_node


@needs_node
def test_the_two_forms_keep_rows_and_columns_and_carry_no_markup():
    out = run_node("""
const M = await import("__JS__/utils/table_copy.js");
const rows = [["Città", "Abitanti"], ["Pisa\\t(PI)", "90\\n000"], ["<b>x</b> & \\"y\\"", ""]];
console.log(JSON.stringify({ text: M.tableText(rows), html: M.tableHtml(rows, 1), cell: M.cellText("  a \\r\\n b  ") }));
""")
    assert out["text"] == "Città\tAbitanti\nPisa (PI)\t90 000\n<b>x</b> & \"y\"\t"
    assert out["html"] == ("<table><thead><tr><th>Città</th><th>Abitanti</th></tr></thead><tbody>"
                           "<tr><td>Pisa (PI)</td><td>90 000</td></tr>"
                           "<tr><td>&lt;b&gt;x&lt;/b&gt; &amp; &quot;y&quot;</td><td></td></tr></tbody></table>")
    assert out["cell"] == "a b"


def test_the_button_is_wired_once_per_table_and_never_while_streaming():
    source = (JS / "utils" / "table_copy.js").read_text(encoding="utf-8")
    assert 'classList.contains("table-block")' in source                 # once per table
    assert '"text/html"' in source and '"text/plain"' in source and "copyToClipboard(text)" in source
    markdown = (JS / "utils" / "markdown.js").read_text(encoding="utf-8")
    assert "if (highlight) enhanceTables(container);" in markdown         # a streaming tail is not decorated
    css = (JS.parent / "css" / "chat.css").read_text(encoding="utf-8")
    assert ".table-copy" in css and "@media (hover: none)" in css
