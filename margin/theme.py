"""Themes (UI + page tinting) and line icons."""
from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

THEMES = {
    "paper": dict(
        name="Paper", dark=False, page="normal",
        canvas="#e8e3da", bg="#f7f4ee", panel="#fbfaf6", text="#2d2b28", sub="#837d72",
        accent="#c27a25", accent_text="#ffffff", border="#e2dbcf", hover="#efe9de",
        sel="#f2e0c2", input="#ffffff", shadow="#00000022",
    ),
    "sepia": dict(
        name="Sepia", dark=False, page="sepia", tint="#f5ead3",
        canvas="#d8cab0", bg="#efe5cf", panel="#f4ecd9", text="#43362a", sub="#8a7a64",
        accent="#a8642a", accent_text="#ffffff", border="#dccfb5", hover="#e7dbc1",
        sel="#e5cfa6", input="#faf4e6", shadow="#3b2a1422",
    ),
    "night": dict(
        name="Night", dark=True, page="night", page_bg="#202128", page_fg="#e2dac9",
        canvas="#141519", bg="#1b1c21", panel="#202127", text="#e2dac9", sub="#8f8a80",
        accent="#e3a857", accent_text="#1b1c21", border="#2d2e36", hover="#292a31",
        sel="#3b3326", input="#26272e", shadow="#00000066",
    ),
}
THEME_ORDER = ["paper", "sepia", "night"]

HIGHLIGHT_COLORS = [
    ("Yellow", "#ffd54f"),
    ("Green", "#9ee09e"),
    ("Blue", "#8ecbff"),
    ("Pink", "#ff9ec4"),
    ("Orange", "#ffb26b"),
    ("Purple", "#c9a7f5"),
]
INK_COLORS = ["#e04f4f", "#2b6fd6", "#2e9e5b", "#222222"]


def theme_page_image(img: QImage, th: dict) -> QImage:
    """Tint a rendered page so reading is easier on the eyes."""
    mode = th["page"]
    if mode == "normal":
        return img
    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    r = img.rect()
    if mode == "sepia":
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        p.fillRect(r, QColor(th["tint"]))
    elif mode == "night":
        # invert -> warm text on soft dark background
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Difference)
        p.fillRect(r, Qt.GlobalColor.white)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        p.fillRect(r, QColor(th["page_fg"]))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        p.fillRect(r, QColor(th["page_bg"]))
    p.end()
    return img


