"""Main window: toolbar, tabs, search, status bar, focus mode, study timer."""
import os
import threading
import time

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QFileDialog, QFrame, QHBoxLayout,
                             QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
                             QProgressBar, QPushButton, QSpinBox, QSplitter, QStackedWidget, QTabWidget,
                             QToolButton, QVBoxLayout, QWidget)

from . import storage
from .pdfdoc import PdfDoc
from .sidebar import Sidebar
from .theme import HIGHLIGHT_COLORS, INK_COLORS, THEME_ORDER, THEMES, icon, qss, swatch_icon
from .viewer import DocumentView

TOOLS = [
    ("select", "Select & read", "V"),
    ("highlight", "Highlighter", "H"),
    ("underline", "Underline", "U"),
    ("strike", "Strike out", "S"),
    ("note", "Sticky note", "N"),
    ("text", "Text box", "T"),
    ("pen", "Pen", "P"),
    ("eraser", "Eraser", "E"),
]
FILTER = "Documents (*.pdf *.PDF *.epub *.xps *.oxps *.cbz *.fb2 *.mobi);;PDF files (*.pdf *.PDF);;All files (*)"
FOCUS_MIN, BREAK_MIN = 25, 5


_DISK = threading.Lock()  # pre-read one file at a time: parallel reads make a disk seek back and forth


