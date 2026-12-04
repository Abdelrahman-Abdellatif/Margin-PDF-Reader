"""Regenerate the README screenshots from the demo PDF:  python scripts/screenshots.py"""
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
tmp = tempfile.mkdtemp(prefix="margin-shots-")
os.environ["XDG_DATA_HOME"] = os.path.join(tmp, "data")
os.environ["XDG_RUNTIME_DIR"] = tmp
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

import demo_pdf  # noqa: E402

app = QApplication(sys.argv)
from margin.mainwindow import MainWindow  # noqa: E402

OUT = os.path.join(ROOT, "docs", "screenshots")
os.makedirs(OUT, exist_ok=True)
pdf = demo_pdf.build(os.path.join(tmp, "A Short Guide to Learning.pdf"))


def pump(n=25):
    for _ in range(n):
        app.processEvents()
        QTest.qWait(15)


def highlight(v, page, text, color, note=""):
    rects, _ = v.doc.find_text(page, text)
    v.doc.add({"kind": "Highlight", "page": page, "quads": rects, "color": color, "content": note})


w = MainWindow()
w.resize(1360, 860)
w.show()
w.open_path(pdf)
pump()
v = w.view()
highlight(v, 6, "The effort of retrieving the answer is what strengthens the memory", "#ffd54f",
          "This is why flashcards work.")
highlight(v, 6, "Keep cards small: one idea per card.", "#9ee09e")
highlight(v, 6, "Testing yourself is one of the most reliable ways to learn", "#8ecbff", "Do this every week")
rects, _ = v.doc.find_text(6, "The gaps you find show exactly what to study next.")
v.doc.add({"kind": "Underline", "page": 6, "quads": rects, "color": "#ff9ec4", "content": ""})
v.doc.add({"kind": "Text", "page": 6, "point": (530, 150), "color": "#ffb26b", "content": "Ask in class"})
w.sidebar.append_note("> The effort of retrieving the answer is what strengthens the memory.\n— p. 5\n\n"
                      "## My plan\n- 20 flashcards a day\n- self-test on Fridays\n")
w.sidebar.set_tab(0)
v.set_fit_width()
pump()
v.goto_point(6, 72, 100)
pump(40)
w.toast_lbl.hide()
w.grab().save(os.path.join(OUT, "reading.png"))

w.set_theme("night")
w.sidebar.set_tab(1)
pump(40)
w.grab().save(os.path.join(OUT, "night.png"))

w.set_theme("sepia")
w.sidebar.set_tab(2)
words = v.doc.words(7)
v.sel = {"page": 7, "a": 12, "b": 30}
v.pages[7].update()
v.goto_point(7, 72, 80)
pump(20)
v._show_popup(7, v.to_w(7, words[30].x1, words[30].y1))
pump(20)
w.toast_lbl.hide()
w.grab().save(os.path.join(OUT, "sepia-notes.png"))
for k in range(w.tabs.count()):
    w.views()[k].doc.dirty = False
w.close()
print("saved to", OUT)
