"""Document model: rendering, text, annotations (stored in the PDF itself), undo/redo, saving."""
import os
import re
import shutil

import pymupdf
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QImage

from . import storage

MARKUP = ("Highlight", "Underline", "StrikeOut", "Squiggly")
SUPPORTED = MARKUP + ("Ink", "Text", "FreeText")
AUTHOR = "Margin"


def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def rgb_to_hex(c, default="#ffd54f"):
    if not c:
        return default
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v * 255))) for v in c[:3])


class Ann:
    """Parsed annotation, coordinates in unrotated PDF space."""
    __slots__ = ("page", "xref", "kind", "rect", "quads", "ink", "color", "content", "width", "fontsize")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class Word:
    __slots__ = ("x0", "y0", "x1", "y1", "text", "block", "line")

    def __init__(self, t):
        self.x0, self.y0, self.x1, self.y1, self.text, self.block, self.line = t[0], t[1], t[2], t[3], t[4], t[5], t[6]


class PdfDoc(QObject):
    annotsChanged = pyqtSignal(int)      # page index
    dirtyChanged = pyqtSignal(bool)
    historyChanged = pyqtSignal()

    def __init__(self, path, password=None):
        super().__init__()
        self.path = os.path.abspath(path)
        self.doc = pymupdf.open(self.path)
        if self.doc.needs_pass:
            if not password or not self.doc.authenticate(password):
                self.doc.close()
                raise PermissionError("password")
        self.password = password
        self.is_pdf = self.doc.is_pdf
        self.dirty = False
        self.undo_stack, self.redo_stack = [], []
        self._handles = {}          # (page, xref) -> handle dict shared by history ops
        self._touched = set()       # pages whose annotations changed this session
        self._init_pages()

    def _init_pages(self):
        self.sizes, self.rot, self.derot = [], [], []
        for p in self.doc:
            self.sizes.append((p.rect.width, p.rect.height))
            self.rot.append(p.rotation_matrix)
            self.derot.append(p.derotation_matrix)
        self._words, self._annots = {}, {}

    @property
    def page_count(self):
        return len(self.sizes)

    @property
    def title(self):
        t = (self.doc.metadata or {}).get("title") or ""
        return t.strip() or os.path.basename(self.path)

    def close(self):
        try:
            self.doc.close()
        except Exception:
            pass

    # ------------------------------------------------------------ rendering
    def render(self, i, scale) -> QImage:
        page = self.doc[i]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), annots=False, alpha=False)
        img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGB888)
        return img.copy()

    def toc(self):
        try:
            return self.doc.get_toc(simple=True)
        except Exception:
            return []

    # ------------------------------------------------------------ text
    def words(self, i):
        w = self._words.get(i)
        if w is None:
            try:
                w = [Word(t) for t in self.doc[i].get_text("words") if t[4].strip()]
            except Exception:
                w = []
            self._words[i] = w
        return w

    def text_in_rects(self, i, rects):
        out, last_line = [], None
        for w in self.words(i):
            cx, cy = (w.x0 + w.x1) / 2, (w.y0 + w.y1) / 2
            for r in rects:
                if r[0] - 1 <= cx <= r[2] + 1 and r[1] - 1 <= cy <= r[3] + 1:
                    key = (w.block, w.line)
                    if last_line is not None and key != last_line and out:
                        out.append("\n" if key[0] != last_line[0] else " ")
                    elif out:
                        out.append(" ")
                    out.append(w.text)
                    last_line = key
                    break
        txt = "".join(out)
        return " ".join(txt.replace("-\n", "").split()) if txt else ""

    def line_rects(self, i, a, b):
        """Rectangles (one per text line) covering words a..b of page i."""
        words = self.words(i)
        a, b = sorted((a, b))
        lines, order = {}, []
        for w in words[a:b + 1]:
            key = (w.block, w.line)
            if key not in lines:
                lines[key] = [w.x0, w.y0, w.x1, w.y1]
                order.append(key)
            else:
                r = lines[key]
                r[0], r[1], r[2], r[3] = min(r[0], w.x0), min(r[1], w.y0), max(r[2], w.x1), max(r[3], w.y1)
        return [tuple(lines[k]) for k in order]

    def find_text(self, i, text):
        """Locate a passage on page i, tolerant to line breaks, hyphenation and punctuation.
        Returns (line_rects, matched_text) or None."""
        target = re.sub(r"\W+", "", text.lower())
        if not target:
            return None
        stream, owner = [], []
        words = self.words(i)
        for k, w in enumerate(words):
            t = re.sub(r"\W+", "", w.text.lower())
            stream.append(t)
            owner.extend([k] * len(t))
        joined = "".join(stream)
        pos = joined.find(target)
        if pos < 0:
            return None
        a, b = owner[pos], owner[pos + len(target) - 1]
        return self.line_rects(i, a, b), " ".join(w.text for w in words[a:b + 1])

    def search(self, i, needle):
        try:
            return [tuple(r) for r in self.doc[i].search_for(needle)]
        except Exception:
            return []

    # ------------------------------------------------------------ annotations
    def annots(self, i):
        a = self._annots.get(i)
        if a is None:
            a = []
            if self.is_pdf:
                try:
                    for an in self.doc[i].annots():
                        kind = an.type[1]
                        if kind not in SUPPORTED:
                            continue
                        a.append(self._parse(i, an, kind))
                except Exception:
                    pass
            self._annots[i] = a
        return a

    def _parse(self, i, an, kind):
        colors = an.colors or {}
        info = an.info or {}
        r = an.rect
        rect = (r.x0, r.y0, r.x1, r.y1)
        quads, ink, fontsize = None, None, None
        width = (an.border or {}).get("width") or 1.5
        if width <= 0:
            width = 1.5
        color = rgb_to_hex(colors.get("stroke") or colors.get("fill"))
        if kind in MARKUP:
            v = an.vertices or []
            quads = []
            for k in range(0, len(v) - 3, 4):
                xs = [p[0] for p in v[k:k + 4]]
                ys = [p[1] for p in v[k:k + 4]]
                quads.append((min(xs), min(ys), max(xs), max(ys)))
            if not quads:
                quads = [rect]
        elif kind == "Ink":
            ink = [[tuple(p) for p in stroke] for stroke in (an.vertices or [])]
            if not colors.get("stroke"):
                color = "#222222"
        elif kind == "FreeText":
            color = self._freetext_color(an) or "#222222"
            fontsize = self._freetext_size(an) or 12
        elif kind == "Text":
            if not colors.get("stroke") and not colors.get("fill"):
                color = "#ffd54f"
        return Ann(page=i, xref=an.xref, kind=kind, rect=rect, quads=quads, ink=ink,
                   color=color, content=info.get("content", "") or "", width=width, fontsize=fontsize)

    def _freetext_color(self, an):
        try:
            da = self.doc.xref_get_key(an.xref, "DA")[1]
            parts = da.replace("(", " ").replace(")", " ").split()
            if "rg" in parts:
                k = parts.index("rg")
                return rgb_to_hex([float(x) for x in parts[k - 3:k]])
            if "g" in parts:
                k = parts.index("g")
                g = float(parts[k - 1])
                return rgb_to_hex([g, g, g])
        except Exception:
            pass
        return None

    def _freetext_size(self, an):
        try:
            da = self.doc.xref_get_key(an.xref, "DA")[1].split()
            if "Tf" in da:
                return float(da[da.index("Tf") - 1]) or 12
        except Exception:
            pass
        return None

    def find_ann(self, i, xref):
        for a in self.annots(i):
            if a.xref == xref:
                return a
        return None

    def all_annots(self):
        out = []
        for i in range(self.page_count):
            out.extend(self.annots(i))
        return out

    def annotated_pages_quick(self):
        """Pages that have annotations, without parsing all page text."""
        res = []
        if not self.is_pdf:
            return res
        for i in range(self.page_count):
            try:
                if self.doc[i].first_annot is not None:
                    res.append(i)
            except Exception:
                pass
        return res

    def ann_text(self, a: Ann):
        if a.kind in MARKUP:
            return self.text_in_rects(a.page, a.quads)
        if a.kind == "FreeText":
            return a.content
        return ""

    def _invalidate(self, i):
        self._annots.pop(i, None)
        self._touched.add(i)

    # -- low level create/delete/update from spec
    def _create(self, spec):
        page = self.doc[spec["page"]]
        kind = spec["kind"]
        col = hex_to_rgb(spec["color"])
        if kind in MARKUP:
            rects = [pymupdf.Rect(q) for q in spec["quads"]]
            fn = {"Highlight": page.add_highlight_annot, "Underline": page.add_underline_annot,
                  "StrikeOut": page.add_strikeout_annot, "Squiggly": page.add_squiggly_annot}[kind]
            a = fn(rects)
            a.set_colors(stroke=col)
        elif kind == "Ink":
            a = page.add_ink_annot(spec["ink"])
            a.set_colors(stroke=col)
            a.set_border(width=spec.get("width", 1.5))
        elif kind == "Text":
            a = page.add_text_annot(spec["point"], spec.get("content", ""), icon="Note")
            a.set_colors(stroke=col)
        elif kind == "FreeText":
            a = page.add_freetext_annot(pymupdf.Rect(spec["rect"]), spec.get("content", ""),
                                        fontsize=spec.get("fontsize", 12), fontname="helv",
                                        text_color=col)
        else:
            raise ValueError(kind)
        a.set_info(content=spec.get("content", ""), title=AUTHOR)
        a.update()
        self._invalidate(spec["page"])
        return a.xref

    def _delete(self, page_i, xref):
        page = self.doc[page_i]
        an = page.load_annot(xref)
        if an is not None:
            page.delete_annot(an)
        self._invalidate(page_i)

    def _update(self, page_i, xref, color=None, content=None):
        page = self.doc[page_i]
        an = page.load_annot(xref)
        if an is None:
            return
        kind = an.type[1]
        if content is not None:
            if content:
                an.set_info(content=content)
            else:  # set_info ignores empty strings
                self.doc.xref_set_key(xref, "Contents", pymupdf.get_pdf_str(""))
                an = page.load_annot(xref)
        if color is not None:
            if kind == "FreeText":
                an.update(text_color=hex_to_rgb(color))
            else:
                an.set_colors(stroke=hex_to_rgb(color))
                an.update()
        else:
            if kind == "FreeText":
                an.update(text_color=hex_to_rgb(self.find_ann(page_i, xref).color))
            else:
                an.update()
        self._invalidate(page_i)

    def spec_of(self, a: Ann):
        s = {"kind": a.kind, "page": a.page, "color": a.color, "content": a.content}
        if a.kind in MARKUP:
            s["quads"] = list(a.quads)
        elif a.kind == "Ink":
            s["ink"] = a.ink
            s["width"] = a.width
        elif a.kind == "Text":
            s["point"] = (a.rect[0], a.rect[3])  # add_text_annot puts the icon above-right of point
        elif a.kind == "FreeText":
            s["rect"] = a.rect
            s["fontsize"] = a.fontsize or 12
        return s

    # -- public, undoable API
    def add(self, spec):
        """Create an annotation; returns its xref."""
        xref = self._create(spec)
        h = {"page": spec["page"], "xref": xref}
        self._handles[(spec["page"], xref)] = h
        self._push({"op": "add", "spec": spec, "h": h})
        self.annotsChanged.emit(spec["page"])
        return xref

    def delete(self, page_i, xref):
        a = self.find_ann(page_i, xref)
        if a is None:
            return
        spec = self.spec_of(a)
        h = self._handle(page_i, xref)
        self._delete(page_i, xref)
        self._push({"op": "del", "spec": spec, "h": h})
        self.annotsChanged.emit(page_i)

    def update(self, page_i, xref, color=None, content=None):
        a = self.find_ann(page_i, xref)
        if a is None:
            return
        old = {"color": a.color if color is not None else None,
               "content": a.content if content is not None else None}
        new = {"color": color, "content": content}
        h = self._handle(page_i, xref)
        self._update(page_i, xref, **new)
        self._push({"op": "edit", "old": old, "new": new, "h": h})
        self.annotsChanged.emit(page_i)

    def _handle(self, page_i, xref):
        h = self._handles.get((page_i, xref))
        if h is None:
            h = {"page": page_i, "xref": xref}
            self._handles[(page_i, xref)] = h
        return h

    def _push(self, op):
        self.undo_stack.append(op)
        if len(self.undo_stack) > 300:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        self._set_dirty(True)
        self.historyChanged.emit()

    def _apply(self, op, reverse):
        h = op["h"]
        kind = op["op"]
        if (kind == "add") == reverse:  # remove
            self._delete(h["page"], h["xref"])
        elif kind in ("add", "del"):     # (re)create
            self._handles.pop((h["page"], h["xref"]), None)
            h["xref"] = self._create(op["spec"])
            self._handles[(h["page"], h["xref"])] = h
        if kind == "edit":
            vals = op["old"] if reverse else op["new"]
            self._update(h["page"], h["xref"], **vals)
        self.annotsChanged.emit(h["page"])
        return h["page"]

    def undo(self):
        if not self.undo_stack:
            return None
        op = self.undo_stack.pop()
        page = self._apply(op, reverse=True)
        self.redo_stack.append(op)
        self._set_dirty(True)
        self.historyChanged.emit()
        return page

    def redo(self):
        if not self.redo_stack:
            return None
        op = self.redo_stack.pop()
        page = self._apply(op, reverse=False)
        self.undo_stack.append(op)
        self._set_dirty(True)
        self.historyChanged.emit()
        return page

    # ------------------------------------------------------------ saving
    def _set_dirty(self, d):
        if d != self.dirty:
            self.dirty = d
            self.dirtyChanged.emit(d)

    def _backup_once(self):
        """Keep a copy of the untouched original the first time we ever modify a file."""
        name = os.path.splitext(os.path.basename(self.path))[0]
        dst = os.path.join(storage.BACKUP_DIR, f"{name}.{storage.path_key(self.path)[:8]}.original.pdf")
        if not os.path.exists(dst):
            try:
                os.makedirs(storage.BACKUP_DIR, exist_ok=True)
                shutil.copy2(self.path, dst)
            except OSError:
                pass

    def save(self, path=None):
        """Save annotations into the PDF. Raises on failure."""
        if not self.is_pdf:
            return
        if path and os.path.abspath(path) != self.path:
            self.doc.save(path, garbage=0, deflate=True)
            self._reopen(os.path.abspath(path))
            self._set_dirty(False)
            return
        self._backup_once()
        expected = self._snapshot()
        incr = False
        try:
            if self.doc.can_save_incrementally():
                self.doc.saveIncr()
                incr = True
        except Exception:
            incr = False
        if incr:
            # MuPDF can drop earlier incremental updates on a later saveIncr of the
            # same open document, so always reload the file after saving.
            self._reopen(self.path)
        else:
            self._full_save()
        missing = self._missing(expected)
        if missing:
            for key, spec in missing:
                self._recreate(key, spec)
            self._full_save()
            if self._missing(expected):
                raise RuntimeError("some annotations could not be written to the file")
        self._set_dirty(False)

    def _snapshot(self):
        """Specs of all annotations on pages changed this session, keyed by (page, xref)."""
        snap = {}
        for i in sorted(self._touched):
            for a in self.annots(i):
                snap[(i, a.xref)] = self.spec_of(a)
        return snap

    def _missing(self, expected):
        out = []
        cache = {}
        for (i, xref), spec in expected.items():
            if i not in cache:
                cache[i] = {a.xref for a in self.annots(i)}
            if xref not in cache[i]:
                out.append(((i, xref), spec))
        return out

    def _recreate(self, key, spec):
        new = self._create(spec)
        h = self._handles.pop(key, None)
        if h is not None:
            h["xref"] = new
            self._handles[(key[0], new)] = h

    def _full_save(self):
        tmp = self.path + ".margin-tmp"
        self.doc.save(tmp, garbage=0, deflate=True, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        self.doc.close()
        os.replace(tmp, self.path)
        self._reopen(self.path)

    def _reopen(self, path):
        try:
            self.doc.close()
        except Exception:
            pass
        self.path = path
        self.doc = pymupdf.open(path)
        if self.doc.needs_pass and self.password:
            self.doc.authenticate(self.password)
        self._words, self._annots = {}, {}
