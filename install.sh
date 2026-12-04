#!/usr/bin/env bash
# Margin installer: creates a private Python environment in this folder, adds Margin to your
# app menu and "Open with", and links the `margin` and `margin-mcp` commands into ~/.local/bin.
#
#   ./install.sh              install / update
#   ./install.sh --uninstall  remove the menu entry and commands (your notes and PDFs are kept)
set -euo pipefail
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APPS="$HOME/.local/share/applications"
BIN="$HOME/.local/bin"

if [[ "${1:-}" == "--uninstall" ]]; then
    rm -f "$APPS/margin.desktop" "$BIN/margin" "$BIN/margin-mcp"
    update-desktop-database "$APPS" 2>/dev/null || true
    echo "Margin removed from the menu. Delete $DIR to remove the program itself."
    echo "Your notes and settings are in ~/.local/share/margin (kept)."
    exit 0
fi

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null; then
    echo "Python 3 is required:  sudo apt install python3 python3-venv"; exit 1
fi
if ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "Margin needs Python 3.10 or newer (found $("$PY" --version))."; exit 1
fi
if ! "$PY" -c 'import venv, ensurepip' 2>/dev/null; then
    echo "Python's venv module is missing. Install it with:"
    echo "    sudo apt install python3-venv"
    exit 1
fi
if command -v dpkg >/dev/null && ! dpkg -s libxcb-cursor0 >/dev/null 2>&1; then
    echo "Note: on X11 desktops Qt needs libxcb-cursor0. If Margin doesn't start, run:"
    echo "    sudo apt install libxcb-cursor0"
fi

echo "Setting up Margin in $DIR/.venv ..."
[[ -d "$DIR/.venv" ]] || "$PY" -m venv "$DIR/.venv"
if ! out=$("$DIR/.venv/bin/python" -m pip install -q --upgrade pip 2>&1 &&
           "$DIR/.venv/bin/python" -m pip install -q -e "$DIR[mcp]" 2>&1); then
    echo "$out"; echo "Installing the Python packages failed (see above)."; exit 1
fi

mkdir -p "$BIN" "$APPS"
ln -sf "$DIR/margin.sh" "$BIN/margin"
ln -sf "$DIR/.venv/bin/margin-mcp" "$BIN/margin-mcp"
cat > "$APPS/margin.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Margin
GenericName=PDF Reader
Comment=Read, highlight and take notes on PDFs
Exec=$DIR/margin.sh %F
Icon=$DIR/assets/margin.svg
Terminal=false
Categories=Office;Viewer;Education;
MimeType=application/pdf;application/epub+zip;application/oxps;application/vnd.ms-xpsdocument;
StartupWMClass=margin
Keywords=pdf;reader;highlight;notes;study;
DESK
update-desktop-database "$APPS" 2>/dev/null || true

echo
echo "Done! Open 'Margin' from your apps, or run:  margin file.pdf"
echo
echo "Make it your default PDF app:"
echo "    xdg-mime default margin.desktop application/pdf"
echo
echo "Use it with AI (MCP), e.g. Claude Code:"
echo "    claude mcp add margin -- $DIR/.venv/bin/margin-mcp"
case ":$PATH:" in *":$BIN:"*) ;; *) echo; echo "(Add $BIN to your PATH to use the 'margin' command.)";; esac
