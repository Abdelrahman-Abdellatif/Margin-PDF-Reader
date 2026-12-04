"""Margin MCP server - lets AI assistants read your PDFs and study notes, and add highlights/notes.

Run:  margin-mcp            (stdio transport, for Claude Code / Claude Desktop / any MCP client)

Reading works straight from the files. Writing goes through the running Margin window when the
document is open there (so it shows up live and can be undone); otherwise the PDF is updated directly.
"""
import os
import re
import subprocess
import sys

import pymupdf
from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

from . import __version__, ipc, outline, storage
from .pdfdoc import PdfDoc

COLORS = {"yellow": "#ffd54f", "green": "#9ee09e", "blue": "#8ecbff", "pink": "#ff9ec4",
          "orange": "#ffb26b", "purple": "#c9a7f5"}
COLOR_NAMES = {v: k for k, v in COLORS.items()}
MAX_CHARS = 60000

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

mcp = MCPServer(
    name="margin",
    title="Margin PDF Reader",
    version=__version__,
    instructions=(
        "Tools for the user's PDF library in the Margin reader. Documents can be named by absolute path "
        "or by part of the file name of a recently opened file (see list_documents). Pages are 1-based. "
        "Prefer get_outline + read_section over reading whole books. Highlights and sticky notes are "
        "written into the PDF; the per-document notebook is plain Markdown kept by Margin."
    ),
)

_docs = {}


# ---------------------------------------------------------------------------- helpers
def _known_paths():
    st = storage.State()
    seen, out = set(), []
    status = ipc.send({"cmd": "status"}, timeout=1) or {}
    for p in [o["path"] for o in status.get("open", [])] + list(st["session"] or []) + st.recent():
        if p not in seen and os.path.exists(p):
            seen.add(p)
            out.append(p)
    return out


def resolve(path: str) -> str:
    p = os.path.abspath(os.path.expanduser(path))
    if os.path.isfile(p):
        return p
    q = path.lower().strip()
    hits = [k for k in _known_paths() if q in os.path.basename(k).lower()]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"No document matches {path!r}. Use list_documents or give an absolute path.")
    names = "\n".join(" - " + h for h in hits[:10])
    raise ValueError(f"{path!r} matches several documents, please be more specific:\n{names}")


def load(path: str) -> PdfDoc:
    """Open (and cache) a document read-only-ish; reopened when the file changed on disk."""
    p = resolve(path)
    mtime = os.path.getmtime(p)
    cached = _docs.get(p)
    if cached and cached[0] == mtime:
        return cached[1]
    if cached:
        cached[1].close()
    d = PdfDoc(p)
    _docs[p] = (mtime, d)
    return d


def _check_page(d, page):
    if not 1 <= page <= d.page_count:
        raise ValueError(f"page must be between 1 and {d.page_count}")
    return page - 1


def structure(d: PdfDoc):
    emb = outline.embedded(d.doc)
    if emb:
        return emb, "the PDF's bookmarks"
    cached = outline.load_cached(d.path, d.page_count)
    if cached is None:
        det = outline.HeadingDetector(d)
        entries = det.run()
        outline.save_cached(d.path, d.page_count, entries, det.source)
        cached = (entries, det.source)
    src = {"contents": "the book's printed Contents page", "headings": "headings detected in the text"}
    return cached[0], src.get(cached[1], cached[1])


def _page_text(d, i):
    return d.doc[i].get_text("text", sort=False).strip()


def _write_spec(d: PdfDoc, spec: dict) -> str:
    """Add an annotation via the running app if it has the file open, else write the file."""
    reply = ipc.send({"cmd": "add_annotation", "path": d.path, "spec": spec})
    if reply and reply.get("handled"):
        saved = "saved automatically" if reply.get("autosave") else "not saved yet (autosave is off in Margin)"
        return f"added in the open Margin window ({saved})"
    d.add(spec)
    d.save()
    _docs.pop(d.path, None)
    return "saved into the PDF"


# ---------------------------------------------------------------------------- tools: reading
@mcp.tool(annotations=READ)
def list_documents() -> str:
    """List documents the user has open in Margin or opened recently, with page counts and reading position."""
    st = storage.State()
    status = ipc.send({"cmd": "status"}, timeout=1)
    open_now = {o["path"]: o for o in (status or {}).get("open", [])}
    lines = []
    for p in _known_paths()[:30]:
        info = st.file_info(p)
        tag = " [open in Margin]" if p in open_now else ""
        page = open_now.get(p, {}).get("page") or (info.get("page", 0) + 1)
        lines.append(f"- {os.path.basename(p)}{tag}\n  path: {p}\n  last read: page {page}")
    if not lines:
        return "No documents yet. Pass an absolute path to any PDF."
    head = "Margin is running." if status is not None else "Margin is not running."
    return head + "\n" + "\n".join(lines)


