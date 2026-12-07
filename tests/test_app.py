"""End-to-end tests of the main window (runs offscreen)."""
import os
import time

import pymupdf
import pytest
from PyQt6.QtWidgets import QApplication

from margin import mainwindow as MW
from margin.pdfdoc import PdfDoc


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def pump(app, cond=None, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)
        if cond is not None and cond():
            return True
    return cond is None


def new_window():
    w = MW.MainWindow()
    w.resize(1200, 800)
    w.show()
    return w


def test_open_highlight_autosave_and_restore_session(app, demo):
    w = new_window()
    w.open_path(demo)
    assert w.loading_tabs()                       # opens in the background first
    assert pump(app, lambda: w.view() is not None)
    v = w.view()
    pump(app, timeout=0.3)
    v.goto_page(6)
    pump(app, timeout=0.3)
    v.sel = {"page": 6, "a": 3, "b": 9}
    v.markup_selection("Highlight", "#9ee09e")
    assert pump(app, lambda: not v.doc.dirty, timeout=5)   # autosaved
    w.close()
    with pymupdf.open(demo) as d:
        assert sum(1 for _ in d[6].annots()) == 1

    w2 = new_window()
    w2.restore_session()
    assert pump(app, lambda: w2.view() is not None)
    pump(app, timeout=0.5)
    assert w2.view().doc.path == os.path.abspath(demo)
    assert abs(w2.view().current_page() - 6) <= 1           # back at the same page
    w2.close()


def test_unsaved_changes_prompt_when_autosave_off(app, demo, monkeypatch):
    asked = []

    def fake_exec(box):
        asked.append(box.text())
        box._choice = next(b for b in box.buttons() if b.text() == "Save")
        return 0
    monkeypatch.setattr(MW.QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(MW.QMessageBox, "clickedButton", lambda box: box._choice)
    w = new_window()
    w.state["autosave"] = False
    try:
        w.open_path(demo)
        assert pump(app, lambda: w.view() is not None)
        v = w.view()
        v.sel = {"page": 3, "a": 0, "b": 4}
        v.markup_selection("Underline")
        pump(app, timeout=1.5)
        assert v.doc.dirty                         # not saved by itself
        w.close()
        assert asked                               # we were reminded
    finally:
        w.state["autosave"] = True
        w.state.save()
    assert any(a.kind == "Underline" for a in PdfDoc(demo).all_annots())


def test_closing_a_tab_while_it_loads(app, demo):
    w = new_window()
    w.open_path(demo)
    assert w.loading_tabs()
    w.close_tab(w.tabs.currentIndex())
    pump(app, timeout=0.5)
    assert w.tabs.count() == 0 and not w.views()
    w.close()
