"""Small persistent state: recent files, last page per file, preferences, per-PDF notes."""
import hashlib
import json
import os

DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "margin")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
NOTES_DIR = os.path.join(DATA_DIR, "notes")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")

DEFAULTS = {
    "theme": "paper",
    "color": "#ffd54f",
    "sidebar": True,
    "sidebar_tab": 0,
    "recent": [],
    "files": {},
    "geometry": None,
    "study_seconds_total": 0,
    "toc_depth": 2,
    "restore_session": True,
    "autosave": True,
    "session": [],
    "session_current": 0,
}


def _ensure():
    for d in (DATA_DIR, NOTES_DIR, BACKUP_DIR):
        os.makedirs(d, exist_ok=True)


def path_key(path: str) -> str:
    return hashlib.sha1(os.path.abspath(path).encode()).hexdigest()[:16]


class State:
    def __init__(self):
        _ensure()
        self.data = dict(DEFAULTS)
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                self.data.update(json.load(f))
        except (OSError, ValueError):
            pass

    def __getitem__(self, k):
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v

    def save(self):
        tmp = STATE_FILE + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1)
            os.replace(tmp, STATE_FILE)
        except OSError:
            pass

    # recent files ---------------------------------------------------------
    def add_recent(self, path):
        path = os.path.abspath(path)
        rec = [p for p in self.data.get("recent", []) if p != path]
        rec.insert(0, path)
        self.data["recent"] = rec[:15]

    def recent(self):
        return [p for p in self.data.get("recent", []) if os.path.exists(p)]

    # per file -------------------------------------------------------------
    def file_info(self, path):
        return self.data.setdefault("files", {}).get(path_key(path), {})

    def set_file_info(self, path, **kw):
        files = self.data.setdefault("files", {})
        info = files.setdefault(path_key(path), {})
        info.update(kw)
        info["path"] = os.path.abspath(path)


def notes_path(pdf_path):
    return os.path.join(NOTES_DIR, path_key(pdf_path) + ".md")


def load_notes(pdf_path):
    try:
        with open(notes_path(pdf_path), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def save_notes(pdf_path, text):
    _ensure()
    p = notes_path(pdf_path)
    if not text.strip():
        if os.path.exists(p):
            os.remove(p)
        return
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