@mcp.tool(annotations=READ)
def get_document_info(document: str) -> str:
    """Title, author, page count, structure source and annotation count of a document."""
    d = load(document)
    md = d.doc.metadata or {}
    entries, src = structure(d)
    n_ann = len(d.all_annots()) if d.is_pdf else 0
    info = storage.State().file_info(d.path)
    return (f"title: {d.title}\nauthor: {md.get('author') or '-'}\npath: {d.path}\npages: {d.page_count}\n"
            f"outline: {len(entries)} entries (from {src})\nannotations: {n_ann}\n"
            f"last read page: {info.get('page', 0) + 1}")


@mcp.tool(annotations=READ)
def get_outline(document: str, max_level: int = 2) -> str:
    """The document's chapter/section structure with page numbers. max_level 1 = chapters only."""
    d = load(document)
    entries, src = structure(d)
    rows = [e for e in entries if e["level"] <= max_level]
    if not rows:
        return "No structure found (the PDF may be scanned images without text)."
    out = [f"Outline of {d.title} (from {src}):"]
    for e in rows:
        out.append(f"{'  ' * (e['level'] - 1)}- {e['title']}  (p. {e['page'] + 1})")
    hidden = len(entries) - len(rows)
    if hidden:
        out.append(f"({hidden} deeper entries hidden; raise max_level to see them)")
    return "\n".join(out)


@mcp.tool(annotations=READ)
def read_pages(document: str, start_page: int, end_page: int = 0) -> str:
    """Text of pages start_page..end_page (1-based, inclusive; end_page 0 = just one page). Max ~60k characters."""
    d = load(document)
    a = _check_page(d, start_page)
    b = _check_page(d, end_page) if end_page else a
    if b < a:
        a, b = b, a
    out, total = [], 0
    for i in range(a, b + 1):
        t = _page_text(d, i)
        block = f"--- page {i + 1} ---\n{t}"
        if total + len(block) > MAX_CHARS:
            out.append(f"--- stopped before page {i + 1}: output limit reached; continue from there ---")
            break
        out.append(block)
        total += len(block)
    return "\n\n".join(out)


@mcp.tool(annotations=READ)
def read_section(document: str, section: str) -> str:
    """Text of one chapter/section, found by (part of) its title in the outline, e.g. "Anchors" or "Chapter 3"."""
    d = load(document)
    entries, _ = structure(d)
    if not entries:
        raise ValueError("This document has no detectable structure; use read_pages instead.")
    q = outline.norm(section)
    qc = outline.core(section)
    kk = outline.kwkey(section)
    best = None
    for k, e in enumerate(entries):
        t, tc = outline.norm(e["title"]), outline.core(e["title"])
        score = 0
        if kk and outline.kwkey(e["title"]) == kk:
            score = 4
        elif t == q or (qc and tc == qc):
            score = 3
        elif qc and qc in tc:
            score = 2
        elif q and q in t:
            score = 1
        if score and (best is None or score > best[0]):
            best = (score, k)
    if best is None:
        raise ValueError(f"No section matching {section!r}. Call get_outline to see the titles.")
    k = best[1]
    e = entries[k]
    end = next((x for x in entries[k + 1:] if x["level"] <= e["level"]), None)
    a = e["page"]
    b = end["page"] if end else d.page_count - 1
    parts, total = [], 0
    for i in range(a, b + 1):
        t = d.doc[i]
        clip = None
        if i == a and e.get("y"):
            clip = (0, max(0, e["y"] - 2), 1e5, 1e5)
        if end and i == end["page"]:
            if not end.get("y"):
                break
            top = clip[1] if clip else 0
            clip = (0, top, 1e5, end["y"] - 1)
        txt = (t.get_text("text", clip=clip) if clip else t.get_text("text")).strip()
        block = f"--- page {i + 1} ---\n{txt}"
        if total + len(block) > MAX_CHARS:
            parts.append(f"--- section continues; read_pages from page {i + 1} for the rest ---")
            break
        parts.append(block)
        total += len(block)
    return f"# {e['title']}  (pages {a + 1}-{b + 1})\n\n" + "\n\n".join(parts)


@mcp.tool(annotations=READ)
def search_document(document: str, query: str, max_results: int = 30) -> str:
    """Find a word or phrase; returns page numbers with a snippet of surrounding text."""
    d = load(document)
    out, ql = [], query.lower()
    for i in range(d.page_count):
        if not d.search(i, query):
            continue
        text = " ".join(_page_text(d, i).split())
        pos = text.lower().find(ql)
        snip = text[max(0, pos - 90): pos + len(query) + 90] if pos >= 0 else text[:180]
        out.append(f"p. {i + 1}: …{snip}…")
        if len(out) >= max_results:
            out.append("(more results not shown)")
            break
    return "\n".join(out) if out else f"No matches for {query!r}."


