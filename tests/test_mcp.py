"""MCP tools in 'direct' mode (no Margin window running)."""
import pytest

pytest.importorskip("mcp")

from margin import mcp_server as M  # noqa: E402
from margin.pdfdoc import PdfDoc  # noqa: E402


def test_outline_and_section(demo):
    out = M.get_outline(demo, max_level=1)
    assert "Part I. Foundations" in out and "1.1 Encoding" not in out
    sec = M.read_section(demo, "Active Recall")
    assert "flashcard" in sec.lower()
    assert "Spaced Repetition" not in sec.split("\n")[0]


def test_highlight_note_and_notebook(demo):
    msg = M.add_highlight(demo, "Testing yourself is one of the most reliable ways to learn",
                          color="green", note="exam tip")
    assert "saved into the PDF" in msg
    M.add_sticky_note(demo, 5, "check this")
    anns = PdfDoc(demo).all_annots()
    assert {a.kind for a in anns} == {"Highlight", "Text"}
    assert "exam tip" in M.list_annotations(demo)
    M.append_to_notebook(demo, "- first note")
    M.append_to_notebook(demo, "- second note")
    assert M.read_notebook(demo).count("note") == 2


def test_bad_input_is_explained(demo):
    with pytest.raises(ValueError):
        M.add_highlight(demo, "this text is nowhere in the document")
    with pytest.raises(ValueError):
        M.read_pages(demo, 999)