def icon_file(name: str, color: str) -> str:
    """Write an icon as an SVG file (for stylesheets that need a url)."""
    import os
    from .storage import DATA_DIR
    d = os.path.join(DATA_DIR, "icons")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, f"{name}-{color.lstrip('#')}.svg")
    if not os.path.exists(path):
        body = _P[name].replace("currentColor", color)
        with open(path, "w") as f:
            f.write(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
                    f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    return path


def qss(th: dict) -> str:
    close = icon_file("close", th["sub"])
    return f"""
QTabBar::close-button {{ image: url({close}); subcontrol-position: right; margin: 2px; padding: 2px; border-radius: 4px; }}
QTabBar::close-button:hover {{ background: {th['hover']}; }}
* {{ color: {th['text']}; font-size: 10.5pt; }}
QMainWindow, QWidget#central, QWidget#welcome {{ background: {th['bg']}; }}
QWidget#toolbar {{ background: {th['bg']}; border-bottom: 1px solid {th['border']}; }}
QWidget#sidebar {{ background: {th['panel']}; border-right: 1px solid {th['border']}; }}
QScrollArea#docview {{ background: {th['canvas']}; border: none; }}
QWidget#pages {{ background: {th['canvas']}; }}
QToolButton {{ background: transparent; border: none; border-radius: 8px; padding: 5px; }}
QToolButton:hover {{ background: {th['hover']}; }}
QToolButton:checked {{ background: {th['sel']}; }}
QToolButton:disabled {{ color: {th['sub']}; }}
QToolButton#swatch {{ border-radius: 11px; padding: 0; }}
QPushButton {{ background: {th['input']}; border: 1px solid {th['border']}; border-radius: 8px; padding: 6px 14px; }}
QPushButton:hover {{ background: {th['hover']}; }}
QPushButton#primary {{ background: {th['accent']}; color: {th['accent_text']}; border: none; font-weight: 600; }}
QPushButton#primary:hover {{ background: {th['accent']}; }}
QPushButton#link {{ background: transparent; border: none; text-align: left; padding: 6px 8px; border-radius: 6px; }}
QPushButton#link:hover {{ background: {th['hover']}; }}
QPushButton#seg {{ background: transparent; border: none; border-radius: 7px; padding: 5px 10px; color: {th['sub']}; }}
QPushButton#seg:checked {{ background: {th['sel']}; color: {th['text']}; font-weight: 600; }}
QLineEdit, QSpinBox, QComboBox {{ background: {th['input']}; border: 1px solid {th['border']}; border-radius: 7px; padding: 4px 8px; selection-background-color: {th['accent']}; selection-color: {th['accent_text']}; }}
QLineEdit:focus, QSpinBox:focus {{ border: 1px solid {th['accent']}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QPlainTextEdit, QTextEdit {{ background: {th['input']}; border: 1px solid {th['border']}; border-radius: 10px; padding: 8px; selection-background-color: {th['accent']}; selection-color: {th['accent_text']}; }}
QTreeWidget, QListWidget {{ background: transparent; border: none; outline: none; }}
QTreeWidget::item, QListWidget::item {{ padding: 4px 2px; border-radius: 6px; }}
QTreeWidget::item:hover, QListWidget::item:hover {{ background: {th['hover']}; }}
QTreeWidget::item:selected, QListWidget::item:selected {{ background: {th['sel']}; color: {th['text']}; }}
QTabWidget::pane {{ border: none; }}
QTabBar {{ background: {th['bg']}; }}
QTabBar::tab {{ background: transparent; color: {th['sub']}; padding: 6px 12px; margin: 4px 2px 0 2px; border-top-left-radius: 8px; border-top-right-radius: 8px; max-width: 260px; }}
QTabBar::tab:selected {{ background: {th['canvas']}; color: {th['text']}; }}
QTabBar::tab:hover:!selected {{ background: {th['hover']}; }}
QStatusBar {{ background: {th['bg']}; border-top: 1px solid {th['border']}; color: {th['sub']}; }}
QStatusBar QLabel {{ color: {th['sub']}; padding: 0 6px; }}
QLabel#muted {{ color: {th['sub']}; }}
QLabel#title {{ font-size: 22pt; font-weight: 600; }}
QLabel#h2 {{ font-size: 9pt; font-weight: 700; color: {th['sub']}; letter-spacing: 1px; }}
QMenu {{ background: {th['panel']}; border: 1px solid {th['border']}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 6px 22px 6px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {th['hover']}; }}
QMenu::separator {{ height: 1px; background: {th['border']}; margin: 4px 8px; }}
QFrame#popup {{ background: {th['panel']}; border: 1px solid {th['border']}; border-radius: 12px; }}
QFrame#searchbar {{ background: {th['bg']}; border-bottom: 1px solid {th['border']}; }}
QLabel#toast {{ background: {th['text']}; color: {th['bg']}; border-radius: 12px; padding: 10px 18px; font-weight: 600; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {th['border']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {th['sub']}; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {th['border']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ width: 0; height: 0; background: none; }}
QSplitter::handle {{ background: {th['border']}; width: 1px; }}
QToolTip {{ background: {th['panel']}; color: {th['text']}; border: 1px solid {th['border']}; border-radius: 6px; padding: 6px; }}
QDialog {{ background: {th['bg']}; }}
"""


# ---------------------------------------------------------------- icons
_P = {
    "open": '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"/>',
    "sidebar": '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M9 3v18"/>',
    "select": '<path d="M5 3l6.5 17 2.3-7.2L21 10.5z"/>',
    "highlight": '<path d="m9 11-6 6v3h9l3-3"/><path d="m22 12-4.6 4.6a2 2 0 0 1-2.8 0l-5.2-5.2a2 2 0 0 1 0-2.8L14 4"/>',
    "underline": '<path d="M6 4v6a6 6 0 0 0 12 0V4"/><path d="M4 20h16"/>',
    "strike": '<path d="M16 4H9a3 3 0 0 0-2.83 4"/><path d="M14 12a4 4 0 0 1 0 8H6"/><path d="M4 12h16"/>',
    "note": '<path d="M15.5 3H5a2 2 0 0 0-2 2v14c0 1.1.9 2 2 2h14a2 2 0 0 0 2-2V8.5L15.5 3Z"/><path d="M15 3v6h6"/>',
    "text": '<path d="M4 7V4h16v3"/><path d="M9 20h6"/><path d="M12 4v16"/>',
    "pen": '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
    "eraser": '<path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21"/><path d="M22 21H7"/><path d="m5 11 9 9"/>',
    "undo": '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-9-9 9 9 0 0 0-6 2.3L3 13"/>',
    "redo": '<path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 9-9 9 9 0 0 1 6 2.3l3 2.7"/>',
    "zoom_in": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/><path d="M11 8v6"/><path d="M8 11h6"/>',
    "zoom_out": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/><path d="M8 11h6"/>',
    "fit": '<path d="M21 12H3"/><path d="m7 8-4 4 4 4"/><path d="m17 8 4 4-4 4"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>',
    "theme": '<circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 0 1 0 18Z" fill="currentColor"/>',
    "focus": '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    "timer": '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2 2"/><path d="M10 2h4"/>',
    "up": '<path d="m18 15-6-6-6 6"/>',
    "down": '<path d="m6 9 6 6 6-6"/>',
    "close": '<path d="M18 6 6 18M6 6l12 12"/>',
    "copy": '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    "tonotes": '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M2 6h4M2 10h4M2 14h4M2 18h4"/><path d="M10 8h5M10 12h6M10 16h4"/>',
    "trash": '<path d="M3 6h18"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/>',
    "comment": '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    "book": '<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>',
    "export": '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><path d="m7 10 5 5 5-5"/><path d="M12 15V3"/>',
    "settings": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
    "toc": '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
}


def icon(name: str, color: str, size: int = 20) -> QIcon:
    body = _P[name].replace("currentColor", color)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    r = QSvgRenderer(QByteArray(svg.encode()))
    ic = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r.render(p, QRectF(0, 0, size * scale, size * scale))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic


def swatch_icon(color: str, size: int = 18, ring: str | None = None) -> QIcon:
    ic = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        if ring:
            p.setBrush(QColor(ring))
            p.drawEllipse(QRectF(0, 0, size * scale, size * scale))
            p.setBrush(QColor(color))
            m = 3 * scale
            p.drawEllipse(QRectF(m, m, size * scale - 2 * m, size * scale - 2 * m))
        else:
            p.setBrush(QColor(color))
            m = 2 * scale
            p.drawEllipse(QRectF(m, m, size * scale - 2 * m, size * scale - 2 * m))
        p.end()
        pm.setDevicePixelRatio(scale)
        ic.addPixmap(pm)
    return ic