class LoadingTab(QWidget):
    """Placeholder tab shown while a file is read from disk in the background.

    MuPDF's open() holds Python's global lock, so it can't run in a thread without freezing the
    window. Plain file reads do release it, and once the file is in the OS cache open() is instant.
    A cold 130 MB book took 25 s to open directly and 2 s this way."""

    def __init__(self, path, page=None):
        super().__init__()
        self.path, self.page = path, page
        self.size = max(1, os.path.getsize(path))
        self.read = 0
        self.done = self.cancelled = False
        self.error = None
        lay = QVBoxLayout(self)
        lay.addStretch(1)
        title = QLabel(f"Opening {os.path.basename(path)}…")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 13pt; font-weight: 600;")
        lay.addWidget(title)
        self.info = QLabel(f"Reading {max(1, round(self.size / 1048576))} MB from disk")
        self.info.setObjectName("muted")
        self.info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.info)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.bar.setMaximumWidth(320)
        self.bar.setFixedHeight(6)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.bar)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(2)
        threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self):
        try:
            with _DISK, open(self.path, "rb", buffering=0) as f:
                try:
                    os.posix_fadvise(f.fileno(), 0, 0, os.POSIX_FADV_SEQUENTIAL)
                except (AttributeError, OSError):
                    pass
                while not self.cancelled:
                    chunk = f.read(4 << 20)
                    if not chunk:
                        break
                    self.read += len(chunk)
        except OSError as e:
            self.error = e
        self.done = True

    def update_progress(self):
        self.bar.setValue(min(100, int(100 * self.read / self.size)))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.state = storage.State()
        self.theme = THEMES.get(self.state["theme"], THEMES["paper"])
        self.tool = "select"
        self.color = self.state["color"]
        self.ink_color = INK_COLORS[0]
        self.focus_mode = False
        self._save_error_shown = set()
        self.setWindowTitle("Margin")
        self.setAcceptDrops(True)
        self.resize(1280, 860)
        self._build()
        self.apply_theme()
        g = self.state["geometry"]
        if g:
            try:
                self.restoreGeometry(bytes.fromhex(g))
            except Exception:
                pass
        self.set_tool("select")
        self._update_doc_ui()

        self.session_start = time.time()
        self.studied = 0
        self.pomo = None  # {"phase": "focus"/"break", "end": t}
        self._tick = QTimer(self, interval=1000, timeout=self._on_tick)
        self._tick.start()
        self._save_timer = QTimer(self, singleShot=True, interval=1200, timeout=self.autosave)
        self._loading_timer = QTimer(self, interval=60, timeout=self._poll_loading)
        self._state_timer = QTimer(self, singleShot=True, interval=1500, timeout=self.save_state)

    # ================================================================== UI
    def _build(self):
        central = QWidget(objectName="central")
        self.setCentralWidget(central)
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # ---------------- toolbar
        self.toolbar = QWidget(objectName="toolbar")
        self.toolbar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        tb = QHBoxLayout(self.toolbar)
        tb.setContentsMargins(10, 6, 10, 6)
        tb.setSpacing(2)
        self.icons = {}  # button -> icon name, for re-theming

        def btn(name, tip, slot=None, checkable=False):
            b = QToolButton()
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setIconSize(QSize(20, 20))
            if slot:
                b.clicked.connect(slot)
            self.icons[b] = name
            return b

        tb.addWidget(btn("open", "Open…  (Ctrl+O)", self.open_dialog))
        self.sidebar_btn = btn("sidebar", "Sidebar  (Ctrl+B)", self.toggle_sidebar, True)
        tb.addWidget(self.sidebar_btn)
        tb.addSpacing(10)
        self.tool_group = QButtonGroup(self)
        self.tool_group.setExclusive(True)
        self.tool_btns = {}
        for key, tip, sc in TOOLS:
            b = btn(key, f"{tip}  ({sc})", None, True)
            b.clicked.connect(lambda _, k=key: self.set_tool(k))
            self.tool_group.addButton(b)
            self.tool_btns[key] = b
            tb.addWidget(b)
        tb.addSpacing(8)
        self.swatch_box = QHBoxLayout()
        self.swatch_box.setSpacing(0)
        tb.addLayout(self.swatch_box)
        tb.addSpacing(8)
        self.undo_btn = btn("undo", "Undo  (Ctrl+Z)", self.undo)
        self.redo_btn = btn("redo", "Redo  (Ctrl+Shift+Z)", self.redo)
        tb.addWidget(self.undo_btn)
        tb.addWidget(self.redo_btn)
        tb.addStretch(1)
        tb.addWidget(btn("search", "Find in document  (Ctrl+F)", self.show_search))
        tb.addSpacing(6)
        tb.addWidget(btn("zoom_out", "Zoom out  (Ctrl+-)", lambda: self._zoom(1 / 1.15)))
        self.zoom_lbl = QPushButton("100%")
        self.zoom_lbl.setObjectName("link")
        self.zoom_lbl.setToolTip("Zoom presets")
        self.zoom_lbl.setFixedWidth(62)
        self.zoom_lbl.clicked.connect(self._zoom_menu)
        tb.addWidget(self.zoom_lbl)
        tb.addWidget(btn("zoom_in", "Zoom in  (Ctrl++)", lambda: self._zoom(1.15)))
        self.fit_btn = btn("fit", "Fit width  (Ctrl+0)", self._fit, True)
        tb.addWidget(self.fit_btn)
        tb.addSpacing(10)
        self.page_spin = QSpinBox()
        self.page_spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.page_spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.page_spin.setFixedWidth(58)
        self.page_spin.setKeyboardTracking(False)
        self.page_spin.setToolTip("Go to page  (Ctrl+G)")
        self.page_spin.valueChanged.connect(self._goto_spin)
        tb.addWidget(self.page_spin)
        self.page_total = QLabel(" / 0")
        self.page_total.setObjectName("muted")
        tb.addWidget(self.page_total)
        tb.addSpacing(10)
        self.theme_btn = btn("theme", "Reading theme  (D)", self._theme_menu)
        tb.addWidget(self.theme_btn)
        tb.addWidget(btn("focus", "Focus mode  (F11)", self.toggle_focus))
        self.settings_btn = btn("settings", "Settings", self._settings_menu)
        tb.addWidget(self.settings_btn)
        v.addWidget(self.toolbar)

        # ---------------- search bar
        self.searchbar = QFrame(objectName="searchbar")
        sb = QHBoxLayout(self.searchbar)
        sb.setContentsMargins(12, 6, 12, 6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Find in document…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMaximumWidth(380)
        self.search_edit.textChanged.connect(lambda _: self._search_timer.start())
        self.search_edit.returnPressed.connect(lambda: self.search_step(1))
        sb.addWidget(self.search_edit)
        self.s_prev = btn("up", "Previous  (Shift+Enter)", lambda: self.search_step(-1))
        self.s_next = btn("down", "Next  (Enter)", lambda: self.search_step(1))
        sb.addWidget(self.s_prev)
        sb.addWidget(self.s_next)
        self.search_info = QLabel("")
        self.search_info.setObjectName("muted")
        sb.addWidget(self.search_info)
        sb.addStretch(1)
        sb.addWidget(btn("close", "Close  (Esc)", self.hide_search))
        self.searchbar.hide()
        v.addWidget(self.searchbar)
        QShortcut(QKeySequence("Shift+Return"), self.search_edit, activated=lambda: self.search_step(-1))
        QShortcut(QKeySequence("Escape"), self.search_edit, activated=self.hide_search)
        self._search_timer = QTimer(self, singleShot=True, interval=280, timeout=self.start_search)
        self._search_job = None
        self._search_chunk = QTimer(self, singleShot=True, interval=0, timeout=self._search_more)

        # ---------------- body
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        self.sidebar = Sidebar(self)
        self.splitter.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        self.welcome = QWidget(objectName="welcome")
        self.stack.addWidget(self.welcome)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.stack.addWidget(self.tabs)
        self.splitter.addWidget(self.stack)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([340, 940])
        v.addWidget(self.splitter, 1)
        self.sidebar.setVisible(self.state["sidebar"])
        self.sidebar_btn.setChecked(self.state["sidebar"])
        self.sidebar.set_tab(self.state["sidebar_tab"] or 0)

        # ---------------- status bar
        st = self.statusBar()
        st.setSizeGripEnabled(False)
        self.save_lbl = QLabel("")
        st.addWidget(self.save_lbl)
        self.section_lbl = QLabel("")
        self.section_lbl.setMaximumWidth(520)
        st.addWidget(self.section_lbl, 1)
        self.study_lbl = QLabel("")
        self.study_lbl.setToolTip("Time spent reading in this session")
        st.addPermanentWidget(self.study_lbl)
        self.pomo_btn = QToolButton()
        self.pomo_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.pomo_btn.setText(f"Focus {FOCUS_MIN}:00")
        self.pomo_btn.setToolTip("Pomodoro: 25 min focus, 5 min break. Click to start / stop.")
        self.pomo_btn.clicked.connect(self.toggle_pomodoro)
        self.icons[self.pomo_btn] = "timer"
        st.addPermanentWidget(self.pomo_btn)

        # ---------------- toast
        self.toast_lbl = QLabel(self, objectName="toast")
        self.toast_lbl.hide()
        self._toast_timer = QTimer(self, singleShot=True, timeout=self.toast_lbl.hide)

        # ---------------- shortcuts
        def sc(keys, fn):
            if isinstance(keys, str):
                keys = [keys]
            for k in keys:
                QShortcut(QKeySequence(k), self, activated=fn)

        sc("Ctrl+O", self.open_dialog)
        sc("Ctrl+W", lambda: self.close_tab(self.tabs.currentIndex()))
        sc("Ctrl+S", self.save_current)
        sc("Ctrl+Shift+S", self.save_as)
        sc("Ctrl+Z", self.undo)
        sc(["Ctrl+Shift+Z", "Ctrl+Y"], self.redo)
        sc("Ctrl+F", self.show_search)
        sc("F3", lambda: self.search_step(1))
        sc("Shift+F3", lambda: self.search_step(-1))
        sc("Ctrl+B", self.toggle_sidebar)
        sc(["Ctrl++", "Ctrl+="], lambda: self._zoom(1.15))
        sc("Ctrl+-", lambda: self._zoom(1 / 1.15))
        sc("Ctrl+0", self._fit)
        sc("Ctrl+1", lambda: self._set_zoom(1.0))
        sc("Ctrl+G", self._focus_page)
        sc("F11", self.toggle_focus)
        sc("D", self.cycle_theme)
        sc("Ctrl+Tab", lambda: self._cycle_tab(1))
        sc("Ctrl+Shift+Tab", lambda: self._cycle_tab(-1))
        for key, _tip, k in TOOLS:
            sc(k, lambda key=key: self.set_tool(key))
        for n in range(1, 7):
            sc(f"Alt+{n}", lambda n=n: self.pick_color(n - 1))

    def _build_welcome(self):
        th = self.theme
        old = self.welcome.layout()
        if old is not None:
            QWidget().setLayout(old)  # detach old layout & children
        outer = QVBoxLayout(self.welcome)
        outer.addStretch(1)
        col = QWidget()
        col.setMaximumWidth(520)
        cl = QVBoxLayout(col)
        cl.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(icon("book", th["accent"], 56).pixmap(56, 56))
        cl.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
        t = QLabel("Margin", objectName="title")
        cl.addWidget(t, 0, Qt.AlignmentFlag.AlignHCenter)
        s = QLabel("A calm place to read, highlight and think.", objectName="muted")
        cl.addWidget(s, 0, Qt.AlignmentFlag.AlignHCenter)
        cl.addSpacing(14)
        ob = QPushButton("  Open a document", objectName="primary")
        ob.setIcon(icon("open", th["accent_text"], 18))
        ob.setMinimumHeight(40)
        ob.clicked.connect(self.open_dialog)
        cl.addWidget(ob)
        hint = QLabel("…or drop a PDF anywhere in this window", objectName="muted")
        cl.addWidget(hint, 0, Qt.AlignmentFlag.AlignHCenter)
        recent = self.state.recent()[:7]
        if recent:
            cl.addSpacing(16)
            cl.addWidget(QLabel("RECENT", objectName="h2"))
            for p in recent:
                b = QPushButton(objectName="link")
                info = self.state.file_info(p)
                pg = f"  ·  p. {info.get('page', 0) + 1}" if info.get("page") else ""
                b.setText(f"{os.path.basename(p)}{pg}")
                b.setToolTip(p)
                b.setIcon(icon("note", th["sub"], 16))
                b.clicked.connect(lambda _, p=p: self.open_path(p))
                cl.addWidget(b)
        cl.addSpacing(20)
        tips = QLabel("V select · H highlight · N note · T text · P pen · E eraser\n"
                      "D theme · F11 focus mode · Ctrl+F find · Ctrl+B sidebar", objectName="muted")
        tips.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tips.setStyleSheet("font-size: 9pt;")
        cl.addWidget(tips)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(col)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(2)

    def _build_swatches(self):
        while self.swatch_box.count():
            w = self.swatch_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        ink = self.tool in ("pen", "text")
        cols = INK_COLORS if ink else [c for _, c in HIGHLIGHT_COLORS]
        cur = self.ink_color if ink else self.color
        names = ["Red", "Blue", "Green", "Black"] if ink else [n for n, _ in HIGHLIGHT_COLORS]
        for k, c in enumerate(cols):
            b = QToolButton(objectName="swatch")
            b.setIconSize(QSize(22, 22))
            b.setIcon(swatch_icon(c, 22, ring=self.theme["text"] if c == cur else None))
            b.setToolTip(f"{names[k]}  (Alt+{k + 1})")
            b.clicked.connect(lambda _, k=k: self.pick_color(k))
            self.swatch_box.addWidget(b)

    def pick_color(self, k):
        ink = self.tool in ("pen", "text")
        cols = INK_COLORS if ink else [c for _, c in HIGHLIGHT_COLORS]
        if k >= len(cols):
            return
        if ink:
            self.ink_color = cols[k]
        else:
            self.color = cols[k]
            self.state["color"] = self.color
            if self.tool in ("select", "eraser"):
                self.set_tool("highlight")
                return
        for v in self.views():
            v.color, v.ink_color = self.color, self.ink_color
        self._build_swatches()

    # ================================================================== theme
    def apply_theme(self):
        th = self.theme
        QApplication.instance().setStyleSheet(qss(th))
        for b, name in self.icons.items():
            b.setIcon(icon(name, th["text"], 20))
        self.setWindowIcon(icon("book", th["accent"], 64))
        for v in self.views():
            v.set_theme(th)
        self.sidebar.apply_theme()
        self.sidebar.refresh_annots() if self.sidebar.stack.currentIndex() == 1 else None
        self._build_welcome()
        self._build_swatches()

    def set_theme(self, key):
        self.theme = THEMES[key]
        self.state["theme"] = key
        self.apply_theme()

    def cycle_theme(self):
        k = THEME_ORDER[(THEME_ORDER.index(self.state["theme"]) + 1) % len(THEME_ORDER)] \
            if self.state["theme"] in THEME_ORDER else "paper"
        self.set_theme(k)
        self.toast(f"{THEMES[k]['name']} theme")

    def _theme_menu(self):
        m = QMenu(self)
        g = QActionGroup(m)
        for k in THEME_ORDER:
            a = QAction(THEMES[k]["name"], m, checkable=True)
            a.setChecked(self.state["theme"] == k)
            a.triggered.connect(lambda _, k=k: self.set_theme(k))
            g.addAction(a)
            m.addAction(a)
        m.exec(self.theme_btn.mapToGlobal(self.theme_btn.rect().bottomLeft()))

    # ================================================================== docs & tabs
    def views(self):
        """Open documents (tabs that are still loading are left out)."""
        return [w for w in (self.tabs.widget(i) for i in range(self.tabs.count())) if isinstance(w, DocumentView)]

    def loading_tabs(self):
        return [w for w in (self.tabs.widget(i) for i in range(self.tabs.count())) if isinstance(w, LoadingTab)]

    def view(self):
        w = self.tabs.currentWidget() if self.tabs.count() else None
        return w if isinstance(w, DocumentView) else None

    def open_dialog(self):
        start = os.path.dirname(self.state.recent()[0]) if self.state.recent() else os.path.expanduser("~")
        paths, _ = QFileDialog.getOpenFileNames(self, "Open document", start, FILTER)
        for p in paths:
            self.open_path(p)

    def open_path(self, path, page=None):
        """Open a document in a new tab (or switch to it). `page` is 1-based."""
        path = os.path.abspath(path)
        for v in self.views():
            if v.doc.path == path:
                self.tabs.setCurrentWidget(v)
                if page:
                    QTimer.singleShot(40, lambda v=v: v.goto_page(page - 1))
                return v
        for lt in self.loading_tabs():
            if lt.path == path:
                self.tabs.setCurrentWidget(lt)
                lt.page = page or lt.page
                return None
        if not os.path.exists(path):
            self.toast("File not found")
            return None
        if self.confirm_unsaved(self.views(), opening=True) is False:
            return None
        lt = LoadingTab(path, page)
        k = self.tabs.addTab(lt, "Opening… " + os.path.basename(path))
        self.tabs.setTabToolTip(k, path)
        self.tabs.setCurrentIndex(k)
        self.stack.setCurrentIndex(1)
        self._loading_timer.start()
        return None

    def _poll_loading(self):
        busy = False
        for lt in self.loading_tabs():
            lt.update_progress()
            if not lt.done:
                busy = True
                continue
            idx = self.tabs.indexOf(lt)
            current = self.tabs.currentIndex() == idx
            self.tabs.removeTab(idx)
            lt.deleteLater()
            if lt.error is not None:
                self.toast(f"Couldn't read {os.path.basename(lt.path)}: {lt.error}", 5000)
                self._after_tab_removed()
                continue
            self._open_now(lt.path, lt.page, at=idx, make_current=current)
        if not busy:
            self._loading_timer.stop()

    def _open_now(self, path, page=None, at=None, make_current=True):
        doc, pw = None, None
        while doc is None:
            try:
                doc = PdfDoc(path, pw)
            except PermissionError:
                pw, ok = QInputDialog.getText(self, "Password", f"{os.path.basename(path)} is protected.\nPassword:",
                                              QLineEdit.EchoMode.Password)
                if not ok:
                    self._after_tab_removed()
                    return None
            except Exception as e:
                QMessageBox.warning(self, "Can't open", f"Couldn't open {os.path.basename(path)}:\n{e}")
                self._after_tab_removed()
                return None
        v = DocumentView(doc, self.theme)
        v.color, v.ink_color = self.color, self.ink_color
        v.set_tool(self.tool if doc.is_pdf else "select")
        v.pageChanged.connect(self._page_changed)
        v.zoomChanged.connect(self._zoom_changed)
        v.sendToNotes.connect(self.sidebar.append_note)
        v.toolRequest.connect(self.set_tool)
        doc.dirtyChanged.connect(lambda d, v=v: self._dirty_changed(v, d))
        doc.historyChanged.connect(self._update_history)
        if at is None:
            k = self.tabs.addTab(v, os.path.basename(path))
        else:
            k = self.tabs.insertTab(at, v, os.path.basename(path))
        self.tabs.setTabToolTip(k, path)
        if make_current:
            self.tabs.setCurrentIndex(k)
        self.stack.setCurrentIndex(1)
        self.state.add_recent(path)
        info = dict(self.state.file_info(path))
        if page:
            info.update(page=page - 1, offset=0)
        v.restored = False
        QTimer.singleShot(30, lambda: self._restore(v, info))
        if make_current:
            self.setWindowTitle(f"{doc.title} — Margin")
        self.save_state()
        return v

    def _restore(self, v, info):
        if not v.isVisible() or v.viewport().width() < 50:
            v.pending_restore = info  # hidden tab: position it when it is first shown
            return
        v.pending_restore = None
        z = info.get("zoom")
        if z and not info.get("fit", True):
            v.set_zoom(z)
        else:
            v.set_fit_width()
        page = info.get("page", 0)
        if page:
            v.goto_page(page)
            v.verticalScrollBar().setValue(v.verticalScrollBar().value() + int(info.get("offset", 0)))
        v.restored = True
        v.setFocus()
        self._update_doc_ui()

    def close_tab(self, k):
        if k < 0 or k >= self.tabs.count():
            return
        v = self.tabs.widget(k)
        if isinstance(v, LoadingTab):
            v.cancelled = True
            self.tabs.removeTab(k)
            v.deleteLater()
            self._after_tab_removed()
            return
        self._remember(v)
        if self.confirm_unsaved([v]) is False:
            return
        if v is self.sidebar.view:
            self.sidebar.save_notes()
        self.tabs.removeTab(k)
        v.doc.close()
        v.deleteLater()
        self._after_tab_removed()

    def _after_tab_removed(self):
        if not self.tabs.count():
            self.stack.setCurrentIndex(0)
            self._build_welcome()
            self.setWindowTitle("Margin")
        self.save_state()

    def _cycle_tab(self, d):
        n = self.tabs.count()
        if n:
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + d) % n)

    def _tab_changed(self, _k):
        v = self.view()
        if v is not None and getattr(v, "pending_restore", None):
            QTimer.singleShot(30, lambda v=v: self._restore(v, v.pending_restore) if v.pending_restore else None)
        self.sidebar.set_view(v)
        if v:
            self.setWindowTitle(f"{v.doc.title} — Margin")
            v.set_tool(self.tool if v.doc.is_pdf else "select")
            v.color, v.ink_color = self.color, self.ink_color
            if self.searchbar.isVisible() and self.search_edit.text():
                self.start_search()
        self._update_doc_ui()

    def _update_doc_ui(self):
        v = self.view()
        has = v is not None
        pdf = has and v.doc.is_pdf
        for key, b in self.tool_btns.items():
            b.setEnabled(pdf or key == "select")
        self.page_spin.setEnabled(has)
        self.page_spin.setVisible(has)
        self.page_total.setVisible(has)
        self.zoom_lbl.setEnabled(has)
        self.sidebar.setVisible(has and self.state["sidebar"] and not self.focus_mode)
        if has:
            self.page_spin.blockSignals(True)
            self.page_spin.setRange(1, v.doc.page_count)
            self.page_spin.setValue(v.current_page() + 1)
            self.page_spin.blockSignals(False)
            self.page_total.setText(f" / {v.doc.page_count}")
            self._zoom_changed(v.zoom)
            self._dirty_changed(v, v.doc.dirty)
        else:
            self.page_total.setText(" / 0")
            self.save_lbl.setText("")
        self._update_history()

    def _update_history(self):
        v = self.view()
        self.undo_btn.setEnabled(bool(v and v.doc.undo_stack))
        self.redo_btn.setEnabled(bool(v and v.doc.redo_stack))

    def set_section(self, title):
        t = title if len(title) < 90 else title[:87] + "…"
        self.section_lbl.setText(t)
        self.section_lbl.setToolTip(title)

    def _page_changed(self, i):
        v = self.sender()
        if v is self.view():
            self.page_spin.blockSignals(True)
            self.page_spin.setValue(i + 1)
            self.page_spin.blockSignals(False)
        self._state_timer.start()

    def _goto_spin(self, n):
        v = self.view()
        if v:
            v.goto_page(n - 1)
            v.setFocus()

    def _focus_page(self):
        self.page_spin.setFocus()
        self.page_spin.selectAll()

    # ================================================================== tools
    def set_tool(self, key):
        v = self.view()
        if v and not v.doc.is_pdf:
            key = "select"
        self.tool = key
        self.tool_btns[key].setChecked(True)
        for x in self.views():
            x.set_tool(key if x.doc.is_pdf else "select")
        self._build_swatches()

    # ================================================================== zoom
    def _zoom(self, f):
        v = self.view()
        if v:
            v.zoom_step(f)

    def _set_zoom(self, z):
        v = self.view()
        if v:
            v.set_zoom(z)

    def _fit(self):
        v = self.view()
        if v:
            v.set_fit_width()

    def _zoom_changed(self, z):
        v = self.view()
        if v is None:
            return
        self.zoom_lbl.setText(f"{round(v.zoom * 100)}%")
        self.fit_btn.setChecked(v.fit_width)
        self._state_timer.start()

    def _zoom_menu(self):
        m = QMenu(self)
        m.addAction("Fit width", self._fit)
        m.addSeparator()
        for z in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0):
            m.addAction(f"{int(z * 100)}%", lambda z=z: self._set_zoom(z))
        m.exec(self.zoom_lbl.mapToGlobal(self.zoom_lbl.rect().bottomLeft()))

    # ================================================================== history & save
    def undo(self):
        v = self.view()
        if v:
            p = v.doc.undo()
            self._show_page_if_hidden(v, p)

    def redo(self):
        v = self.view()
        if v:
            p = v.doc.redo()
            self._show_page_if_hidden(v, p)

    def _show_page_if_hidden(self, v, p):
        if p is None:
            return
        a, b = v.visible_range()
        if not (a <= p <= b):
            v.goto_page(p)

    def _dirty_changed(self, v, dirty):
        k = self.tabs.indexOf(v)
        if k >= 0:
            name = os.path.basename(v.doc.path)
            self.tabs.setTabText(k, ("• " if dirty else "") + name)
        if v is self.view():
            if not v.doc.is_pdf:
                self.save_lbl.setText("Read-only format (annotations need a PDF)")
            elif not dirty:
                self.save_lbl.setText("All changes saved ✓")
            else:
                self.save_lbl.setText("Saving…" if self.state["autosave"] else "Unsaved changes — Ctrl+S to save")
        if dirty and self.state["autosave"]:
            self._save_timer.start()

    def autosave(self):
        for v in self.views():
            if v.doc.dirty:
                try:
                    v.doc.save()
                    self._save_error_shown.discard(v.doc.path)
                except Exception as e:
                    if v is self.view():
                        self.save_lbl.setText("Not saved — file is read-only? Use Ctrl+Shift+S")
                    if v.doc.path not in self._save_error_shown:
                        self._save_error_shown.add(v.doc.path)
                        self.toast(f"Couldn't save: {e}. Use Save As (Ctrl+Shift+S).", 6000)

    def save_current(self):
        v = self.view()
        if not v:
            return
        try:
            v.doc.save()
            self.toast("Saved")
        except Exception as e:
            self.toast(f"Couldn't save: {e}", 5000)
            self.save_as()

    def save_as(self):
        v = self.view()
        if not v or not v.doc.is_pdf:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save a copy with annotations", v.doc.path, "PDF (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            old = v.doc.path
            notes = storage.load_notes(old)
            v.doc.save(path)
            if notes and not storage.load_notes(path):
                storage.save_notes(path, notes)
            k = self.tabs.indexOf(v)
            self.tabs.setTabText(k, os.path.basename(path))
            self.tabs.setTabToolTip(k, path)
            self.state.add_recent(path)
            self.sidebar.set_view(v)
            self.toast("Saved as " + os.path.basename(path))
        except Exception as e:
            QMessageBox.warning(self, "Save failed", str(e))

    # ================================================================== search
    def show_search(self):
        self.searchbar.show()
        v = self.view()
        if v and v.sel:
            t = " ".join(v.sel_text().split())
            if t and len(t) < 80:
                self.search_edit.setText(t)
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def hide_search(self):
        self.searchbar.hide()
        self._search_job = None
        for v in self.views():
            v.set_search({}, None)
        self.search_info.setText("")
        v = self.view()
        if v:
            v.setFocus()

    def start_search(self):
        v = self.view()
        q = self.search_edit.text().strip()
        for x in self.views():
            x.set_search({}, None)
        if not v or len(q) < 2 or not self.searchbar.isVisible():
            self._search_job = None
            self.search_info.setText("")
            return
        self._search_job = {"view": v, "q": q, "next": 0, "hits": {}, "order": [], "cur": None,
                            "start": v.current_page()}
        self.search_info.setText("Searching…")
        self._search_more()

    def _search_more(self):
        j = self._search_job
        if not j or j["view"] is not self.view():
            return
        v, n = j["view"], j["view"].doc.page_count
        t0 = time.time()
        while j["next"] < n and time.time() - t0 < 0.03:
            i = j["next"]
            r = v.doc.search(i, j["q"])
            if r:
                j["hits"][i] = r
                j["order"].extend((i, k) for k in range(len(r)))
                if j["cur"] is None and i >= j["start"]:
                    j["cur"] = len(j["order"]) - len(r)
                    self._show_hit()
            j["next"] += 1
        total = len(j["order"])
        if j["next"] < n:
            self.search_info.setText(f"{total} found… ({round(100 * j['next'] / n)}%)")
            self._search_chunk.start()
        else:
            if j["cur"] is None and total:
                j["cur"] = 0
                self._show_hit()
            self.search_info.setText(self._hit_text() if total else "No results")
        v.set_search(j["hits"], j["order"][j["cur"]] if j["cur"] is not None else None)

    def _hit_text(self):
        j = self._search_job
        return f"{j['cur'] + 1} of {len(j['order'])}" if j and j["cur"] is not None else ""

    def _show_hit(self):
        j = self._search_job
        i, k = j["order"][j["cur"]]
        v = j["view"]
        v.set_search(j["hits"], (i, k))
        v.goto_rect(i, j["hits"][i][k], flash=False)
        if j["next"] >= v.doc.page_count:
            self.search_info.setText(self._hit_text())

    def search_step(self, d):
        if not self.searchbar.isVisible():
            self.show_search()
            return
        j = self._search_job
        if not j or j["view"] is not self.view():
            self.start_search()
            return
        if not j["order"]:
            return
        j["cur"] = ((j["cur"] or 0) + d) % len(j["order"]) if j["cur"] is not None else 0
        self._show_hit()

    # ================================================================== chrome
    def toggle_sidebar(self):
        vis = not self.state["sidebar"]
        self.sidebar.setVisible(vis and self.view() is not None)
        self.sidebar_btn.setChecked(vis)
        self.state["sidebar"] = vis

    def toggle_focus(self):
        self.focus_mode = not self.focus_mode
        f = self.focus_mode
        self.toolbar.setVisible(not f)
        self.statusBar().setVisible(not f)
        self.tabs.tabBar().setVisible(not f)
        self.sidebar.setVisible(not f and self.state["sidebar"])
        if f:
            self.searchbar.hide()
            self._was_max = self.isMaximized()
            self.showFullScreen()
            self.toast("Focus mode — F11 or Esc to leave")
        else:
            self.showMaximized() if getattr(self, "_was_max", False) else self.showNormal()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape and self.focus_mode:
            self.toggle_focus()
            return
        super().keyPressEvent(e)

    def toast(self, text, ms=2000):
        self.toast_lbl.setText(text)
        self.toast_lbl.adjustSize()
        self.toast_lbl.move((self.width() - self.toast_lbl.width()) // 2,
                            self.height() - self.toast_lbl.height() - 48)
        self.toast_lbl.show()
        self.toast_lbl.raise_()
        self._toast_timer.start(ms)

    # ================================================================== study timer
    def _on_tick(self):
        if self.tabs.count() and self.isActiveWindow():
            self.studied += 1
        m, s = divmod(self.studied, 60)
        h, m = divmod(m, 60)
        self.study_lbl.setText(f"Studied {h}:{m:02d}" if h else f"Studied {m} min")
        if self.pomo:
            left = int(self.pomo["end"] - time.time())
            if left <= 0:
                if self.pomo["phase"] == "focus":
                    self.pomo = {"phase": "break", "end": time.time() + BREAK_MIN * 60}
                    self.toast(f"Nice work! Take a {BREAK_MIN}-minute break ☕", 8000)
                else:
                    self.pomo = None
                    self.pomo_btn.setText(f"Focus {FOCUS_MIN}:00")
                    self.toast("Break's over — ready for another round?", 8000)
                    QApplication.alert(self)
                    return
                QApplication.alert(self)
                left = int(self.pomo["end"] - time.time())
            m, s = divmod(max(0, left), 60)
            label = "Focus" if self.pomo["phase"] == "focus" else "Break"
            self.pomo_btn.setText(f"{label} {m}:{s:02d}")

    def toggle_pomodoro(self):
        if self.pomo:
            self.pomo = None
            self.pomo_btn.setText(f"Focus {FOCUS_MIN}:00")
            self.toast("Timer stopped")
        else:
            self.pomo = {"phase": "focus", "end": time.time() + FOCUS_MIN * 60}
            self.toast(f"{FOCUS_MIN} minutes of focus. You've got this.")
            self._on_tick()

    # ================================================================== commands (IPC / MCP)
    def handle_command(self, c):
        """Requests from another Margin process or the MCP server. Returns a JSON-able dict."""
        op = c.get("cmd")
        if op == "open":
            for p in c.get("paths") or []:
                self.open_path(p, page=c.get("page"))
            if self.isMinimized():
                self.showNormal()
            self.raise_()
            self.activateWindow()
            return {"ok": True}
        if op == "status":
            cur = self.view()
            return {"ok": True, "current": cur.doc.path if cur else None,
                    "open": [{"path": v.doc.path, "page": v.current_page() + 1, "pages": v.doc.page_count,
                              "unsaved": v.doc.dirty} for v in self.views()]}
        path = os.path.abspath(c.get("path") or "")
        v = next((x for x in self.views() if x.doc.path == path), None)
        if op == "add_annotation":
            if v is None or not v.doc.is_pdf:
                return {"ok": True, "handled": False}
            spec = c["spec"]
            xref = v.doc.add(spec)
            if c.get("show", True):
                self.tabs.setCurrentWidget(v)
                a = v.doc.find_ann(spec["page"], xref)
                if a:
                    r = a.rect if not a.quads else (min(q[0] for q in a.quads), min(q[1] for q in a.quads),
                                                    max(q[2] for q in a.quads), max(q[3] for q in a.quads))
                    v.goto_rect(spec["page"], r)
            return {"ok": True, "handled": True, "xref": xref, "autosave": bool(self.state["autosave"])}
        if op == "append_notes":
            if v is not None and self.sidebar.view is v:
                self.sidebar.append_note(c.get("text", ""))
                return {"ok": True, "handled": True}
            return {"ok": True, "handled": False}
        if op == "goto":
            if v is None:
                self.open_path(path, page=int(c.get("page", 1)))
                return {"ok": True}
            if v is not None:
                self.tabs.setCurrentWidget(v)
                QTimer.singleShot(40, lambda: v.goto_page(int(c.get("page", 1)) - 1))
            return {"ok": True}
        return {"ok": False, "error": f"unknown command {op!r}"}

    # ================================================================== saving prompts & settings
    def _save_views(self, views):
        """Save each document; returns the ones that failed."""
        failed = []
        for v in views:
            try:
                v.doc.save()
            except Exception as ex:
                failed.append((v, ex))
        return failed

    def confirm_unsaved(self, views, opening=False):
        """Make sure changes are saved before closing (or opening another file).

        Returns False to cancel, True to go on, "discard" when the user chose not to save."""
        dirty = [v for v in views if v.doc.dirty and v.doc.is_pdf]
        if not dirty:
            return True
        if self.state["autosave"]:
            failed = self._save_views(dirty)
            if not failed:
                return True
            dirty = [v for v, _ in failed]
        names = "\n".join("•  " + os.path.basename(v.doc.path) for v in dirty)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Save your changes?")
        box.setText("You have highlights or notes that aren't saved yet:")
        box.setInformativeText(names)
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        other = box.addButton("Not now" if opening else "Don't save", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            failed = self._save_views(dirty)
            if failed:
                v, ex = failed[0]
                QMessageBox.warning(self, "Couldn't save",
                                    f"{os.path.basename(v.doc.path)}: {ex}\n\nTry File → Save As (Ctrl+Shift+S).")
                return False
            return True
        if clicked is other:
            return "discard"
        return False

    def _settings_menu(self):
        m = QMenu(self)
        a = QAction("Reopen my last files at the same page on startup", m, checkable=True)
        a.setChecked(bool(self.state["restore_session"]))
        a.toggled.connect(lambda on: self._set_pref("restore_session", on))
        m.addAction(a)
        a = QAction("Save changes automatically", m, checkable=True)
        a.setChecked(bool(self.state["autosave"]))
        a.toggled.connect(lambda on: self._set_pref("autosave", on))
        m.addAction(a)
        m.addSeparator()
        m.addAction("About Margin", self._about)
        m.exec(self.settings_btn.mapToGlobal(self.settings_btn.rect().bottomLeft()))

    def _set_pref(self, key, on):
        self.state[key] = on
        self.state.save()
        if key == "autosave":
            self.toast("Autosave on — changes are saved as you go" if on else
                       "Autosave off — press Ctrl+S to save; Margin will remind you before closing", 4000)
            if on:
                self.autosave()
            v = self.view()
            if v:
                self._dirty_changed(v, v.doc.dirty)

    def _about(self):
        from . import __version__
        QMessageBox.about(self, "About Margin",
                          f"<h3>Margin {__version__}</h3><p>A calm PDF reader for studying.</p>"
                          "<p>Highlights and notes are stored inside your PDFs.</p>"
                          "<p><a href='https://github.com/Abdelrahman-Abdellatif/Margin-PDF-Reader'>"
                          "github.com/Abdelrahman-Abdellatif/Margin-PDF-Reader</a></p>")

    def restore_session(self):
        """Reopen the files that were open last time (each at its last page)."""
        if not self.state["restore_session"]:
            return
        paths = [p for p in (self.state["session"] or []) if os.path.exists(p)]
        cur = self.state["session_current"] or 0
        for p in paths:
            self.open_path(p)
        if paths and 0 <= cur < self.tabs.count():
            self.tabs.setCurrentIndex(cur)

    # ================================================================== persistence
    def _remember(self, v):
        if not getattr(v, "restored", True):
            return  # not positioned yet; keep the saved page
        top = v.verticalScrollBar().value()
        page = v.page_index_at_y(top + 1)
        self.state.set_file_info(v.doc.path, page=page, offset=top - v.pages[page].y(),
                                 zoom=v.zoom, fit=v.fit_width)

    def save_state(self):
        for v in self.views():
            self._remember(v)
        self.state["geometry"] = bytes(self.saveGeometry()).hex()
        self.state["session"] = [w.doc.path if isinstance(w, DocumentView) else w.path
                                 for w in (self.tabs.widget(i) for i in range(self.tabs.count()))]
        self.state["session_current"] = max(0, self.tabs.currentIndex())
        self.state.save()

    def closeEvent(self, e):
        if self.confirm_unsaved(self.views()) is False:
            e.ignore()
            return
        self.sidebar.save_notes()
        if self.focus_mode:
            self.toggle_focus()
        self.save_state()
        e.accept()

    # ================================================================== drag & drop
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and any(u.isLocalFile() for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if u.isLocalFile():
                self.open_path(u.toLocalFile())
