"""네트워크 플레이어 (PC) 시작점.

    python main.py [파일 또는 폴더 ...]

이미 창이 떠 있으면 (설정에서 '창 하나만'이 켜져 있을 때) 그 창으로 파일을 넘기고 끝난다.
"""
from __future__ import annotations

import os
import sys


def _setup_dll_path():
    """libmpv-2.dll 을 exe 옆(또는 PyInstaller 압축 폴더)에서 찾게 한다."""
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.dirname(sys.executable))
        if hasattr(sys, "_MEIPASS"):
            dirs.append(sys._MEIPASS)
    here = os.path.dirname(os.path.abspath(__file__))
    dirs += [here, os.path.join(here, "lib")]
    for d in dirs:
        if os.path.isdir(d):
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                try:
                    os.add_dll_directory(d)
                except OSError:
                    pass


def _selftest(out_path: str) -> int:
    """빌드 확인용: exe 안에서 libmpv 를 불러와 버전을 파일에 쓴다."""
    try:
        import mpv
        p = mpv.MPV(vo="null", ao="null", config=False, terminal=False)
        ver = p.mpv_version
        p.terminate()
        from networkplayer import core
        msg = f"ok {core.APP_VERSION} {ver}"
        code = 0
    except Exception as ex:  # noqa: BLE001
        msg, code = f"fail {ex!r}", 1
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(msg)
    return code


def main() -> int:
    _setup_dll_path()
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        return _selftest(sys.argv[2])
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication, QMessageBox

    from networkplayer import core
    from networkplayer.style import apply_theme

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(core.APP_NAME)
    app.setApplicationDisplayName(core.APP_TITLE)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("toy.networkplayer.pc")
        except Exception:
            pass

    args = [os.path.abspath(a) for a in sys.argv[1:] if not a.startswith("-")]
    settings = core.Settings()
    server_name = f"{core.APP_NAME}-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"

    if settings["single_instance"]:
        sock = QLocalSocket()
        sock.connectToServer(server_name)
        if sock.waitForConnected(300):
            sock.write(("\n".join(args) or "::show").encode("utf-8"))
            sock.flush()
            sock.waitForBytesWritten(1000)
            sock.disconnectFromServer()
            return 0

    apply_theme(app)
    try:
        import mpv  # noqa: F401  (libmpv-2.dll 이 없으면 여기서 알 수 있다)
    except OSError as ex:
        QMessageBox.critical(None, core.APP_TITLE, f"재생 엔진(libmpv-2.dll)을 찾지 못했어요.\n\n{ex}")
        return 1

    from networkplayer.mainwindow import MainWindow
    win = MainWindow()
    win.show()

    server = QLocalServer()
    QLocalServer.removeServer(server_name)
    server.listen(server_name)

    def on_conn():
        conn = server.nextPendingConnection()
        if conn is None:
            return

        def read():
            data = bytes(conn.readAll()).decode("utf-8", "replace")
            paths = [p for p in data.split("\n") if p and p != "::show"]
            if paths:
                win.open_paths(paths)
            win.bring_to_front()
        conn.readyRead.connect(read)
    server.newConnection.connect(on_conn)

    if args:
        win.open_paths(args)
    code = app.exec()
    server.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
