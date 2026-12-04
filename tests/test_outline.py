from margin import outline
from margin.pdfdoc import PdfDoc


def test_structure_from_printed_contents(demo):
    d = PdfDoc(demo)
    det = outline.HeadingDetector(d)
    entries = det.run()
    assert det.source == "contents"
    by_title = {e["title"]: e for e in entries}
    assert by_title["Part I. Foundations"]["level"] == 1
    assert by_title["1. How Memory Works"]["level"] == 2
    assert by_title["1.1 Encoding"]["level"] == 3
    assert by_title["Part II. Techniques"]["level"] == 1
    # entries point at the real pages (title page + contents page come first)
    assert by_title["Part I. Foundations"]["page"] == 2
    assert by_title["3. Active Recall"]["page"] == 6
    # document order
    pages = [e["page"] for e in entries]
    assert pages == sorted(pages)


def test_helpers():
    assert outline.kwkey("Part II. Heuristics and Biases") == "part 2"
    assert outline.kwkey("Chapter 12: Threads") == "chapter 12"
    assert outline.core("1.2 Forgetting") == "forgetting"
    assert outline.core("Chapter 3: Active Recall") == "active recall"
