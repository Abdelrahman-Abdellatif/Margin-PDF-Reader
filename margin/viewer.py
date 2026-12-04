"""Continuous-scroll page viewer with highlighting, notes, pen and text boxes."""
import math
from collections import OrderedDict

import pymupdf
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QColor, QFont, QGuiApplication, QKeySequence, QPainter,
                         QPainterPath, QPen, QShortcut, QTextOption)
from PyQt6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPlainTextEdit,
                             QPushButton, QScrollArea, QSpinBox, QToolButton, QToolTip,
                             QVBoxLayout, QWidget, QWidgetAction)

from .pdfdoc import MARKUP, PdfDoc
from .theme import HIGHLIGHT_COLORS, icon, swatch_icon

PX_PER_PT = 96 / 72
GAP = 18
CACHE_PAGES = 18
IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
INK_MENU = ["#e04f4f", "#2b6fd6", "#2e9e5b", "#222222", "#c27a25"]


def strong(color: str) -> QColor:
    """A more saturated/darker version of a highlight color (for underline / strike)."""
    c = QColor(color)
    h, s, v, _ = c.getHsv()
    return QColor.fromHsv(max(h, 0), min(255, int(s * 1.7) + 40), int(v * 0.78))


# ======================================================================= dialogs
class NoteDialog(QDialog):
    def __init__(self, parent, title, text="", quote=None, fontsize=None, delete=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(440)
        self.deleted = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        h = QLabel(title)
        h.setStyleSheet("font-size: 13pt; font-weight: 600;")
        lay.addWidget(h)
        if quote:
            q = QLabel("“" + (quote if len(quote) < 280 else quote[:277] + "…") + "”")
            q.setWordWrap(True)
            q.setObjectName("muted")
            q.setStyleSheet("font-style: italic;")
            lay.addWidget(q)
        self.edit = QPlainTextEdit(text)
        self.edit.setPlaceholderText("Write your thoughts…")
        self.edit.setMinimumHeight(150)
        lay.addWidget(self.edit)
        self.size = None
        row = QHBoxLayout()
        if fontsize is not None:
            row.addWidget(QLabel("Size"))
            self.size = QSpinBox()
            self.size.setRange(6, 48)
            self.size.setValue(int(fontsize))
            row.addWidget(self.size)
        if delete:
            d = QPushButton("Delete")
            d.clicked.connect(self._del)
            row.addWidget(d)
        hint = QLabel("Ctrl+Enter to save")
        hint.setObjectName("muted")
        row.addStretch(1)
        row.addWidget(hint)
        c = QPushButton("Cancel")
        c.clicked.connect(self.reject)
        s = QPushButton("Save")
        s.setObjectName("primary")
        s.setDefault(False)
        s.clicked.connect(self.accept)
        row.addWidget(c)
        row.addWidget(s)
        lay.addLayout(row)
        for k in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(k), self, activated=self.accept)
        self.edit.setFocus()
        cur = self.edit.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        self.edit.setTextCursor(cur)

    def _del(self):
        self.deleted = True
        self.accept()

    def text(self):
        return self.edit.toPlainText().rstrip()


# ======================================================================= floating bar
class FloatingBar(QFrame):
    """Little toolbar that pops up next to selected text."""

    def __init__(self, view):
        super().__init__(view.viewport())
        self.view = view
        self.setObjectName("popup")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(2)
        for name, col in HIGHLIGHT_COLORS[:5]:
            b = QToolButton()
            b.setObjectName("swatch")
            b.setIcon(swatch_icon(col, 22))
            b.setIconSize(QSize(22, 22))
            b.setToolTip(f"Highlight {name.lower()}")
            b.clicked.connect(lambda _, c=col: view.markup_selection("Highlight", c))
            lay.addWidget(b)
        self.btns = {}
        sep = QFrame()
        sep.setFixedWidth(1)
        sep.setStyleSheet(f"background: {view.theme['border']};")
        lay.addSpacing(4)
        lay.addWidget(sep)
        lay.addSpacing(4)
        for key, tip, fn in (
            ("underline", "Underline", lambda: view.markup_selection("Underline")),
            ("strike", "Strike out", lambda: view.markup_selection("StrikeOut")),
            ("comment", "Highlight + note", view.highlight_with_note),
            ("copy", "Copy  (Ctrl+C)", view.copy_selection),
            ("tonotes", "Send to my notes", view.selection_to_notes),
        ):
            b = QToolButton()
            b.setIcon(icon(key, view.theme["text"], 18))
            b.setIconSize(QSize(18, 18))
            b.setToolTip(tip)
            b.clicked.connect(fn)
            lay.addWidget(b)
        self.adjustSize()
        self.hide()

    def show_at(self, vp_point: QPointF, above_y: float):
        self.adjustSize()
        vw = self.view.viewport().width()
        x = int(min(max(8, vp_point.x() - self.width() / 2), vw - self.width() - 8))
        y = int(above_y - self.height() - 10)
        if y < 6:
            y = int(vp_point.y() + 18)
        self.move(x, y)
        self.show()
        self.raise_()


