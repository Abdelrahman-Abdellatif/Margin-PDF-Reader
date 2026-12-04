"""Tiny local IPC with the running Margin window.

Newline-delimited JSON over a per-user Unix socket. Used for single-instance
("open this file in the existing window") and by the MCP server, so edits made
by an AI land in the open document (undoable, no conflicting saves).
"""
import json
import os
import socket


def socket_path():
    name = f"margin-{os.getuid()}.sock"
    base = os.environ.get("XDG_RUNTIME_DIR")
    if not base or not os.path.isdir(base) or len(os.path.join(base, name)) > 100:  # unix socket path limit
        base = "/tmp"
    return os.path.join(base, name)


def send(cmd: dict, timeout: float = 5.0):
    """Send a command to the running app. Returns its reply (dict) or None if Margin isn't running."""
    path = socket_path()
    if not os.path.exists(path):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(path)
        s.sendall((json.dumps(cmd) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode() or "null")
    except (OSError, ValueError):
        return None
    finally:
        s.close()
