<div align="center">

<img src="assets/margin.svg" width="88" alt="Margin icon">

# Margin

**A calm PDF reader for studying on Linux.**
Highlight, take notes, find your way through long books, and let your AI assistant study with you.

<img src="docs/screenshots/reading.png" alt="Margin with highlights and the book's structure in the sidebar" width="860">

</div>

## Why

Linux has good PDF *viewers*, but studying from PDFs (highlighting quickly, writing notes,
jumping between chapters, picking up where you stopped) never felt as smooth as on other
platforms. Margin is built for exactly that, and stays out of your way while you read.

## Features

- **Highlight in one move.** Select text and a small bar appears: pick a color, underline,
  strike out, add a note, copy, or send the quote to your notebook. Or press `H` and just drag.
- **Notes everywhere.** Sticky notes, text boxes, a pen for drawing, and a Markdown notebook for
  each document that saves itself.
- **Stored in the PDF.** Highlights and notes are standard PDF annotations, so other readers see them
  too. Changes save automatically (or on `Ctrl+S` if you prefer), and Margin keeps an untouched
  copy of every file the first time it changes.
- **A smart table of contents.** Margin uses the PDF's bookmarks when it has them. When it doesn't,
  it reads the book's printed *Contents* page and finds where each chapter really starts, falling
  back to the headings in the text. You get Part › Chapter › Section, a detail switch, search, and
  a "you are here" marker as you scroll.
- **All your highlights in one list.** Filter by color, jump to any of them, export everything to Markdown.
- **Pick up where you left off.** Optionally reopens your last files at the exact page.
- **Easy on the eyes.** Paper, Sepia and Night themes (`D`), focus mode (`F11`), a Pomodoro timer
  and a study-time counter.
- **Works with AI.** A built-in [MCP](https://modelcontextprotocol.io) server lets Claude and other
  assistants read your books, follow their structure, and add highlights and notes for you.

<table>
<tr>
<td><img src="docs/screenshots/night.png" alt="Night theme with the highlights list"></td>
<td><img src="docs/screenshots/sepia-notes.png" alt="Sepia theme, notebook and the selection bar"></td>
</tr>
</table>

## Install

Works on Ubuntu 22.04, 24.04, 26.04 and other modern Linux distributions (Python 3.10 or newer).

```bash
git clone https://github.com/Abdelrahman-Abdellatif/Margin-PDF-Reader.git
cd Margin-PDF-Reader
./install.sh
```

The installer creates a private Python environment inside the folder, adds **Margin** to your app
menu and the *Open with* list, and installs the `margin` and `margin-mcp` commands.
If it asks for them: `sudo apt install python3-venv libxcb-cursor0`.

Make Margin your default PDF app:

```bash
xdg-mime default margin.desktop application/pdf
```

Uninstall with `./install.sh --uninstall`. Your notes and settings in `~/.local/share/margin` are kept.

## Using Margin

| Key | Action | Key | Action |
|---|---|---|---|
| `V` | Select & read | `Ctrl+F` | Find in document |
| `H` | Highlighter | `Ctrl+Z` / `Ctrl+Shift+Z` | Undo / redo |
| `U` / `S` | Underline / strike out | `Ctrl` + wheel, `Ctrl +/-` | Zoom |
| `N` | Sticky note | `Ctrl+0` | Fit width |
| `T` | Text box | `Ctrl+G` | Go to page |
| `P` / `E` | Pen / eraser | `Alt+1…6` | Pick a color |
| `D` | Next theme | `F11` | Focus mode |
| `Ctrl+B` | Sidebar | `Esc` | Back to select |

- **Click a highlight** to change its color, add a note, copy it or delete it. Hover over it to read the note.
- **Settings** (the sliders icon, top right): *reopen my last files at the same page* and *save changes
  automatically*. With autosave off, Margin reminds you to save before closing a document or the app.
- Opening another PDF while Margin runs adds it as a new tab.

## Use it with AI (MCP)

Margin ships an MCP server, so an AI assistant can work with your study library:

| Tool | What it does |
|---|---|
| `list_documents`, `get_reading_position` | What you have open or read recently, and where you are |
| `get_outline`, `read_section`, `read_pages` | Follow the book's structure and read a chapter or pages |
| `search_document`, `get_document_info` | Find passages, basic facts |
| `list_annotations`, `read_notebook` | Your highlights, notes and notebook |
| `add_highlight`, `add_sticky_note`, `append_to_notebook` | Mark passages and write notes for you |
| `open_in_margin` | Show a document at a page |

When the document is open in Margin, edits from the AI appear live in the window (and `Ctrl+Z` undoes them).
Otherwise the PDF is updated directly. Documents can be named by path or by part of their file name.

**Claude Code**

```bash
claude mcp add margin -- ~/Margin-PDF-Reader/.venv/bin/margin-mcp
```

**Claude Desktop and other MCP clients**

```json
{
  "mcpServers": {
    "margin": { "command": "/home/YOU/Margin-PDF-Reader/.venv/bin/margin-mcp" }
  }
}
```

Then ask things like *"Summarize chapter 11 of Thinking, Fast and Slow into my notebook"* or
*"Highlight the definition of spaced repetition in green."*

## Where your data lives

| What | Where |
|---|---|
| Highlights, notes, drawings | inside the PDF itself |
| Notebooks (one per document) | `~/.local/share/margin/notes/` |
| Original copies (before the first change) | `~/.local/share/margin/backups/` |
| Settings, recent files, last pages | `~/.local/share/margin/state.json` |

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m margin examples/demo.pdf    # run from source
.venv/bin/python -m pytest                      # tests
.venv/bin/ruff check .                          # lint
.venv/bin/python scripts/screenshots.py         # regenerate the screenshots
```

Code map: `margin/pdfdoc.py` (document, annotations, saving), `viewer.py` (page view and tools),
`outline.py` (structure detection), `contents.py` / `sidebar.py` (sidebar), `mainwindow.py`,
`mcp_server.py`, `ipc.py` (talking to the running window).

## License

[AGPL-3.0-or-later](LICENSE). Margin is built on [PyMuPDF](https://pymupdf.readthedocs.io/) (AGPL-3.0)
and [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) (GPL-3.0).