# ======================================================================= page widgets
class PageWidget(QWidget):
    def __init__(self, view, i):
        super().__init__()
        self.view, self.i = view, i
        self.setMouseTracking(True)

    def paintEvent(self, e):
        p = QPainter(self)
        self.view.paint_page(p, self.i)

    def mousePressEvent(self, e):
        self.view.page_press(self.i, e)

    def mouseMoveEvent(self, e):
        self.view.page_move(self.i, e)

    def mouseReleaseEvent(self, e):
        self.view.page_release(self.i, e)

    def mouseDoubleClickEvent(self, e):
        self.view.page_double(self.i, e)

    def leaveEvent(self, e):
        self.view.set_hover(None)


class Pages(QWidget):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setObjectName("pages")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        col = QColor(self.view.theme["shadow"])
        a, b = self.view.visible_range(margin=1)
        for i in range(a, b + 1):
            r = QRectF(self.view.pages[i].geometry())
            for k, alpha in ((6, 0.25), (3, 0.5), (1, 1.0)):
                c = QColor(col)
                c.setAlphaF(col.alphaF() * alpha)
                p.setBrush(c)
                p.drawRoundedRect(r.adjusted(-k, -k + 2, k, k + 2), 3 + k, 3 + k)


# ======================================================================= the view
class DocumentView(QScrollArea):
    pageChanged = pyqtSignal(int)
    zoomChanged = pyqtSignal(float)
    sendToNotes = pyqtSignal(str)
    toolRequest = pyqtSignal(str)

    def __init__(self, doc: PdfDoc, theme: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("docview")
        self.doc = doc
        self.theme = theme
        self.zoom = 1.0
        self.fit_width = True
        self.tool = "select"
        self.color = HIGHLIGHT_COLORS[0][1]
        self.ink_color = "#e04f4f"
        self.cache = OrderedDict()
        self._queue = []
        self._cur_page = -1
        self.sel = None          # {"page", "a", "b"} word indices
        self.drag = None
        self.press = None
        self.hover = None
        self.flash = None
        self.search_hits = {}    # page -> [rects]
        self.search_cur = None   # (page, idx)

        self.container = Pages(self)
        lay = QVBoxLayout(self.container)
        lay.setContentsMargins(GAP * 2, GAP + 6, GAP * 2, GAP * 3)
        lay.setSpacing(GAP)
        self.pages = []
        for i in range(doc.page_count):
            w = PageWidget(self, i)
            self.pages.append(w)
            lay.addWidget(w, 0, Qt.AlignmentFlag.AlignHCenter)
        self.setWidget(self.container)
        self.setWidgetResizable(True)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.popup.hide())
        self.verticalScrollBar().setSingleStep(40)
        doc.annotsChanged.connect(self._annots_changed)

        self.popup = FloatingBar(self)
        self._rtimer = QTimer(self, singleShot=True, interval=0, timeout=self._render_next)
        self._fit_timer = QTimer(self, singleShot=True, interval=40, timeout=self._refit)
        self._flash_timer = QTimer(self, singleShot=True, interval=1300, timeout=self._clear_flash)
        self._apply_sizes()
        QShortcut(QKeySequence.StandardKey.Copy, self, activated=self.copy_selection)

    # ---------------------------------------------------------------- geometry
    @property
    def scale(self):
        return self.zoom * PX_PER_PT

    def _apply_sizes(self):
        s = self.scale
        for i, w in enumerate(self.pages):
            pw, ph = self.doc.sizes[i]
            w.setFixedSize(max(1, round(pw * s)), max(1, round(ph * s)))
        lay = self.container.layout()
        lay.activate()
        # resize the container right away so the scrollbar range is correct before we scroll
        hint = lay.sizeHint()
        self.container.resize(max(self.viewport().width(), hint.width()), hint.height())
        lay.activate()

    def _fit_zoom(self):
        avail = self.viewport().width() - 4 * GAP
        maxw = max((w for w, h in self.doc.sizes[:200]), default=600)
        return max(0.2, min(6.0, avail / (maxw * PX_PER_PT)))

    def _refit(self):
        if self.fit_width:
            z = self._fit_zoom()
            if abs(z - self.zoom) > 0.002:
                self.set_zoom(z, keep_fit=True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit_width:
            self._fit_timer.start()
        self.popup.hide()

    def page_index_at_y(self, y):
        lo, hi = 0, len(self.pages) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.pages[mid].y() - GAP / 2 <= y:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def visible_range(self, margin=0):
        if not self.pages:
            return 0, -1
        top = self.verticalScrollBar().value()
        bot = top + self.viewport().height()
        a = max(0, self.page_index_at_y(top) - margin)
        b = min(len(self.pages) - 1, self.page_index_at_y(bot) + margin)
        return a, b

    def current_page(self):
        if not self.pages:
            return 0
        return self.page_index_at_y(self.verticalScrollBar().value() + self.viewport().height() * 0.3)

    def set_zoom(self, z, anchor=None, keep_fit=False):
        z = max(0.2, min(6.0, z))
        if not keep_fit:
            self.fit_width = False
        vp = self.viewport()
        if anchor is None:
            anchor = QPointF(vp.width() / 2, vp.height() / 2)
        vs, hs = self.verticalScrollBar(), self.horizontalScrollBar()
        cy = vs.value() + anchor.y()
        cx = hs.value() + anchor.x()
        i = self.page_index_at_y(cy)
        pg = self.pages[i]
        fy = (cy - pg.y()) / max(1, pg.height())
        fx = (cx - pg.x()) / max(1, pg.width())
        self.zoom = z
        self._apply_sizes()
        pg = self.pages[i]
        vs.setValue(round(pg.y() + fy * pg.height() - anchor.y()))
        hs.setValue(round(pg.x() + fx * pg.width() - anchor.x()))
        self.popup.hide()
        self.container.update()
        self.zoomChanged.emit(self.zoom)

    def zoom_step(self, factor, anchor=None):
        self.set_zoom(self.zoom * factor, anchor)

    def set_fit_width(self):
        self.fit_width = True
        self.set_zoom(self._fit_zoom(), keep_fit=True)

    def goto_page(self, i, y_disp_pt=None):
        i = max(0, min(len(self.pages) - 1, i))
        pg = self.pages[i]
        if y_disp_pt is None:
            self.verticalScrollBar().setValue(pg.y() - GAP // 2 - 4)
        else:
            self.verticalScrollBar().setValue(round(pg.y() + y_disp_pt * self.scale - self.viewport().height() * 0.3))

    def goto_point(self, i, x, y):
        """Scroll so that PDF point (x, y) on page i sits near the top of the view."""
        i = max(0, min(len(self.pages) - 1, i))
        pg = self.pages[i]
        if not y:
            self.goto_page(i)
            return
        p = self.to_w(i, x, y)
        self.verticalScrollBar().setValue(round(pg.y() + p.y() - 28))

    def reading_pos(self):
        """(page, y in PDF space) of the line the reader is looking at (upper part of the view)."""
        vy = self.verticalScrollBar().value() + min(160, self.viewport().height() * 0.25)
        i = self.page_index_at_y(vy)
        pg = self.pages[i]
        _x, y = self.to_pdf(i, QPointF(pg.width() / 2, vy - pg.y()))
        return i, y

    def goto_rect(self, i, rect, flash=True):
        r = self.rect_w(i, rect)
        pg = self.pages[i]
        target = pg.y() + r.center().y() - self.viewport().height() * 0.35
        self.verticalScrollBar().setValue(round(target))
        hs = self.horizontalScrollBar()
        if hs.maximum() > 0:
            hs.setValue(round(pg.x() + r.center().x() - self.viewport().width() / 2))
        if flash:
            self.flash = (i, rect)
            self.pages[i].update()
            self._flash_timer.start()

    def _clear_flash(self):
        if self.flash:
            i = self.flash[0]
            self.flash = None
            if i < len(self.pages):
                self.pages[i].update()

    # ---------------------------------------------------------------- transforms
    def to_w(self, i, x, y):
        m = self.doc.rot[i]
        s = self.scale
        if tuple(m) == IDENT:
            return QPointF(x * s, y * s)
        p = pymupdf.Point(x, y) * m
        return QPointF(p.x * s, p.y * s)

    def rect_w(self, i, r):
        a = self.to_w(i, r[0], r[1])
        b = self.to_w(i, r[2], r[3])
        return QRectF(a, b).normalized()

    def to_pdf(self, i, pos: QPointF):
        s = self.scale
        m = self.doc.derot[i]
        if tuple(m) == IDENT:
            return (pos.x() / s, pos.y() / s)
        p = pymupdf.Point(pos.x() / s, pos.y() / s) * m
        return (p.x, p.y)

    # ---------------------------------------------------------------- rendering
    def set_theme(self, theme):
        self.theme = theme
        self.popup.deleteLater()
        self.popup = FloatingBar(self)
        self.viewport().update()
        self.container.update()
        for w in self.visible_pages():
            w.update()

    def visible_pages(self):
        a, b = self.visible_range()
        return self.pages[a:b + 1]

    def _key(self, w):
        return (round(self.scale, 4), self.theme["name"], w.devicePixelRatioF())

    def paint_page(self, p: QPainter, i):
        w = self.pages[i]
        target = QRectF(0, 0, w.width(), w.height())
        entry = self.cache.get(i)
        if entry and entry[0] == self._key(w):
            self.cache.move_to_end(i)
            p.drawImage(target, entry[1])
        else:
            if entry:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(target, entry[1])
            else:
                th = self.theme
                bg = {"normal": "#ffffff", "sepia": th.get("tint", "#fff"),
                      "night": th.get("page_bg", "#222")}[th["page"]]
                p.fillRect(target, QColor(bg))
            if i not in self._queue:
                self._queue.append(i)
            self._rtimer.start()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_overlay(p, i)

    def _render_next(self):
        from .theme import theme_page_image
        a, b = self.visible_range(margin=1)
        while self._queue:
            i = self._queue.pop(0)
            if not (a <= i <= b):
                continue
            w = self.pages[i]
            key = self._key(w)
            entry = self.cache.get(i)
            if entry and entry[0] == key:
                continue
            try:
                img = self.doc.render(i, self.scale * key[2])
                img = theme_page_image(img, self.theme)
                img.setDevicePixelRatio(key[2])
            except Exception:
                continue
            self.cache[i] = (key, img)
            self.cache.move_to_end(i)
            while len(self.cache) > CACHE_PAGES:
                self.cache.popitem(last=False)
            w.update()
            break
        if self._queue:
            self._rtimer.start()

    def _annots_changed(self, i):
        if 0 <= i < len(self.pages):
            self.pages[i].update()

    def _adapt(self, color):
        c = QColor(color)
        if self.theme["dark"] and c.lightness() < 120:
            h, s, _light, _ = c.getHsl()
            c = QColor.fromHsl(max(h, 0), s, 190)
        return c

    def _paint_overlay(self, p: QPainter, i):
        th = self.theme
        dark = th["dark"]
        s = self.scale
        # search hits
        hits = self.search_hits.get(i)
        if hits:
            for k, r in enumerate(hits):
                cur = self.search_cur == (i, k)
                c = QColor("#ff8a3d" if cur else "#ffb36b")
                c.setAlpha(150 if cur else 85)
                rr = self.rect_w(i, r).adjusted(-1, -1, 1, 1)
                p.setPen(QPen(QColor("#e8711f"), 1.5) if cur else Qt.PenStyle.NoPen)
                p.setBrush(c)
                p.drawRoundedRect(rr, 2, 2)
        # annotations
        for a in self.doc.annots(i):
            hov = self.hover is not None and self.hover[0] == i and self.hover[1] == a.xref
            if a.kind in MARKUP:
                rects = [self.rect_w(i, q) for q in a.quads]
                if a.kind == "Highlight":
                    c = QColor(a.color)
                    p.setPen(Qt.PenStyle.NoPen)
                    if dark:
                        c.setAlpha(110 if not hov else 150)
                        p.setBrush(c)
                        for r in rects:
                            p.drawRoundedRect(r, 2, 2)
                    else:
                        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                        if hov:
                            c = c.darker(112)
                        p.setBrush(c)
                        for r in rects:
                            p.drawRoundedRect(r, 2, 2)
                        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                else:
                    c = self._adapt(strong(a.color).name()) if dark else strong(a.color)
                    for r in rects:
                        lw = max(1.4, r.height() * 0.085)
                        p.setPen(QPen(c, lw * (1.4 if hov else 1), cap=Qt.PenCapStyle.RoundCap))
                        if a.kind == "StrikeOut":
                            y = r.center().y() + r.height() * 0.05
                            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                        elif a.kind == "Squiggly":
                            path = QPainterPath(QPointF(r.left(), r.bottom() - lw))
                            x, up, step = r.left(), True, max(2.0, r.height() * 0.15)
                            while x < r.right():
                                x += step
                                path.lineTo(QPointF(min(x, r.right()), r.bottom() - (lw * 2.5 if up else lw)))
                                up = not up
                            p.setBrush(Qt.BrushStyle.NoBrush)
                            p.drawPath(path)
                        else:
                            y = r.bottom() - lw * 0.6
                            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
                if a.content and rects:
                    r = rects[-1]
                    rad = max(3.5, 4.5 * s / PX_PER_PT * 0.75)
                    p.setPen(QPen(QColor(th["panel"]), 1.5))
                    p.setBrush(strong(a.color))
                    p.drawEllipse(QPointF(r.right() + rad * 0.3, r.top() - rad * 0.2), rad, rad)
            elif a.kind == "Ink":
                c = self._adapt(a.color)
                pen = QPen(c, max(1.0, a.width * s) * (1.25 if hov else 1))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                for stroke in a.ink:
                    if not stroke:
                        continue
                    path = QPainterPath(self.to_w(i, *stroke[0]))
                    for pt in stroke[1:]:
                        path.lineTo(self.to_w(i, *pt))
                    p.drawPath(path)
            elif a.kind == "Text":
                r = self.rect_w(i, a.rect)
                side = max(16.0, min(r.width(), r.height()))
                r = QRectF(r.left(), r.top(), side, side)
                self._draw_note_icon(p, r, QColor(a.color), hov)
            elif a.kind == "FreeText":
                r = self.rect_w(i, a.rect)
                if hov or self.tool == "text":
                    pen = QPen(QColor(th["accent"]), 1, Qt.PenStyle.DashLine)
                    p.setPen(pen)
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 3, 3)
                f = QFont()
                f.setPixelSize(max(4, round((a.fontsize or 12) * s)))
                p.setFont(f)
                p.setPen(self._adapt(a.color))
                opt = QTextOption()
                opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
                p.drawText(r.adjusted(2 * s / PX_PER_PT, 1, 0, 0), a.content, opt)
        # selection
        if self.sel and self.sel["page"] == i:
            c = QColor(th["accent"])
            c.setAlpha(70)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            for r in self.sel_rects():
                p.drawRect(self.rect_w(i, r))
        # live drags
        if self.drag and self.press and self.press["page"] == i:
            d = self.drag
            if d in ("area", "box") and self.press.get("cur"):
                r = QRectF(self.to_w(i, *self.press["pt"]), self.to_w(i, *self.press["cur"])).normalized()
                c = QColor(self.color if d == "area" else th["accent"])
                p.setPen(QPen(QColor(th["accent"]), 1, Qt.PenStyle.DashLine))
                c.setAlpha(70)
                p.setBrush(c)
                p.drawRect(r)
            elif d == "ink" and len(self.press.get("ink", [])) > 1:
                pen = QPen(self._adapt(self.ink_color), max(1.0, 1.5 * s))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                pts = self.press["ink"]
                path = QPainterPath(self.to_w(i, *pts[0]))
                for pt in pts[1:]:
                    path.lineTo(self.to_w(i, *pt))
                p.drawPath(path)
        # flash
        if self.flash and self.flash[0] == i:
            r = self.rect_w(i, self.flash[1]).adjusted(-4, -4, 4, 4)
            p.setPen(QPen(QColor(th["accent"]), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 5, 5)

    def _draw_note_icon(self, p, r, c, hov):
        if hov:
            r = r.adjusted(-2, -2, 2, 2)
        fold = r.width() * 0.32
        path = QPainterPath()
        path.moveTo(r.topLeft())
        path.lineTo(r.right() - fold, r.top())
        path.lineTo(r.right(), r.top() + fold)
        path.lineTo(r.bottomRight())
        path.lineTo(r.bottomLeft())
        path.closeSubpath()
        p.setPen(QPen(c.darker(150), 1))
        p.setBrush(c)
        p.drawPath(path)
        p.setBrush(c.darker(118))
        tri = QPainterPath()
        tri.moveTo(r.right() - fold, r.top())
        tri.lineTo(r.right() - fold, r.top() + fold)
        tri.lineTo(r.right(), r.top() + fold)
        tri.closeSubpath()
        p.drawPath(tri)
        p.setPen(QPen(c.darker(170), max(1.0, r.height() * 0.07)))
        for k in (0.45, 0.62, 0.79):
            y = r.top() + r.height() * k
            p.drawLine(QPointF(r.left() + r.width() * 0.2, y), QPointF(r.right() - r.width() * 0.2, y))

    # ---------------------------------------------------------------- hit tests
    def word_at(self, i, pt, strict=True, pad=2.0):
        words = self.doc.words(i)
        x, y = pt
        best, bestd = None, 1e18
        for k, w in enumerate(words):
            if w.x0 - pad <= x <= w.x1 + pad and w.y0 - pad <= y <= w.y1 + pad:
                return k
            if not strict:
                dx = max(w.x0 - x, 0, x - w.x1)
                dy = max(w.y0 - y, 0, y - w.y1)
                d = dx * dx + dy * dy * 4
                if d < bestd:
                    best, bestd = k, d
        return best

    def hit_ann(self, i, pt):
        x, y = pt
        for a in reversed(self.doc.annots(i)):
            if a.kind in MARKUP:
                for q in a.quads:
                    if q[0] - 1 <= x <= q[2] + 1 and q[1] - 1 <= y <= q[3] + 1:
                        return a
            elif a.kind in ("Text", "FreeText"):
                r = a.rect
                if r[0] - 2 <= x <= r[2] + 2 and r[1] - 2 <= y <= r[3] + 2:
                    return a
            elif a.kind == "Ink":
                tol = max(3.0, a.width) + 2.0 / self.zoom
                for stroke in a.ink:
                    for (x1, y1), (x2, y2) in zip(stroke, stroke[1:]):
                        if _seg_dist(x, y, x1, y1, x2, y2) <= tol:
                            return a
                    if len(stroke) == 1 and math.hypot(x - stroke[0][0], y - stroke[0][1]) <= tol:
                        return a
        return None

    # ---------------------------------------------------------------- selection
    def sel_rects(self):
        if not self.sel:
            return []
        return self.doc.line_rects(self.sel["page"], self.sel["a"], self.sel["b"])

    def sel_text(self):
        if not self.sel:
            return ""
        words = self.doc.words(self.sel["page"])
        a, b = sorted((self.sel["a"], self.sel["b"]))
        out, last = [], None
        for w in words[a:b + 1]:
            key = (w.block, w.line)
            if last is not None:
                out.append("\n" if key[0] != last[0] else " ")
            out.append(w.text)
            last = key
        txt = "".join(out)
        return txt

    def clear_selection(self):
        if self.sel:
            i = self.sel["page"]
            self.sel = None
            self.pages[i].update()
        self.popup.hide()

    def copy_selection(self):
        t = self.sel_text()
        if t:
            QGuiApplication.clipboard().setText(" ".join(t.replace("-\n", "").split()))
            self.window().toast("Copied")
        self.clear_selection()

    def markup_selection(self, kind, color=None):
        if not self.sel or not self.doc.is_pdf:
            return None
        color = color or self.color
        if kind == "Highlight":
            self.color = color
        rects = self.sel_rects()
        i = self.sel["page"]
        xref = self.doc.add({"kind": kind, "page": i, "quads": rects, "color": color, "content": ""})
        self.clear_selection()
        return (i, xref)

    def highlight_with_note(self):
        quote = " ".join(self.sel_text().split())
        res = self.markup_selection("Highlight")
        if res:
            self.edit_note(self.doc.find_ann(*res), quote=quote, fresh=True)

    def selection_to_notes(self):
        t = " ".join(self.sel_text().replace("-\n", "").split())
        if t:
            self.sendToNotes.emit(f"> {t}\n— p. {self.sel['page'] + 1}\n\n")
        self.clear_selection()

    # ---------------------------------------------------------------- annotation actions
    def edit_note(self, a, quote=None, fresh=False):
        if a is None:
            return
        if quote is None and a.kind in MARKUP:
            quote = self.doc.ann_text(a)
        title = ("Note" if a.kind != "FreeText" else "Text box") + f" · page {a.page + 1}"
        dlg = NoteDialog(self.window(), title, a.content, quote=quote,
                         fontsize=a.fontsize if a.kind == "FreeText" else None,
                         delete=not fresh and a.kind in ("Text", "FreeText"))
        if dlg.exec():
            if dlg.deleted:
                self.doc.delete(a.page, a.xref)
                return
            txt = dlg.text()
            if a.kind == "FreeText" and dlg.size and dlg.size.value() != int(a.fontsize or 12):
                spec = self.doc.spec_of(a)
                spec["content"], spec["fontsize"] = txt, dlg.size.value()
                self.doc.delete(a.page, a.xref)
                self.doc.add(spec)
            elif txt != a.content:
                if a.kind == "FreeText" and not txt:
                    self.doc.delete(a.page, a.xref)
                else:
                    self.doc.update(a.page, a.xref, content=txt)

    def ann_menu(self, a, global_pos):
        th = self.theme
        m = QMenu(self)
        if a.kind in MARKUP or a.kind in ("Text", "Ink"):
            row = QWidget()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(8, 4, 8, 4)
            hl.setSpacing(2)
            cols = [c for _, c in HIGHLIGHT_COLORS] if a.kind != "Ink" else INK_MENU
            for c in cols:
                b = QToolButton()
                b.setObjectName("swatch")
                b.setIcon(swatch_icon(c, 22, ring=th["text"] if c == a.color else None))
                b.setIconSize(QSize(22, 22))
                b.clicked.connect(lambda _, c=c: (m.close(), self.doc.update(a.page, a.xref, color=c)))
                hl.addWidget(b)
            wa = QWidgetAction(m)
            wa.setDefaultWidget(row)
            m.addAction(wa)
            m.addSeparator()
        if a.kind != "Ink":
            m.addAction(icon("comment", th["text"], 16), "Edit note…" if a.content else "Add note…",
                        lambda: self.edit_note(a))
        if a.kind in MARKUP:
            if a.kind != "Highlight":
                m.addAction(icon("highlight", th["text"], 16), "Make highlight",
                            lambda: self._convert(a, "Highlight"))
            text = self.doc.ann_text(a)
            m.addAction(icon("copy", th["text"], 16), "Copy text",
                        lambda: QGuiApplication.clipboard().setText(text))
        if a.kind in MARKUP or a.content:
            m.addAction(icon("tonotes", th["text"], 16), "Send to my notes", lambda: self.ann_to_notes(a))
        m.addSeparator()
        m.addAction(icon("trash", th["text"], 16), "Delete", lambda: self.doc.delete(a.page, a.xref))
        m.exec(global_pos)

    def _convert(self, a, kind):
        spec = self.doc.spec_of(a)
        spec["kind"] = kind
        self.doc.delete(a.page, a.xref)
        self.doc.add(spec)

    def ann_to_notes(self, a):
        txt = self.doc.ann_text(a)
        parts = []
        if txt:
            parts.append("> " + txt)
        if a.content and a.kind != "FreeText":
            parts.append(a.content)
        parts.append(f"— p. {a.page + 1}")
        self.sendToNotes.emit("\n".join(parts) + "\n\n")

    def set_hover(self, h):
        if h != self.hover:
            old = self.hover
            self.hover = h
            for x in (old, h):
                if x and x[0] < len(self.pages):
                    self.pages[x[0]].update()

    # ---------------------------------------------------------------- mouse
    def page_press(self, i, e):
        self.setFocus()
        self.popup.hide()
        pos = e.position()
        pt = self.to_pdf(i, pos)
        btn = e.button()
        self.press = {"page": i, "pt": pt, "pos": pos, "gpos": e.globalPosition(), "moved": False,
                      "vs": self.verticalScrollBar().value(), "hs": self.horizontalScrollBar().value()}
        if btn == Qt.MouseButton.MiddleButton:
            self.drag = "pan"
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if btn == Qt.MouseButton.RightButton:
            a = self.hit_ann(i, pt)
            self.drag = None
            if a:
                self.ann_menu(a, e.globalPosition().toPoint())
            elif self.sel:
                self._show_popup(i, pos)
            return
        if btn != Qt.MouseButton.LeftButton:
            return
        t = self.tool
        if self.sel and self.sel["page"] != i:
            self.clear_selection()
        if t in ("select", "highlight", "underline", "strike"):
            ann = self.hit_ann(i, pt)
            self.press["ann"] = ann
            w = self.word_at(i, pt, strict=True, pad=2.0 if t == "select" else 4.0)
            if w is not None:
                self.clear_selection()
                self.sel = {"page": i, "a": w, "b": w}
                self.drag = "select"
                self.pages[i].update()
            elif t == "select":
                self.clear_selection()
                self.drag = None if ann else "pan"
            else:
                self.clear_selection()
                self.drag = "area" if self.doc.is_pdf else "pan"
        elif t == "note":
            self.drag = "note"
        elif t == "text":
            ann = self.hit_ann(i, pt)
            if ann and ann.kind == "FreeText":
                self.drag = None
                self.press["ann"] = ann
            else:
                self.drag = "box"
        elif t == "pen":
            self.drag = "ink"
            self.press["ink"] = [pt]
        elif t == "eraser":
            self.drag = "erase"
            self._erase(i, pt)

    def page_move(self, i, e):
        pos = e.position()
        pt = self.to_pdf(i, pos)
        pr = self.press
        if pr and (e.buttons() != Qt.MouseButton.NoButton):
            if (pos - pr["pos"]).manhattanLength() > 3:
                pr["moved"] = True
            d = self.drag
            if d == "pan":
                delta = e.globalPosition() - pr["gpos"]
                self.verticalScrollBar().setValue(round(pr["vs"] - delta.y()))
                self.horizontalScrollBar().setValue(round(pr["hs"] - delta.x()))
                return
            if d == "select":
                w = self.word_at(i, pt, strict=False)
                if w is not None and w != self.sel["b"]:
                    self.sel["b"] = w
                    self.pages[i].update()
                self._autoscroll(i, pos)
            elif d in ("area", "box"):
                pr["cur"] = pt
                self.pages[i].update()
                self._autoscroll(i, pos)
            elif d == "ink":
                last = pr["ink"][-1]
                if math.hypot(pt[0] - last[0], pt[1] - last[1]) > 0.6 / self.zoom:
                    pr["ink"].append(pt)
                    self.pages[i].update()
            elif d == "erase":
                self._erase(i, pt)
            return
        # hover
        hover_tools = ("select", "eraser", "text", "highlight", "underline", "strike")
        a = self.hit_ann(i, pt) if self.tool in hover_tools else None
        self.set_hover((i, a.xref) if a else None)
        if a and a.content and a.kind != "FreeText":
            QToolTip.showText(e.globalPosition().toPoint(), a.content[:600], self.pages[i])
        elif not a:
            QToolTip.hideText()
        self._update_cursor(i, pt, a)

    def _update_cursor(self, i, pt, a):
        t = self.tool
        C = Qt.CursorShape
        if t == "select":
            if a and self.word_at(i, pt, strict=True) is None:
                c = C.PointingHandCursor
            elif self.word_at(i, pt, strict=True) is not None:
                c = C.IBeamCursor
            else:
                c = C.OpenHandCursor
        elif t in ("highlight", "underline", "strike"):
            c = C.IBeamCursor if self.word_at(i, pt, strict=True, pad=4) is not None else C.CrossCursor
        elif t == "eraser":
            c = C.PointingHandCursor if a else C.ForbiddenCursor
        elif t == "text" and a and a.kind == "FreeText":
            c = C.PointingHandCursor
        else:
            c = C.CrossCursor
        self.pages[i].setCursor(c)

    def _autoscroll(self, i, pos):
        y = self.pages[i].mapTo(self.viewport(), pos.toPoint()).y()
        vs = self.verticalScrollBar()
        h = self.viewport().height()
        if y < 20:
            vs.setValue(vs.value() - 18)
        elif y > h - 20:
            vs.setValue(vs.value() + 18)

    def page_release(self, i, e):
        pr, d = self.press, self.drag
        self.drag = None
        if pr is None:
            return
        pos = e.position()
        pt = self.to_pdf(i, pos)
        t = self.tool
        if d == "pan":
            self.viewport().unsetCursor()
            if not pr["moved"] and t == "select":
                self.clear_selection()
        elif d == "select":
            clicked = not pr["moved"]
            if clicked:
                self.clear_selection()
                if pr.get("ann"):
                    self.ann_menu(pr["ann"], e.globalPosition().toPoint())
            elif t == "select":
                self._show_popup(i, pos)
            else:
                kind = {"highlight": "Highlight", "underline": "Underline", "strike": "StrikeOut"}[t]
                self.markup_selection(kind)
        elif d is None and pr.get("ann") and not pr["moved"]:
            a = pr["ann"]
            if t == "text" and a.kind == "FreeText":
                self.edit_note(a)
            else:
                self.ann_menu(a, e.globalPosition().toPoint())
        elif d == "area":
            cur = pr.get("cur")
            if cur:
                (x0, y0), (x1, y1) = pr["pt"], cur
                r = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                if r[2] - r[0] > 4 and r[3] - r[1] > 4:
                    kind = {"highlight": "Highlight", "underline": "Underline", "strike": "StrikeOut"}[t]
                    self.doc.add({"kind": kind, "page": i, "quads": [r], "color": self.color, "content": ""})
            self.pages[i].update()
        elif d == "note" and self.doc.is_pdf:
            dlg = NoteDialog(self.window(), f"New note · page {i + 1}")
            if dlg.exec() and dlg.text():
                x, y = pt
                self.doc.add({"kind": "Text", "page": i, "point": (x - 8, y + 8), "color": self.color,
                              "content": dlg.text()})
        elif d == "box" and self.doc.is_pdf:
            cur = pr.get("cur")
            x0, y0 = pr["pt"]
            if cur and abs(cur[0] - x0) > 12 and abs(cur[1] - y0) > 8:
                r = (min(x0, cur[0]), min(y0, cur[1]), max(x0, cur[0]), max(y0, cur[1]))
            else:
                r = (x0, y0, x0 + 220, y0 + 50)
            self.pages[i].update()
            dlg = NoteDialog(self.window(), f"Text box · page {i + 1}", fontsize=12)
            if dlg.exec() and dlg.text():
                fs = dlg.size.value()
                lines = max(1, dlg.text().count("\n") + 1)
                r = (r[0], r[1], r[2], max(r[3], r[1] + lines * fs * 1.35 + 6))
                self.doc.add({"kind": "FreeText", "page": i, "rect": r, "color": self.ink_color,
                              "content": dlg.text(), "fontsize": fs})
        elif d == "ink" and self.doc.is_pdf:
            pts = pr.get("ink", [])
            if len(pts) == 1:
                pts = [pts[0], (pts[0][0] + 0.5, pts[0][1] + 0.5)]
            self.doc.add({"kind": "Ink", "page": i, "ink": [pts], "color": self.ink_color, "width": 1.5})
        self.press = None

    def page_double(self, i, e):
        pt = self.to_pdf(i, e.position())
        a = self.hit_ann(i, pt)
        if a and self.tool in ("select", "text") and a.kind != "Ink":
            self.press = None
            self.drag = None
            self.clear_selection()
            self.edit_note(a)
            return
        if self.tool == "select":
            w = self.word_at(i, pt, strict=True)
            if w is not None:
                self.sel = {"page": i, "a": w, "b": w}
                self.pages[i].update()
                self.press = None
                self.drag = None
                self._show_popup(i, e.position())

    def _show_popup(self, i, pos):
        if not self.sel or not self.doc.is_pdf:
            return
        rects = self.sel_rects()
        if not rects:
            return
        top = min(self.rect_w(i, r).top() for r in rects)
        vp_top = self.pages[i].mapTo(self.viewport(), QPointF(0, top).toPoint()).y()
        vp_pos = QPointF(self.pages[i].mapTo(self.viewport(), pos.toPoint()))
        self.popup.show_at(vp_pos, vp_top)

    def _erase(self, i, pt):
        a = self.hit_ann(i, pt)
        if a:
            self.doc.delete(i, a.xref)

    # ---------------------------------------------------------------- misc events
    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            dy = e.angleDelta().y()
            if dy:
                self.zoom_step(1.1 if dy > 0 else 1 / 1.1, e.position())
            e.accept()
            return
        self.popup.hide()
        super().wheelEvent(e)

    def keyPressEvent(self, e):
        k = e.key()
        vs = self.verticalScrollBar()
        if k == Qt.Key.Key_Escape:
            if self.sel or self.popup.isVisible():
                self.clear_selection()
            else:
                self.toolRequest.emit("select")
            return
        if k in (Qt.Key.Key_J,):
            vs.setValue(vs.value() + 60)
            return
        if k in (Qt.Key.Key_K,):
            vs.setValue(vs.value() - 60)
            return
        if k == Qt.Key.Key_Space:
            step = int(self.viewport().height() * 0.9)
            vs.setValue(vs.value() + (-step if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else step))
            return
        if k == Qt.Key.Key_Home and not e.modifiers():
            vs.setValue(0)
            return
        if k == Qt.Key.Key_End and not e.modifiers():
            vs.setValue(vs.maximum())
            return
        if k in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.horizontalScrollBar().maximum() == 0:
            self.goto_page(self.current_page() + (1 if k == Qt.Key.Key_Right else -1))
            return
        super().keyPressEvent(e)

    def _on_scroll(self, _v):
        self.popup.hide()
        c = self.current_page()
        if c != self._cur_page:
            self._cur_page = c
            self.pageChanged.emit(c)

    # ---------------------------------------------------------------- search
    def set_search(self, hits, cur):
        old = set(self.search_hits) | ({self.search_cur[0]} if self.search_cur else set())
        self.search_hits = hits
        self.search_cur = cur
        for i in old | set(hits):
            if i < len(self.pages):
                self.pages[i].update()

    def set_tool(self, t):
        self.tool = t
        if t not in ("select",):
            self.popup.hide()
        for w in self.visible_pages():
            w.update()


def _seg_dist(px, py, x1, y1, x2, y2):
    dx, dy = x2 - x1, y2 - y1
    if dx == dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))
