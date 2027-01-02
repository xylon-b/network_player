"""메인 창: 탐색 화면과 재생 화면을 오간다."""
from __future__ import annotations

import os

from PySide6.QtCore import QByteArray, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMenu, QStackedWidget

from . import core
from .browser import RECENT, BrowserWidget
from .dialogs import NetworkDialog, SettingsDialog, ShortcutsDialog
from .player import PlayerWidget
from .style import app_icon
from .sharedlikes import SharedLikes
from .thumbs import ThumbnailService

MEDIA_FILTER = ("영상/사진 (" + " ".join(f"*.{e}" for e in sorted(core.VIDEO_EXT | core.IMAGE_EXT | core.AUDIO_EXT))
                + ");;모든 파일 (*)")


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(core.APP_TITLE)
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.settings = core.Settings()
        self.history = core.History()
        self.favorites = core.Favorites()
        self.vsettings = core.VideoSettings()
        self.thumbs = ThumbnailService(self)
        self.shared = SharedLikes(self.favorites, self.settings, self)

        self.stack = QStackedWidget()
        self.browser = BrowserWidget(self.settings, self.history, self.favorites, self.thumbs)
        self.player = PlayerWidget(self.settings, self.history, self.favorites, self.vsettings)
        self.stack.addWidget(self.browser)
        self.stack.addWidget(self.player)
        self.setCentralWidget(self.stack)

        self.browser.shared = self.shared
        self.shared.changed.connect(self._on_shared_likes)
        self.browser.play_requested.connect(self.play)
        self.browser.add_network_requested.connect(self.add_network)
        self.browser.settings_requested.connect(self.show_settings_menu)
        self.browser.open_file_requested.connect(self.open_file_dialog)
        self.player.back_requested.connect(self.show_browser)
        self.player.fullscreen_toggled.connect(self.toggle_fullscreen)
        self.player.title_changed.connect(lambda name: self.setWindowTitle(f"{name} - {core.APP_TITLE}"))

        sc = QShortcut(QKeySequence("Ctrl+O"), self)
        sc.activated.connect(self.open_file_dialog)
        sc = QShortcut(QKeySequence("F1"), self)
        sc.activated.connect(lambda: ShortcutsDialog(self).exec())

        geo = self.settings["geometry"]
        if geo:
            self.restoreGeometry(QByteArray.fromBase64(geo.encode()))
        else:
            self.resize(1280, 800)
        start = self.settings["last_folder"]
        if start and not start.startswith("\\\\") and os.path.isdir(start):
            self.browser.navigate(start)
        elif start and start.startswith("\\\\"):
            # 공유 폴더는 늦게 열릴 수 있어서 화면부터 띄우고 연다.
            QTimer.singleShot(50, lambda: self.browser.navigate(start))
        else:
            videos = os.path.join(os.path.expanduser("~"), "Videos")
            self.browser.navigate(videos if os.path.isdir(videos) else RECENT)

    def _on_shared_likes(self):
        """다른 기기(폰/TV)의 좋아요가 들어왔다."""
        from .browser import FAVORITES
        if self.browser.location == FAVORITES and self.stack.currentWidget() is self.browser:
            self.browser.refresh()
        self.browser.view.viewport().update()
        self.player._refresh_like()

    # ------------------------------------------------------------ 화면 전환
    def play(self, playlist: core.Playlist):
        if not playlist.items:
            return
        self.stack.setCurrentWidget(self.player)
        self.player.ensure_mpv()
        self.player.open_playlist(playlist)
        self.player.video.setFocus()

    def open_paths(self, paths: list[str]):
        paths = [p for p in paths if p]
        if not paths:
            return
        if len(paths) == 1:
            p = paths[0]
            if os.path.isdir(p):
                self.show_browser()
                self.browser.navigate(p)
                return
            if core.kind_of(p) == core.OTHER and os.path.splitext(p)[1].lower() in (".smi", ".srt", ".ass", ".ssa", ".vtt"):
                if self.player.current:
                    self.player._cmd("sub-add", p, "select")
                return
            self.play(core.playlist_for(p))
        else:
            files = [p for p in paths if core.is_playable(p)]
            if files:
                self.play(core.Playlist(sorted(files, key=lambda x: core.natural_key(os.path.basename(x))), 0))
        self.bring_to_front()

    def show_browser(self):
        last = self.player.current
        self.player.stop()
        if self.isFullScreen():
            self.toggle_fullscreen()
        self.stack.setCurrentWidget(self.browser)
        self.setWindowTitle(core.APP_TITLE)
        if self.browser.location == RECENT:
            self.browser.refresh()
        if last:
            folder = os.path.dirname(last)
            if self.browser.location and core.norm_key(self.browser.location) != core.norm_key(folder) \
                    and not self.browser.location.startswith("::"):
                self.browser.navigate(folder, select=last)
            else:
                self.browser.select_path(last)
        self.browser.view.setFocus()

    def toggle_fullscreen(self):
        if self.stack.currentWidget() is not self.player:
            return
        if self.isFullScreen():
            self.player.set_fullscreen(False)
            self.showMaximized() if getattr(self, "_was_max", False) else self.showNormal()
        else:
            self._was_max = self.isMaximized()
            self.showFullScreen()
            self.player.set_fullscreen(True)

    def bring_to_front(self):
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------ 메뉴/창
    def open_file_dialog(self):
        start = self.browser.location if not self.browser.location.startswith("::") else ""
        files, _ = QFileDialog.getOpenFileNames(self, "파일 열기", start, MEDIA_FILTER)
        if files:
            self.open_paths([os.path.normpath(f) for f in files])

    def add_network(self):
        dlg = NetworkDialog(self)
        if dlg.exec() and dlg.result_path:
            self.browser.add_place(dlg.result_path, dlg.result_name)
            self.browser.navigate(dlg.result_path)

    def show_settings_menu(self):
        m = QMenu(self)
        m.addAction("파일 열기…\tCtrl+O", self.open_file_dialog)
        m.addAction("공유 폴더 추가…", self.add_network)
        m.addSeparator()
        m.addAction("설정…", self.show_settings)
        m.addAction("단축키\tF1", lambda: ShortcutsDialog(self).exec())
        btn = self.browser.btn_settings
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def show_settings(self):
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec() and self.player.mpv is not None:
            self.player._set("hwdec", self.settings["hwdec"])
            self.player._set("volume-max", int(self.settings["max_volume"]))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = [os.path.normpath(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        self.open_paths(paths)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == e.Type.WindowStateChange and not self.isFullScreen() and self.player._fullscreen:
            self.player.set_fullscreen(False)

    def closeEvent(self, e):
        if self.isFullScreen():
            self.player.set_fullscreen(False)
            self.showNormal()
        self.settings["geometry"] = bytes(self.saveGeometry().toBase64()).decode()
        self.player.shutdown()
        self.thumbs.shutdown()
        super().closeEvent(e)
