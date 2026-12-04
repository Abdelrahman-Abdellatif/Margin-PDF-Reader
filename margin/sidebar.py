"""Left sidebar: table of contents, highlights & notes list, and a per-document notebook."""
import os

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QFont, QTextCursor
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                             QListWidget, QListWidgetItem, QPlainTextEdit, QPushButton,
                             QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import storage
from .contents import ContentsPanel
from .theme import HIGHLIGHT_COLORS, icon, swatch_icon

KIND_LABEL = {"Highlight": "Highlight", "Underline": "Underline", "StrikeOut": "Strike",
              "Squiggly": "Squiggly", "Text": "Note", "FreeText": "Text box", "Ink": "Drawing"}


class AnnCard(QFrame):
    def __init__(self, a, text, theme):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(10)
        bar = QFrame()
        bar.setFixedWidth(4)
        bar.setStyleSheet(f"background: {a.color}; border-radius: 2px;")
        lay.addWidget(bar)
        col = QVBoxLayout()
        col.setSpacing(3)
        head = QLabel(f"{KIND_LABEL.get(a.kind, a.kind)} · p. {a.page + 1}")
        head.setObjectName("muted")
        head.setStyleSheet("font-size: 8.5pt;")
        col.addWidget(head)
        if text:
            t = text if len(text) < 260 else text[:257] + "…"
            q = QLabel(t)
            q.setWordWrap(True)
            col.addWidget(q)
        if a.content and a.kind != "FreeText":
            c = a.content if len(a.content) < 260 else a.content[:257] + "…"
            n = QLabel("✎ " + c)
            n.setWordWrap(True)
            n.setStyleSheet(f"color: {theme['accent']};")
            col.addWidget(n)
        lay.addLayout(col, 1)


