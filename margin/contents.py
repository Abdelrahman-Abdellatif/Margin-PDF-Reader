"""Contents panel: the book's structure (outline / printed contents / headings) with search,
a depth switch and 'you are here'."""
import bisect

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QLineEdit, QTreeWidget,
                             QTreeWidgetItem, QTreeWidgetItemIterator, QVBoxLayout, QWidget)

from . import outline

DEPTHS = [("Chapters", 1), ("Chapters + sections", 2), ("Everything", 9)]
SOURCE_TEXT = {"embedded": "From the PDF's bookmarks", "contents": "Built from the book's Contents page",
               "headings": "Built from headings in the text"}


class ContentsPanel(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.view = None
        self.all_entries = []     # everything for the current source
        self.entries = []         # what is shown (depth-limited)
        self.items = []
        self.keys = []
        self.current = None
        self.embedded = []
        self.detected = None      # (entries, source)
        self.detector = None
        self.src = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search sections…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        lay.addWidget(self.search)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.depth = QComboBox()
        for name, d in DEPTHS:
            self.depth.addItem(name, d)
        self.depth.setToolTip("How much detail to show")
        want = main.state["toc_depth"] or 2
        self.depth.setCurrentIndex(next((k for k, (_, d) in enumerate(DEPTHS) if d == want), 1))
        self.depth.currentIndexChanged.connect(self._depth_changed)
        row.addWidget(self.depth, 1)
        self.source = QComboBox()
        self.source.addItem("Bookmarks", "embedded")
        self.source.addItem("Detect", "detected")
        self.source.setToolTip("Use the PDF's own bookmarks, or detect the structure from the text")
        self.source.currentIndexChanged.connect(self._source_changed)
        row.addWidget(self.source)
        lay.addLayout(row)
        self.info = QLabel("")
        self.info.setObjectName("muted")
        self.info.setStyleSheet("font-size: 8.5pt;")
        self.info.setWordWrap(True)
        lay.addWidget(self.info)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.itemClicked.connect(self._clicked)
        self.tree.itemActivated.connect(self._clicked)
        lay.addWidget(self.tree, 1)
        self.empty = QLabel("")
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.empty, 1)
        self.empty.hide()

        self._det_timer = QTimer(self, singleShot=True, interval=0, timeout=self._detect_step)
        self._here_timer = QTimer(self, singleShot=True, interval=120, timeout=self.update_here)

    # ------------------------------------------------------------------ binding
    def set_view(self, view):
        if self.view is not None:
            try:
                self.view.verticalScrollBar().valueChanged.disconnect(self._on_scroll)
            except TypeError:
                pass
        self._det_timer.stop()
        self.detector = None
        self.view = view
        self.detected = None
        self.embedded = []
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        if view is None:
            self._set_entries([], "")
            self.source.hide()
            self.main.set_section("")
            return
        self.embedded = outline.embedded(view.doc.doc)
        self.source.blockSignals(True)
        self.source.setCurrentIndex(0)
        self.source.blockSignals(False)
        self.source.setVisible(bool(self.embedded))
        view.verticalScrollBar().valueChanged.connect(self._on_scroll)
        if self.embedded:
            self._set_entries(self.embedded, "embedded")
        else:
            self._use_detected()

    def _source_changed(self, _k):
        if self.view is None:
            return
        if self.source.currentData() == "embedded":
            self._det_timer.stop()
            self._set_entries(self.embedded, "embedded")
        else:
            self._use_detected()

    def _use_detected(self):
        v = self.view
        if self.detected is None:
            self.detected = outline.load_cached(v.doc.path, v.doc.page_count)
        if self.detected is not None:
            self._set_entries(*self.detected)
            return
        self.detector = outline.HeadingDetector(v.doc)
        self._set_entries([], "")
        self.info.setText("Reading the document to find its chapters…")
        self.info.show()
        self.empty.setText("Reading… 0%")
        self._det_timer.start()

    def _detect_step(self):
        d = self.detector
        if d is None or self.view is None or d.pd is not self.view.doc:
            return
        if not d.step():
            self.empty.setText(f"Reading… {round(d.progress * 100)}%")
            self._det_timer.start()
            return
        entries = d.build()
        self.detected = (entries, d.source)
        self.detector = None
        outline.save_cached(self.view.doc.path, self.view.doc.page_count, entries, d.source)
        if self.source.currentData() == "detected" or not self.embedded:
            self._set_entries(entries, d.source)

    # ------------------------------------------------------------------ tree
    def _set_entries(self, entries, src):
        self.all_entries = entries
        self.src = src
        self._rebuild()

    def _depth_changed(self, _k):
        self.main.state["toc_depth"] = self.depth.currentData()
        self._rebuild()

    def _rebuild(self):
        depth = self.depth.currentData()
        entries = [e for e in self.all_entries if e["level"] <= depth]
        self.tree.clear()
        self.entries = entries
        self.items = []
        self.current = None
        levels = {e["level"] for e in self.all_entries}
        self.depth.setVisible(len(levels) > 1)
        if self.all_entries:
            n = len(self.all_entries)
            hidden = n - len(entries)
            extra = f" · {hidden} more in “Everything”" if hidden and depth < 9 else ""
            self.info.setText(f"{SOURCE_TEXT.get(self.src, '')} · {n} entries{extra}")
            self.info.show()
        else:
            self.info.setVisible(bool(self.detector))
        stack = []
        bold = QFont()
        bold.setWeight(QFont.Weight.DemiBold)
        nested = any(e["level"] > 1 for e in entries)
        for k, e in enumerate(entries):
            while stack and stack[-1][0] >= e["level"]:
                stack.pop()
            parent = stack[-1][1] if stack else self.tree.invisibleRootItem()
            it = QTreeWidgetItem(parent, [e["title"]])
            it.setData(0, Qt.ItemDataRole.UserRole, k)
            it.setToolTip(0, f"{e['title']}\npage {e['page'] + 1}")
            if e["level"] == 1 and nested:
                it.setFont(0, bold)
            stack.append((e["level"], it))
            self.items.append(it)
        self.keys = [(e["page"], e["y"]) for e in entries]
        has = bool(entries)
        self.tree.setVisible(has)
        self.empty.setVisible(not has)
        if not has and not self.detector:
            self.empty.setText("No chapters or headings found in this document.\n"
                               "(It may be a scanned PDF without real text.)")
        if has:
            if len(entries) <= 40:
                self.tree.expandAll()
            elif self.tree.topLevelItemCount() <= 3:
                self.tree.expandToDepth(0)
        self.update_here()

    def _filter(self, text):
        q = text.strip().lower()
        it = QTreeWidgetItemIterator(self.tree)
        allitems = []
        while it.value():
            allitems.append(it.value())
            it += 1
        if not q:
            for x in allitems:
                x.setHidden(False)
            self.tree.collapseAll()
            if len(self.entries) <= 40:
                self.tree.expandAll()
            self.current = None
            self.update_here()
            return
        for x in allitems:
            x.setHidden(True)
        for x in allitems:
            if q in x.text(0).lower():
                x.setHidden(False)
                p = x.parent()
                while p:
                    p.setHidden(False)
                    p.setExpanded(True)
                    p = p.parent()

    def _clicked(self, it, _c=0):
        k = it.data(0, Qt.ItemDataRole.UserRole)
        if self.view is None or k is None:
            return
        e = self.entries[k]
        self.view.goto_point(e["page"], e.get("x", 0), e.get("y", 0))
        self._set_current(k, scroll=False)

    # ------------------------------------------------------------------ you are here
    def _on_scroll(self, _v):
        self._here_timer.start()

    def update_here(self):
        v = self.view
        if v is None or not self.keys:
            return
        page, y = v.reading_pos()
        k = bisect.bisect_right(self.keys, (page, y + 2)) - 1
        if k >= 0:
            self._set_current(k, scroll=not self.search.text())
        self.main.set_section(self.current_title() if k >= 0 else "")

    def _set_current(self, k, scroll=True):
        if k == self.current or k >= len(self.items):
            return
        self.current = k
        it = self.items[k]
        self.tree.blockSignals(True)
        self.tree.setCurrentItem(it)
        self.tree.blockSignals(False)
        if scroll and self.isVisible():
            self.tree.scrollToItem(it, QTreeWidget.ScrollHint.EnsureVisible)

    def current_title(self):
        """Breadcrumb like 'Chapter › Section' for the status bar."""
        if self.current is None or self.current >= len(self.items):
            return ""
        it = self.items[self.current]
        chain = [it.text(0)]
        p = it.parent()
        while p is not None:
            chain.insert(0, p.text(0))
            p = p.parent()
        if len(chain) > 2:
            chain = [chain[0], chain[-1]]
        return "  ›  ".join(chain)
