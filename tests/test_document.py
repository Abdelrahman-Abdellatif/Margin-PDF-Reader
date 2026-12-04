import pymupdf

from margin.pdfdoc import PdfDoc


def _hl(doc, page, word_index=0, color="#ffd54f", note=""):
    w = doc.words(page)[word_index]
    return doc.add({"kind": "Highlight", "page": page, "quads": [(w.x0, w.y0, w.x1, w.y1)],
                    "color": color, "content": note})


def _count(path):
    with pymupdf.open(path) as d:
        return sum(1 for p in d for _ in p.annots())


def test_many_saves_keep_every_annotation(demo):
    """Regression: a second incremental save used to drop the first one's annotations."""
    d = PdfDoc(demo)
    for k in range(6):
        _hl(d, 3 + k % 4, k)
        d.save()
    d.close()
    assert _count(demo) == 6


def test_edit_delete_undo_redo_survive_reload(demo):
    d = PdfDoc(demo)
    x1 = _hl(d, 3)
    x2 = _hl(d, 4, 2)
    d.save()
    d.update(3, x1, content="remember this", color="#9ee09e")
    d.delete(4, x2)
    d.save()
    d.undo()          # brings the deleted one back
    d.save()
    d.close()
    d = PdfDoc(demo)
    anns = d.all_annots()
    assert len(anns) == 2
    assert any(a.content == "remember this" and a.color == "#9ee09e" for a in anns)


def test_all_annotation_kinds_roundtrip(demo):
    d = PdfDoc(demo)
    w = d.words(3)
    for kind in ("Highlight", "Underline", "StrikeOut"):
        d.add({"kind": kind, "page": 3, "quads": [(w[0].x0, w[0].y0, w[0].x1, w[0].y1)], "color": "#8ecbff",
               "content": ""})
    d.add({"kind": "Text", "page": 3, "point": (500, 100), "color": "#ffd54f", "content": "sticky"})
    d.add({"kind": "Ink", "page": 3, "ink": [[(100, 700), (150, 710), (200, 700)]], "color": "#e04f4f"})
    d.add({"kind": "FreeText", "page": 3, "rect": (300, 40, 520, 80), "color": "#222222",
           "content": "box", "fontsize": 12})
    d.save()
    d.close()
    kinds = sorted(a.kind for a in PdfDoc(demo).all_annots())
    assert kinds == sorted(["Highlight", "Underline", "StrikeOut", "Text", "Ink", "FreeText"])


def test_find_text_handles_line_breaks(demo):
    d = PdfDoc(demo)
    page = next(i for i in range(d.page_count) if d.find_text(i, "Cramming feels productive"))
    rects, matched = d.find_text(page, "Cramming feels productive, but spacing the same amount of study")
    assert matched.startswith("Cramming")
    assert len(rects) >= 1
    assert d.find_text(page, "words that are not there at all") is None


def test_backup_made_once(demo):
    import os

    from margin import storage
    d = PdfDoc(demo)
    _hl(d, 3)
    d.save()
    _hl(d, 4)
    d.save()
    key = storage.path_key(demo)[:8]
    backups = [f for f in os.listdir(storage.BACKUP_DIR) if key in f]
    assert len(backups) == 1
    with pymupdf.open(os.path.join(storage.BACKUP_DIR, backups[0])) as orig:
        assert sum(1 for p in orig for _ in p.annots()) == 0   # the untouched original