class Sidebar(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.view = None
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(240)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        seg = QHBoxLayout()
        seg.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for k, name in enumerate(("Contents", "Highlights", "Notes")):
            b = QPushButton(name)
            b.setObjectName("seg")
            b.setCheckable(True)
            self.group.addButton(b, k)
            seg.addWidget(b)
        lay.addLayout(seg)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.group.idClicked.connect(self.set_tab)

        # contents
        self.contents = ContentsPanel(main)
        self.stack.addWidget(self.contents)

        # highlights
        w = QWidget()
        box = QVBoxLayout(w)
        box.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.filter = QComboBox()
        self.filter.addItem("Everything", None)
        self.filter.addItem("Only with notes", "notes")
        for name, c in HIGHLIGHT_COLORS:
            self.filter.addItem(swatch_icon(c, 14), name, c)
        self.filter.currentIndexChanged.connect(self.refresh_annots)
        row.addWidget(self.filter, 1)
        self.export_btn = QToolButton()
        self.export_btn.setToolTip("Export highlights & notes to Markdown")
        self.export_btn.clicked.connect(self.export)
        row.addWidget(self.export_btn)
        box.addLayout(row)
        self.list = QListWidget()
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.itemClicked.connect(self._ann_clicked)
        box.addWidget(self.list, 1)
        self.ann_empty = QLabel("Nothing here yet.\n\nSelect some text and pick a color\n"
                                "— or press H for the highlighter.")
        self.ann_empty.setObjectName("muted")
        self.ann_empty.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        box.addWidget(self.ann_empty)
        self.stack.addWidget(w)

        # notes
        w = QWidget()
        box = QVBoxLayout(w)
        box.setContentsMargins(0, 0, 0, 0)
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText("Your notebook for this document.\n\nIdeas, summaries, questions…\n"
                                      "Everything is saved automatically.")
        f = QFont()
        f.setPointSizeF(11)
        self.notes.setFont(f)
        self.notes.textChanged.connect(lambda: self._notes_timer.start())
        box.addWidget(self.notes, 1)
        row = QHBoxLayout()
        self.ref_btn = QPushButton("Insert page ref")
        self.ref_btn.clicked.connect(self.insert_ref)
        row.addWidget(self.ref_btn)
        row.addStretch(1)
        self.notes_state = QLabel("")
        self.notes_state.setObjectName("muted")
        row.addWidget(self.notes_state)
        box.addLayout(row)
        self.stack.addWidget(w)

        self._notes_timer = QTimer(self, singleShot=True, interval=700, timeout=self.save_notes)
        self._ann_timer = QTimer(self, singleShot=True, interval=250, timeout=self.refresh_annots)
        self._loading = False
        self.apply_theme()

    def apply_theme(self):
        th = self.main.theme
        self.export_btn.setIcon(icon("export", th["text"], 18))

    def set_tab(self, k):
        self.group.button(k).setChecked(True)
        self.stack.setCurrentIndex(k)
        self.main.state["sidebar_tab"] = k
        if k == 1:
            self.refresh_annots()

    # ------------------------------------------------------------------ binding
    def set_view(self, view):
        if self.view is not None:
            self.save_notes()
            try:
                self.view.doc.annotsChanged.disconnect(self._on_annots)
            except TypeError:
                pass
        self.view = view
        self.contents.set_view(view)
        self._loading = True
        if view is None:
            self.notes.setPlainText("")
            self.notes.setEnabled(False)
            self.list.clear()
            self._loading = False
            return
        self.notes.setEnabled(True)
        self.notes.setPlainText(storage.load_notes(view.doc.path))
        self._loading = False
        self.notes_state.setText("")
        view.doc.annotsChanged.connect(self._on_annots)
        self.refresh_annots()

    # ------------------------------------------------------------------ annotations
    def _on_annots(self, _i):
        if self.stack.currentIndex() == 1:
            self._ann_timer.start()
        else:
            self._ann_dirty = True

    def collect(self):
        v = self.view
        res = []
        if v is None:
            return res
        for i in v.doc.annotated_pages_quick():
            for a in v.doc.annots(i):
                res.append((a, v.doc.ann_text(a)))
        return res

    def refresh_annots(self):
        self.list.clear()
        if self.view is None:
            self.ann_empty.show()
            return
        flt = self.filter.currentData()
        th = self.main.theme
        n = 0
        self.list.show()
        width = max(160, self.stack.width() - 14)
        for a, text in self.collect():
            if flt == "notes" and not (a.content and a.kind != "FreeText" or a.kind in ("FreeText", "Text")):
                continue
            if flt and flt != "notes" and a.color.lower() != flt.lower():
                continue
            if a.kind == "Ink" and flt:
                continue
            card = AnnCard(a, text, th)
            it = QListWidgetItem()
            it.setData(Qt.ItemDataRole.UserRole, (a.page, a.xref))
            card.setFixedWidth(width)
            it.setSizeHint(QSize(width, card.layout().totalHeightForWidth(width) + 4))
            self.list.addItem(it)
            self.list.setItemWidget(it, card)
            n += 1
        self.ann_empty.setVisible(n == 0)
        self.list.setVisible(n > 0)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.stack.currentIndex() == 1 and self.view is not None:
            self._ann_timer.start()

    def _ann_clicked(self, it):
        page, xref = it.data(Qt.ItemDataRole.UserRole)
        a = self.view.doc.find_ann(page, xref) if self.view else None
        if a:
            r = a.rect
            if a.quads:
                q = a.quads
                r = (min(x[0] for x in q), min(x[1] for x in q), max(x[2] for x in q), max(x[3] for x in q))
            self.view.goto_rect(page, r)

    def export(self):
        v = self.view
        if v is None:
            return
        items = self.collect()
        notes = self.notes.toPlainText().strip()
        lines = [f"# {v.doc.title}", ""]
        last = None
        for a, text in items:
            if a.page != last:
                lines += [f"## Page {a.page + 1}", ""]
                last = a.page
            if text:
                lines.append("> " + text.replace("\n", " "))
            if a.kind == "Text" and a.content:
                lines.append("📝 " + a.content)
            elif a.content and a.kind != "FreeText":
                lines.append("")
                lines.append(a.content)
            if a.kind == "Ink":
                lines.append("_(drawing)_")
            lines.append("")
        if notes:
            lines += ["---", "", "## My notes", "", notes, ""]
        default = os.path.splitext(v.doc.path)[0] + " - notes.md"
        path, _ = QFileDialog.getSaveFileName(self, "Export notes", default, "Markdown (*.md);;Text (*.txt)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            self.main.toast("Exported to " + os.path.basename(path))

    # ------------------------------------------------------------------ notebook
    def save_notes(self):
        if self._loading or self.view is None:
            return
        try:
            storage.save_notes(self.view.doc.path, self.notes.toPlainText())
            self.notes_state.setText("Saved ✓")
        except OSError as e:
            self.notes_state.setText("Couldn't save: " + str(e))

    def append_note(self, text):
        self.set_tab(2)
        cur = self.notes.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        existing = self.notes.toPlainText()
        if existing and not existing.endswith("\n\n"):
            cur.insertText("\n" if existing.endswith("\n") else "\n\n")
        cur.insertText(text)
        self.notes.setTextCursor(cur)
        self.notes.ensureCursorVisible()
        self.main.toast("Added to your notes")

    def insert_ref(self):
        if self.view is None:
            return
        self.notes.insertPlainText(f"[p. {self.view.current_page() + 1}] ")
        self.notes.setFocus()
