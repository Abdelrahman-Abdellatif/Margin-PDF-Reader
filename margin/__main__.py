"""Entry point. Single instance: opening another file sends it to the running window as a new tab."""
import json
import os
import sys

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtNetwork import QLocalServer
from PyQt6.QtWidgets import QApplication

from . import ipc


def _args(argv):
    paths, page = [], None
    for a in argv[1:]:
        if a.startswith("--page="):
            try:
                page = int(a.split("=", 1)[1])
            except ValueError:
                pass
        elif not a.startswith("-"):
            paths.append(os.path.abspath(a))
    return paths, page


def main():
    paths, page = _args(sys.argv)
    if "--new-window" not in sys.argv:
        reply = ipc.send({"cmd": "open", "paths": paths, "page": page}, timeout=2)
        if reply is not None:
            return 0

    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Margin")
    app.setDesktopFileName("margin")

    from .mainwindow import MainWindow
    win = MainWindow()

    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    QLocalServer.removeServer(ipc.socket_path())
    if not server.listen(ipc.socket_path()):
        print("Margin: could not open the local command socket:", server.errorString(), file=sys.stderr)

    def on_conn():
        sock = server.nextPendingConnection()
        buf = bytearray()

        def read():
            buf.extend(bytes(sock.readAll()))
            while b"\n" in buf:
                line, _, rest = bytes(buf).partition(b"\n")
                buf[:] = rest
                try:
                    reply = win.handle_command(json.loads(line.decode()))
                except Exception as e:  # never let a bad request crash the app
                    reply = {"ok": False, "error": str(e)}
                sock.write((json.dumps(reply) + "\n").encode())
                sock.flush()
        sock.readyRead.connect(read)
        sock.disconnected.connect(sock.deleteLater)
    server.newConnection.connect(on_conn)

    win.show()

    def startup():  # after the window is on screen, so a slow disk never makes it look frozen
        win.restore_session()
        for p in paths:
            win.open_path(p, page=page)
    QTimer.singleShot(0, startup)
    code = app.exec()
    server.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