@mcp.tool(annotations=READ)
def list_annotations(document: str) -> str:
    """All highlights, underlines, sticky notes, text boxes and drawings in the document, with the
    highlighted text and the user's notes."""
    d = load(document)
    if not d.is_pdf:
        return "Only PDFs carry annotations."
    rows = []
    for i in d.annotated_pages_quick():
        for a in d.annots(i):
            color = COLOR_NAMES.get(a.color.lower(), a.color)
            text = d.ann_text(a)
            line = f"- p. {i + 1} · {a.kind} ({color})"
            if text:
                line += f": “{text}”"
            if a.content and a.kind != "FreeText":
                line += f"\n  note: {a.content}"
            rows.append(line)
    return "\n".join(rows) if rows else "No annotations yet."


@mcp.tool(annotations=READ)
def read_notebook(document: str) -> str:
    """The user's Markdown notebook for this document (Margin's Notes tab)."""
    p = resolve(document)
    return storage.load_notes(p) or "(the notebook is empty)"


@mcp.tool(annotations=READ)
def get_reading_position() -> str:
    """Which document and page the user is reading right now (if Margin is open)."""
    status = ipc.send({"cmd": "status"}, timeout=1)
    if status is None:
        st = storage.State()
        rec = st.recent()
        if not rec:
            return "Margin is not running and nothing was read yet."
        info = st.file_info(rec[0])
        return f"Margin is not running. Last document: {rec[0]} (page {info.get('page', 0) + 1})."
    cur = status.get("current")
    if not cur:
        return "Margin is open but no document is showing."
    o = next(o for o in status["open"] if o["path"] == cur)
    return f"Reading {cur}, page {o['page']} of {o['pages']}."


# ---------------------------------------------------------------------------- tools: writing
@mcp.tool(annotations=WRITE)
def add_highlight(document: str, text: str, page: int = 0, color: str = "yellow", note: str = "",
                  style: str = "highlight") -> str:
    """Highlight a passage. `text` must be copied from the document (line breaks/hyphens don't matter).
    page 0 = search the whole document. color: yellow, green, blue, pink, orange, purple.
    style: highlight, underline or strikeout. `note` attaches a comment to it."""
    d = load(document)
    if not d.is_pdf:
        raise ValueError("Annotations need a PDF file.")
    kind = {"highlight": "Highlight", "underline": "Underline", "strikeout": "StrikeOut",
            "strike": "StrikeOut"}.get(style.lower())
    if not kind:
        raise ValueError("style must be highlight, underline or strikeout")
    col = COLORS.get(color.lower(), color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else None)
    if not col:
        raise ValueError("color must be one of: " + ", ".join(COLORS))
    pages = [_check_page(d, page)] if page else range(d.page_count)
    for i in pages:
        found = d.find_text(i, text)
        if found:
            rects, matched = found
            how = _write_spec(d, {"kind": kind, "page": i, "quads": rects, "color": col, "content": note})
            return f"Highlighted on page {i + 1}: “{matched[:200]}” — {how}."
    raise ValueError("Couldn't find that text" + (f" on page {page}" if page else "") +
                     ". Copy the exact words from read_pages output.")


@mcp.tool(annotations=WRITE)
def add_sticky_note(document: str, page: int, text: str, color: str = "yellow") -> str:
    """Put a sticky note in the right margin of a page."""
    d = load(document)
    if not d.is_pdf:
        raise ValueError("Annotations need a PDF file.")
    i = _check_page(d, page)
    col = COLORS.get(color.lower(), COLORS["yellow"])
    w = d.doc[i].rect.width
    stacked = len([a for a in d.annots(i) if a.kind == "Text"])
    pt = pymupdf.Point(w - 30, 40 + 22 * stacked) * d.derot[i]  # right margin, below earlier notes
    how = _write_spec(d, {"kind": "Text", "page": i, "point": (pt.x, pt.y), "color": col, "content": text})
    return f"Sticky note added on page {page} — {how}."


@mcp.tool(annotations=WRITE)
def append_to_notebook(document: str, text: str) -> str:
    """Append Markdown to the user's notebook for this document (summaries, flashcards, questions...)."""
    p = resolve(document)
    if not text.endswith("\n"):
        text += "\n"
    reply = ipc.send({"cmd": "append_notes", "path": p, "text": text})
    if reply and reply.get("handled"):
        return "Added to the notebook (it's open in Margin's Notes tab)."
    old = storage.load_notes(p)
    sep = "" if not old or old.endswith("\n\n") else ("\n" if old.endswith("\n") else "\n\n")
    storage.save_notes(p, old + sep + text)
    return "Added to the notebook."


@mcp.tool(annotations=WRITE)
def open_in_margin(document: str, page: int = 0) -> str:
    """Show a document (optionally at a page) in the Margin window, starting Margin if needed."""
    p = resolve(document)
    reply = ipc.send({"cmd": "open", "paths": [p], "page": page or None})
    if reply is not None:
        return f"Opened {os.path.basename(p)}" + (f" at page {page}" if page else "") + " in Margin."
    args = [sys.executable, "-m", "margin", p] + ([f"--page={page}"] if page else [])
    subprocess.Popen(args, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return f"Started Margin with {os.path.basename(p)}."


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
