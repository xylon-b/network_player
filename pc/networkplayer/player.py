"""재생 화면: mpv 영상 + 아래 조작 막대 + 오른쪽 클릭 메뉴 + 단축키."""
from __future__ import annotations

import os
import sys
import time

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QCursor, QGuiApplication, QImage, QKeySequence, \
    QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QSlider, \
    QToolButton, QVBoxLayout, QWidget

from . import core
from .style import ACCENT, HEART, SURFACE, TEXT, TEXT_DIM, icon

IS_WIN = sys.platform == "win32"
KOREAN_FONT = "Malgun Gothic" if IS_WIN else "Noto Sans CJK KR"

# (동작, 한국어 이름, Qt 단축키들, mpv 키 이름들, 누르고 있으면 반복)
ACTIONS = [
    ("toggle_pause", "재생/일시정지", ["Space"], ["SPACE", "PLAYPAUSE", "MBTN_MID"], False),
    ("fullscreen", "전체 화면", ["Return", "Enter", "Alt+Return"], ["ENTER", "KP_ENTER", "Alt+ENTER"], False),
    ("escape", "전체 화면 끝내기 / 목록으로", ["Esc"], ["ESC"], False),
    ("back", "목록으로", ["Backspace"], ["BS"], False),
    ("seek_back", "뒤로 (작게)", ["Left"], ["LEFT"], True),
    ("seek_fwd", "앞으로 (작게)", ["Right"], ["RIGHT"], True),
    ("seek_back_big", "뒤로 (크게)", ["Ctrl+Left"], ["Ctrl+LEFT"], True),
    ("seek_fwd_big", "앞으로 (크게)", ["Ctrl+Right"], ["Ctrl+RIGHT"], True),
    ("seek_back_min", "1분 뒤로", ["Alt+Left"], ["Alt+LEFT"], True),
    ("seek_fwd_min", "1분 앞으로", ["Alt+Right"], ["Alt+RIGHT"], True),
    ("vol_up", "볼륨 올리기", ["Up"], ["UP", "WHEEL_UP"], True),
    ("vol_down", "볼륨 내리기", ["Down"], ["DOWN", "WHEEL_DOWN"], True),
    ("mute", "음소거", ["M"], ["m"], False),
    ("prev", "이전 파일", ["PgUp"], ["PGUP", "MBTN_BACK", "PREV"], False),
    ("next", "다음 파일", ["PgDown"], ["PGDWN", "MBTN_FORWARD", "NEXT"], False),
    ("speed_up", "빠르게", ["C"], ["c"], True),
    ("speed_down", "느리게", ["X"], ["x"], True),
    ("speed_reset", "보통 속도", ["Z"], ["z"], False),
    ("frame_next", "다음 프레임", ["F"], ["f"], True),
    ("frame_prev", "이전 프레임", ["D"], ["d"], True),
    ("sub_delay_minus", "자막 빠르게 (-0.5초)", [","], [","], True),
    ("sub_delay_plus", "자막 늦게 (+0.5초)", ["."], ["."], True),
    ("sub_delay_reset", "자막 싱크 초기화", ["/"], ["/"], False),
    ("sub_cycle", "자막 바꾸기", ["S"], ["s"], False),
    ("sub_toggle", "자막 보이기/숨기기", ["V"], ["v"], False),
    ("audio_cycle", "음성 바꾸기", ["A"], ["a"], False),
    ("sub_bigger", "자막 크게", ["Alt+Up"], ["Alt+UP"], True),
    ("sub_smaller", "자막 작게", ["Alt+Down"], ["Alt+DOWN"], True),
    ("like", "좋아요", ["L"], ["l"], False),
    ("screenshot", "스크린샷 저장", ["Ctrl+E"], ["Ctrl+e"], False),
    ("screenshot_copy", "스크린샷 복사", ["Ctrl+C"], ["Ctrl+c"], False),
    ("rotate", "90° 돌리기", ["Ctrl+R"], ["Ctrl+r"], False),
    ("aspect", "화면비 바꾸기", ["Ctrl+A"], ["Ctrl+a"], False),
    ("zoom_in", "확대", ["Ctrl+Up"], ["Ctrl+UP"], True),
    ("zoom_out", "축소", ["Ctrl+Down"], ["Ctrl+DOWN"], True),
    ("zoom_reset", "확대 초기화", ["Ctrl+0"], ["Ctrl+0"], False),
    ("ontop", "항상 위", ["Ctrl+T"], ["Ctrl+t"], False),
    ("info", "재생 정보", ["Tab"], ["TAB"], False),
    ("shuffle", "셔플", ["Ctrl+H"], ["Ctrl+h"], False),
    ("repeat", "반복 바꾸기", ["Ctrl+L"], ["Ctrl+l"], False),
    ("open_folder", "파일 위치 열기", ["Ctrl+Shift+O"], ["Ctrl+O"], False),
]

ASPECTS = [("원본", "no", 0.0), ("16:9", "16:9", 0.0), ("4:3", "4:3", 0.0), ("2.35:1", "2.35:1", 0.0),
           ("꽉 채우기 (잘라냄)", "no", 1.0)]
SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 3.0, 4.0]


def _s(v) -> str:
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else str(v)


class MpvBridge(QObject):
    """mpv 이벤트 스레드 → Qt 메인 스레드."""
    key = Signal(str)
    mouse = Signal()
    end_file = Signal(int)
    file_loaded = Signal()
    prop = Signal(str, object)


# ---------------------------------------------------------------- 재생 막대

class SeekBar(QWidget):
    dragged = Signal(float)    # 끄는 동안 (빠른 탐색)
    released = Signal(float)   # 놓았을 때 (정확한 위치)
    hovered = Signal(float, int)
    left = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.duration = 0.0
        self.position = 0.0
        self.cache_end = 0.0
        self._drag = False
        self._hover_x = -1

    def set_state(self, pos: float, dur: float, cache_end: float = 0.0):
        if self._drag:
            return
        self.position, self.duration, self.cache_end = pos or 0.0, dur or 0.0, cache_end or 0.0
        self.update()

    def _t(self, x: int) -> float:
        w = max(1, self.width() - 12)
        return core.clamp((x - 6) / w, 0.0, 1.0) * self.duration

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.duration > 0:
            self._drag = True
            self.position = self._t(int(e.position().x()))
            self.dragged.emit(self.position)
            self.update()

    def mouseMoveEvent(self, e):
        x = int(e.position().x())
        self._hover_x = x
        if self.duration > 0:
            self.hovered.emit(self._t(x), x)
        if self._drag:
            self.position = self._t(x)
            self.dragged.emit(self.position)
        self.update()

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = False
            self.position = self._t(int(e.position().x()))
            self.released.emit(self.position)
            self.update()

    def leaveEvent(self, e):
        self._hover_x = -1
        self.left.emit()
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = 6 if (self._hover_x >= 0 or self._drag) else 4
        y = (self.height() - h) // 2
        x0, w = 6, self.width() - 12
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(x0, y, w, h, h / 2, h / 2)
        if self.duration > 0:
            if self.cache_end > self.position:
                cw = int(w * min(1.0, self.cache_end / self.duration))
                p.setBrush(QColor(255, 255, 255, 70))
                p.drawRoundedRect(x0, y, cw, h, h / 2, h / 2)
            pw = int(w * core.clamp(self.position / self.duration, 0, 1))
            p.setBrush(QColor(ACCENT))
            p.drawRoundedRect(x0, y, pw, h, h / 2, h / 2)
            if self._hover_x >= 0 or self._drag:
                p.setBrush(QColor("white"))
                p.drawEllipse(QPoint(x0 + pw, self.height() // 2), 7, 7)
        p.end()


class PreviewPopup(QWidget):
    """재생 막대 위에 마우스를 올리면 그 시점 장면을 보여 준다."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.img = QLabel(self)
        self.img.setFixedSize(240, 135)
        self.img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img.setStyleSheet("background:#000;")
        self.time = QLabel(self)
        self.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time.setStyleSheet(f"color:{TEXT}; font-weight:600; padding:2px;")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(0)
        lay.addWidget(self.img)
        lay.addWidget(self.time)
        self.setStyleSheet(f"background:{SURFACE}; border:1px solid #333a43;")
        self._has_image = False

    def show_at(self, global_pos: QPoint, t: float, with_image: bool):
        self.time.setText(core.fmt_time(t))
        self.img.setVisible(with_image)
        if not with_image:
            self._has_image = False
        self.adjustSize()
        self.move(global_pos.x() - self.width() // 2, global_pos.y() - self.height() - 8)
        self.show()
        self.raise_()

    def set_image(self, img: QImage):
        if self.isVisible():
            self.img.setPixmap(QPixmap.fromImage(img).scaled(
                self.img.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self._has_image = True


class _PreviewWorker(QObject):
    """미리보기 전용 mpv. 마지막 요청만 처리한다."""
    image = Signal(QImage, float)

    def __init__(self):
        super().__init__()
        import threading
        self._want: tuple[str, float] | None = None
        self._cv = threading.Condition()
        self._stop = False
        self._loaded = None
        self._p = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def request(self, path: str, t: float):
        with self._cv:
            self._want = (path, t)
            self._cv.notify()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()

    def _run(self):
        import mpv
        while True:
            with self._cv:
                while self._want is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    break
                path, t = self._want
                self._want = None
            try:
                if self._p is None:
                    self._p = mpv.MPV(vo="null", ao="null", audio="no", sid="no", pause=True, keep_open="yes",
                                      hwdec="no", ytdl=False, load_scripts=False, config=False, osc=False,
                                      input_default_bindings=False, terminal=False, vd_lavc_skiploopfilter="all",
                                      vd_lavc_fast=True, hr_seek="no")
                p = self._p
                if self._loaded != path:
                    with p.prepare_and_wait_for_event("playback_restart", "end_file", timeout=10):
                        p.loadfile(path, start=str(t))
                    self._loaded = path
                else:
                    with p.prepare_and_wait_for_event("playback_restart", timeout=5):
                        p.command("seek", t, "absolute+keyframes")
                res = p.command("screenshot-raw", "video")
                if res and res.get("format") == "bgr0":
                    img = QImage(res["data"], res["w"], res["h"], res["stride"], QImage.Format.Format_RGB32)
                    img = img.scaled(480, 270, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
                    self.image.emit(img, t)
            except Exception:
                self._loaded = None
        if self._p is not None:
            try:
                self._p.terminate()
            except Exception:
                pass


def _tool(name: str, tip: str, checkable=False) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon(name))
    b.setIconSize(QSize(22, 22))
    b.setToolTip(tip)
    b.setCheckable(checkable)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return b


class ControlBar(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("controlBar")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.seek = SeekBar()
        self.btn_back = _tool("back", "목록으로 (Backspace)")
        self.btn_prev = _tool("prev", "이전 파일 (PgUp)")
        self.btn_play = _tool("play", "재생/일시정지 (Space)")
        self.btn_play.setIconSize(QSize(30, 30))
        self.btn_next = _tool("next", "다음 파일 (PgDn)")
        self.time = QLabel("00:00 / 00:00")
        self.time.setStyleSheet(f"color:{TEXT_DIM}; padding: 0 8px;")
        self.title = QLabel("")
        self.title.setStyleSheet(f"color:{TEXT};")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.btn_like = _tool("heart_outline", "좋아요 (L)")
        self.btn_shuffle = _tool("shuffle", "셔플 (Ctrl+H)", True)
        self.btn_repeat = _tool("repeat", "반복 (Ctrl+L)")
        self.btn_sub = _tool("subtitles", "자막")
        self.btn_audio = _tool("audio", "음성")
        self.btn_speed = QToolButton()
        self.btn_speed.setText("1.0x")
        self.btn_speed.setProperty("textButton", True)
        self.btn_speed.setToolTip("재생 속도 (C 빠르게 / X 느리게 / Z 보통)")
        self.btn_speed.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_mute = _tool("volume", "음소거 (M)")
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 130)
        self.volume.setFixedWidth(100)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.vol_label = QLabel("80")
        self.vol_label.setFixedWidth(28)
        self.vol_label.setStyleSheet(f"color:{TEXT_DIM};")
        self.btn_full = _tool("fullscreen", "전체 화면 (Enter / 더블클릭)")
        self.btn_menu = _tool("more", "메뉴 (오른쪽 클릭)")

        row = QHBoxLayout()
        row.setContentsMargins(6, 0, 6, 4)
        row.setSpacing(2)
        for w in (self.btn_back, self.btn_prev, self.btn_play, self.btn_next, self.time):
            row.addWidget(w)
        row.addWidget(self.title, 1)
        for w in (self.btn_like, self.btn_shuffle, self.btn_repeat, self.btn_sub, self.btn_audio, self.btn_speed,
                  self.btn_mute, self.volume, self.vol_label, self.btn_full, self.btn_menu):
            row.addWidget(w)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 0)
        lay.setSpacing(0)
        lay.addWidget(self.seek)
        lay.addLayout(row)


class OverlayWindow(QWidget):
    """전체 화면일 때 영상 위에 띄우는 조작 막대 창."""
    hovered = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowOpacity(0.92)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)

    def enterEvent(self, e):
        self.hovered.emit(True)

    def leaveEvent(self, e):
        self.hovered.emit(False)


class VideoSurface(QWidget):
    """mpv가 그림을 그리는 네이티브 창."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setStyleSheet("background:black;")
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("black"))


# ---------------------------------------------------------------- 재생 화면

class PlayerWidget(QWidget):
    back_requested = Signal()
    fullscreen_toggled = Signal()
    title_changed = Signal(str)
    favorites_changed = Signal()

    def __init__(self, settings: core.Settings, history: core.History, favorites: core.Favorites,
                 video_settings: core.VideoSettings, parent=None):
        super().__init__(parent)
        self.settings, self.history, self.favorites, self.vsettings = settings, history, favorites, video_settings
        self.playlist = core.Playlist()
        self.current: str | None = None
        self._expected: str | None = None
        self._counted = False
        self._fullscreen = False
        self._overlay_hover = False
        self._last_dbl = 0.0
        self._pos = 0.0
        self._dur = 0.0
        self._paused = False
        self._shortcuts: list[QShortcut] = []

        self.video = VideoSurface(self)
        self.bar = ControlBar(self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.video, 1)
        lay.addWidget(self.bar)
        self._layout = lay
        self.overlay = None  # 전체 화면이 될 때 만든다

        self.bridge = MpvBridge()
        self.bridge.key.connect(self.do)
        self.bridge.mouse.connect(self._on_mouse_move)
        self.bridge.end_file.connect(self._on_end_file)
        self.bridge.file_loaded.connect(self._on_file_loaded)
        self.bridge.prop.connect(self._on_prop)
        self.mpv = None

        self._click_timer = QTimer(self, singleShot=True, interval=230)
        self._click_timer.timeout.connect(lambda: self.do("toggle_pause"))
        self._ui_timer = QTimer(self, interval=250)
        self._ui_timer.timeout.connect(self._refresh_time)
        self._save_timer = QTimer(self, interval=5000)
        self._save_timer.timeout.connect(self.save_position)
        self._hide_timer = QTimer(self, singleShot=True, interval=2500)
        self._hide_timer.timeout.connect(self._hide_overlay)

        self.preview = PreviewPopup(self)
        self.preview_worker = None
        self._preview_t = -1.0

        self._wire_bar()
        self._install_shortcuts()

    # ------------------------------------------------------------ mpv
    def ensure_mpv(self):
        if self.mpv is not None:
            return
        import mpv
        s = self.settings
        opts = dict(
            wid=str(int(self.video.winId())),
            idle=True, keep_open=False, force_window=True,
            input_default_bindings=False, input_vo_keyboard=True, osc=False, config=False,
            load_scripts=False, ytdl=False, terminal=False,
            hwdec=s["hwdec"], cursor_autohide=1000,
            volume_max=int(s["max_volume"]), volume=int(s["volume"]), mute=bool(s["muted"]),
            sub_auto="fuzzy", audio_file_auto="fuzzy", sub_codepage="cp949",
            osd_font=KOREAN_FONT, sub_font=KOREAN_FONT, osd_font_size=34, osd_duration=1100,
            osd_bar=False, sub_scale=float(s["sub_scale"]),
            image_display_duration="inf", screenshot_format="png",
            cache="yes", demuxer_max_bytes="200MiB", demuxer_readahead_secs=20, network_timeout=20,
        )
        if not IS_WIN:
            opts["vo"] = "gpu,x11"  # 개발용 리눅스: sdl로 빠지면 창 안에 안 들어간다
        self.mpv = mpv.MPV(**opts)
        for name, value in (("drag-and-drop", "replace"), ("input-cursor-passthrough", "no")):
            try:
                setattr(self.mpv, name.replace("-", "_"), value)
            except Exception:
                pass

        # 키/마우스는 한 구역(np)으로 묶어서 우리 쪽 동작 이름으로 보낸다.
        lines = []
        for act, _label, _qt, mpv_keys, rep in ACTIONS:
            for k in mpv_keys:
                lines.append(f"{k} {'repeatable ' if rep else ''}script-message np-key {act}")
        lines += [
            "MBTN_LEFT script-message np-key click",
            "MBTN_LEFT_DBL script-message np-key dblclick",
            "MBTN_RIGHT script-message np-key menu",
            "MOUSE_MOVE script-message np-mouse",
        ]
        self.mpv.command("define-section", "np", "\n".join(lines), "force")
        self.mpv.command("enable-section", "np", "allow-hide-cursor")
        self.mpv.register_message_handler("np-key", lambda a, *_: self.bridge.key.emit(_s(a)))
        self.mpv.register_message_handler("np-mouse", lambda *_: self.bridge.mouse.emit())

        def on_event(evt):
            eid = evt.event_id.value
            if eid == 7:  # END_FILE
                self.bridge.end_file.emit(int(evt.data.reason))
            elif eid == 8:  # FILE_LOADED
                self.bridge.file_loaded.emit()
        self.mpv.register_event_callback(on_event)
        for name in ("pause", "volume", "mute", "speed", "track-list", "sub-delay"):
            self.mpv.observe_property(name, lambda n, v: self.bridge.prop.emit(n, v))

    def shutdown(self):
        self.save_position()
        if self.preview_worker is not None:
            self.preview_worker.stop()
        if self.mpv is not None:
            try:
                self.mpv.terminate()
            except Exception:
                pass
            self.mpv = None

    def _get(self, name, default=None):
        if self.mpv is None:
            return default
        try:
            v = getattr(self.mpv, name.replace("-", "_"))
            return default if v is None else v
        except Exception:
            return default

    def _set(self, name, value):
        if self.mpv is not None:
            try:
                setattr(self.mpv, name.replace("-", "_"), value)
            except Exception:
                pass

    def _cmd(self, *args):
        if self.mpv is not None:
            try:
                return self.mpv.command(*args)
            except Exception:
                return None

    def osd(self, text: str, ms: int = 1100):
        self._cmd("show-text", text, ms)

    # ------------------------------------------------------------ 열기
    def open_playlist(self, playlist: core.Playlist):
        self.ensure_mpv()
        playlist.repeat = self.settings["repeat"]
        if self.settings["shuffle"]:
            playlist.set_shuffle(True)
        self.playlist = playlist
        self._update_mode_buttons()
        self._load(playlist.current)

    def open_path(self, path: str):
        self.open_playlist(core.playlist_for(path))

    def _load(self, path: str | None):
        if not path:
            return
        self.save_position()
        self.current = path
        self._expected = core.norm_key(path)
        self._counted = False
        self._pos, self._dur = 0.0, 0.0
        start = 0.0
        if self.settings["resume"] and core.kind_of(path) != core.IMAGE:
            start = self.history.resume_position(path)
        opts = {}
        if start > 0:
            opts["start"] = f"{start:.1f}"
        vs = self.vsettings.get(path)
        opts["video-rotate"] = str(vs.get("rotate", 0))
        opts["video-aspect-override"] = vs.get("aspect", "no")
        opts["panscan"] = str(vs.get("panscan", 0.0))
        opts["video-zoom"] = str(vs.get("zoom", 0.0))
        if core.kind_of(path) == core.IMAGE:
            secs = int(self.settings["image_seconds"] or 0)
            opts["image-display-duration"] = str(secs) if secs > 0 else "inf"
        try:
            self.mpv.loadfile(path, **opts)
        except Exception as ex:
            self.osd(f"열 수 없어요: {ex}")
            return
        name = os.path.basename(path)
        self.bar.title.setText(name)
        self.bar.title.setToolTip(path)
        self.title_changed.emit(name)
        self._refresh_like()
        if start > 0:
            QTimer.singleShot(400, lambda: self.osd(f"이어서 재생  {core.fmt_time(start)}", 1800))
        self._ui_timer.start()
        self._save_timer.start()
        self._apply_ontop()

    def _on_file_loaded(self):
        path = _s(self._get("path", ""))
        if path and core.norm_key(path) != self._expected:
            # 영상 창에 파일을 끌어다 놓은 경우: 그 파일의 폴더로 목록을 다시 만든다.
            if core.is_playable(path) and os.path.exists(path):
                self.open_path(path)
            return
        self._dur = float(self._get("duration", 0.0) or 0.0)
        # 같은 폴더의 자막(.smi 등)을 mpv가 못 찾았으면 직접 붙인다.
        if self.current and core.kind_of(self.current) == core.VIDEO:
            tracks = self._get("track-list", []) or []
            if not any(t.get("type") == "sub" for t in tracks):
                for sub in core.subtitle_files_for(self.current):
                    self._cmd("sub-add", sub, "auto")

    def _on_end_file(self, reason: int):
        if reason != 0:  # EOF 만
            if reason == 4:
                self.osd("이 파일을 재생할 수 없어요", 2500)
            return
        if self.current:
            self.history.update(self.current, 0.0, self._dur)  # 끝까지 봤으면 다음엔 처음부터
        if not self.settings["auto_next"] and self.playlist.repeat != "one":
            self.back_requested.emit()
            return
        nxt = self.playlist.next_index(auto=True)
        if nxt is None:
            self.current = None
            self.back_requested.emit()
            return
        self._load(self.playlist.go(nxt))

    def save_position(self):
        if not self.current or self.mpv is None or core.kind_of(self.current) == core.IMAGE:
            return
        pos = self._get("time-pos", None)
        dur = self._get("duration", None) or self._dur
        if pos is None:
            return
        counted = False
        if not self._counted and pos > min(30.0, (dur or 60) * 0.5):
            self._counted = counted = True
        self.history.update(self.current, float(pos), float(dur or 0), counted=counted)

    def stop(self):
        self.save_position()
        self._ui_timer.stop()
        self._save_timer.stop()
        self.current = None
        self._expected = None
        self._cmd("stop")
        self.preview.hide()
        self._apply_ontop()

    # ------------------------------------------------------------ 화면 갱신
    def _on_prop(self, name, value):
        if name == "pause":
            self._paused = bool(value)
            self.bar.btn_play.setIcon(icon("play" if self._paused else "pause"))
            self._apply_ontop()
        elif name in ("volume", "mute"):
            vol = int(self._get("volume", 0) or 0)
            muted = bool(self._get("mute", False))
            self.bar.volume.blockSignals(True)
            self.bar.volume.setMaximum(int(self.settings["max_volume"]))
            self.bar.volume.setValue(vol)
            self.bar.volume.blockSignals(False)
            self.bar.vol_label.setText(str(vol))
            self.bar.btn_mute.setIcon(icon("mute" if muted else "volume"))
        elif name == "speed":
            self.bar.btn_speed.setText(f"{float(value or 1):.2g}x" if value else "1x")

    def _refresh_time(self):
        pos = self._get("time-pos", None)
        dur = self._get("duration", None)
        if pos is not None:
            self._pos = float(pos)
        if dur:
            self._dur = float(dur)
        cache = self._get("demuxer-cache-time", 0.0) or 0.0
        self.bar.seek.set_state(self._pos, self._dur, cache)
        self.bar.time.setText(f"{core.fmt_time(self._pos)} / {core.fmt_time(self._dur)}")

    def _refresh_like(self):
        liked = bool(self.current and self.favorites.contains(self.current))
        self.bar.btn_like.setIcon(icon("heart" if liked else "heart_outline", HEART if liked else TEXT))

    def _update_mode_buttons(self):
        self.bar.btn_shuffle.setChecked(self.playlist.shuffle)
        r = self.playlist.repeat
        self.bar.btn_repeat.setIcon(icon("repeat_one" if r == "one" else "repeat", ACCENT if r != "off" else TEXT))
        self.bar.btn_repeat.setToolTip({"off": "반복 안 함", "one": "한 파일 반복", "all": "전체 반복"}[r] + " (Ctrl+L)")

    # ------------------------------------------------------------ 동작
    def _seek(self, delta: float):
        if self.current and core.kind_of(self.current) == core.IMAGE:
            self.do("next" if delta > 0 else "prev")
            return
        self._cmd("seek", delta, "relative+exact")
        QTimer.singleShot(60, self._osd_position)

    def _osd_position(self):
        pos = self._get("time-pos", 0.0) or 0.0
        dur = self._get("duration", 0.0) or 0.0
        self.osd(f"{core.fmt_time(pos)} / {core.fmt_time(dur)}")
        self._refresh_time()

    def do(self, act: str):
        s = self.settings
        if act == "click":
            if time.monotonic() - self._last_dbl > 0.4:
                self._click_timer.start()
            return
        if act == "dblclick":
            self._click_timer.stop()
            self._last_dbl = time.monotonic()
            self.fullscreen_toggled.emit()
            return
        if act == "menu":
            self.show_menu(QCursor.pos())
            return
        if self.mpv is None:
            return
        if act == "toggle_pause":
            if self._get("idle-active", False) and self.current is None and self.playlist.current:
                self._load(self.playlist.current)
                return
            paused = not bool(self._get("pause", False))
            self._set("pause", paused)
            self.osd("일시정지" if paused else "재생")
        elif act == "fullscreen":
            self.fullscreen_toggled.emit()
        elif act == "escape":
            if self._fullscreen:
                self.fullscreen_toggled.emit()
            else:
                self.back_requested.emit()
        elif act == "back":
            self.back_requested.emit()
        elif act in ("seek_back", "seek_fwd"):
            n = int(s["seek_small"])
            self._seek(-n if act == "seek_back" else n)
        elif act in ("seek_back_big", "seek_fwd_big"):
            n = int(s["seek_big"])
            self._seek(-n if act == "seek_back_big" else n)
        elif act in ("seek_back_min", "seek_fwd_min"):
            self._seek(-60 if act == "seek_back_min" else 60)
        elif act in ("vol_up", "vol_down"):
            vol = int(self._get("volume", 0) or 0) + (5 if act == "vol_up" else -5)
            vol = core.clamp(vol, 0, int(s["max_volume"]))
            self._set("volume", vol)
            self._set("mute", False)
            s["volume"] = vol
            s["muted"] = False
            self.osd(f"볼륨 {vol}%")
        elif act == "mute":
            m = not bool(self._get("mute", False))
            self._set("mute", m)
            s["muted"] = m
            self.osd("음소거" if m else "음소거 해제")
        elif act == "prev":
            if self._pos > 5 and core.kind_of(self.current or "") != core.IMAGE:
                self._cmd("seek", 0, "absolute")
                return
            idx = self.playlist.prev_index()
            if idx is not None:
                self._load(self.playlist.go(idx))
        elif act == "next":
            idx = self.playlist.next_index(auto=False)
            if idx is not None:
                self._load(self.playlist.go(idx))
        elif act in ("speed_up", "speed_down", "speed_reset"):
            sp = float(self._get("speed", 1.0))
            sp = 1.0 if act == "speed_reset" else core.clamp(round(sp + (0.1 if act == "speed_up" else -0.1), 2), 0.1, 4.0)
            self._set("speed", sp)
            self.osd(f"재생 속도 {sp:g}배")
        elif act == "frame_next":
            self._cmd("frame-step")
        elif act == "frame_prev":
            self._cmd("frame-back-step")
        elif act in ("sub_delay_minus", "sub_delay_plus", "sub_delay_reset"):
            d = 0.0 if act == "sub_delay_reset" else float(self._get("sub-delay", 0.0)) + (-0.5 if act == "sub_delay_minus" else 0.5)
            self._set("sub-delay", d)
            self.osd(f"자막 싱크 {d:+.1f}초")
        elif act == "sub_cycle":
            self._cmd("cycle", "sub")
            QTimer.singleShot(80, lambda: self.osd("자막: " + self._track_label("sub")))
        elif act == "sub_toggle":
            v = not bool(self._get("sub-visibility", True))
            self._set("sub-visibility", v)
            self.osd("자막 보이기" if v else "자막 숨기기")
        elif act == "audio_cycle":
            self._cmd("cycle", "audio")
            QTimer.singleShot(80, lambda: self.osd("음성: " + self._track_label("audio")))
        elif act in ("sub_bigger", "sub_smaller"):
            sc = core.clamp(round(float(self._get("sub-scale", 1.0)) + (0.1 if act == "sub_bigger" else -0.1), 2), 0.3, 3.0)
            self._set("sub-scale", sc)
            s["sub_scale"] = sc
            self.osd(f"자막 크기 {int(sc * 100)}%")
        elif act == "like":
            if self.current:
                liked = self.favorites.toggle(self.current)
                self._refresh_like()
                self.favorites_changed.emit()
                self.osd("♥ 좋아요" if liked else "좋아요 취소")
        elif act == "screenshot":
            self.screenshot()
        elif act == "screenshot_copy":
            self.screenshot(copy=True)
        elif act == "rotate":
            r = (int(self._get("video-rotate", 0) or 0) + 90) % 360
            self._apply_view(rotate=r)
            self.osd(f"회전 {r}°")
        elif act == "aspect":
            cur = (str(self._get("video-aspect-override", "no")), float(self._get("panscan", 0.0) or 0.0))
            idx = next((i for i, (_, a, p) in enumerate(ASPECTS) if (a, p) == cur or (a == "no" and cur[0] in ("-1", "no") and p == cur[1])), 0)
            label, a, p = ASPECTS[(idx + 1) % len(ASPECTS)]
            self._apply_view(aspect=a, panscan=p)
            self.osd(f"화면비: {label}")
        elif act in ("zoom_in", "zoom_out", "zoom_reset"):
            z = 0.0 if act == "zoom_reset" else round(float(self._get("video-zoom", 0.0)) + (0.1 if act == "zoom_in" else -0.1), 2)
            self._apply_view(zoom=z)
            self.osd(f"확대 {int(round(2 ** z * 100))}%")
        elif act == "ontop":
            order = ["never", "playing", "always"]
            nxt = order[(order.index(s["ontop"]) + 1) % 3] if s["ontop"] in order else "always"
            s["ontop"] = nxt
            self._apply_ontop()
            self.osd({"never": "항상 위: 끔", "playing": "항상 위: 재생 중에만", "always": "항상 위: 켬"}[nxt])
        elif act == "info":
            self._cmd("script-binding", "stats/display-stats-toggle")
        elif act == "shuffle":
            self.playlist.set_shuffle(not self.playlist.shuffle)
            s["shuffle"] = self.playlist.shuffle
            self._update_mode_buttons()
            self.osd("셔플 켬" if self.playlist.shuffle else "셔플 끔")
        elif act == "repeat":
            order = ["off", "all", "one"]
            self.playlist.repeat = order[(order.index(self.playlist.repeat) + 1) % 3]
            s["repeat"] = self.playlist.repeat
            self._update_mode_buttons()
            self.osd({"off": "반복 안 함", "one": "한 파일 반복", "all": "전체 반복"}[self.playlist.repeat])
        elif act == "open_folder":
            if self.current:
                reveal_in_explorer(self.current)

    def _apply_view(self, rotate=None, aspect=None, panscan=None, zoom=None):
        if rotate is not None:
            self._set("video-rotate", rotate)
        if aspect is not None:
            self._set("video-aspect-override", aspect)
        if panscan is not None:
            self._set("panscan", panscan)
        if zoom is not None:
            self._set("video-zoom", zoom)
        if self.current:
            vs = self.vsettings.get(self.current)
            vs.update({k: v for k, v in (("rotate", rotate), ("aspect", aspect), ("panscan", panscan), ("zoom", zoom)) if v is not None})
            defaults = {"rotate": 0, "aspect": "no", "panscan": 0.0, "zoom": 0.0}
            self.vsettings.set(self.current, **{k: (None if vs.get(k) == d else vs.get(k)) for k, d in defaults.items()})

    def screenshot(self, copy=False):
        if not self.current:
            return
        if copy:
            res = self._cmd("screenshot-raw", "subtitles")
            if res and res.get("format") == "bgr0":
                img = QImage(res["data"], res["w"], res["h"], res["stride"], QImage.Format.Format_RGB32).copy()
                QGuiApplication.clipboard().setImage(img)
                self.osd("스크린샷을 복사했어요")
            return
        folder = self.settings["screenshot_dir"] or os.path.join(os.path.expanduser("~"), "Pictures", "네트워크 플레이어")
        os.makedirs(folder, exist_ok=True)
        base = os.path.splitext(os.path.basename(self.current))[0]
        name = f"{base}_{core.fmt_time(self._pos).replace(':', '.')}_{int(time.time()) % 100000}.png"
        out = os.path.join(folder, name)
        self._cmd("screenshot-to-file", out, "subtitles")
        self.osd(f"스크린샷 저장: {name}", 2000)

    def _track_label(self, kind: str) -> str:
        tracks = self._get("track-list", []) or []
        for t in tracks:
            if t.get("type") == kind and t.get("selected"):
                return track_name(t)
        return "끔"

    def _apply_ontop(self):
        mode = self.settings["ontop"]
        want = mode == "always" or (mode == "playing" and self.current is not None and not self._paused)
        win = self.window()
        if self._fullscreen or bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == want:
            return
        geo = win.geometry()
        was_max = win.isMaximized()
        win.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, want)
        if was_max:
            win.showMaximized()
        else:
            win.setGeometry(geo)
            win.show()

    # ------------------------------------------------------------ 막대 연결
    def _wire_bar(self):
        b = self.bar
        b.btn_back.clicked.connect(self.back_requested)
        b.btn_prev.clicked.connect(lambda: self.do("prev"))
        b.btn_play.clicked.connect(lambda: self.do("toggle_pause"))
        b.btn_next.clicked.connect(lambda: self.do("next"))
        b.btn_like.clicked.connect(lambda: self.do("like"))
        b.btn_shuffle.clicked.connect(lambda: self.do("shuffle"))
        b.btn_repeat.clicked.connect(lambda: self.do("repeat"))
        b.btn_mute.clicked.connect(lambda: self.do("mute"))
        b.btn_full.clicked.connect(self.fullscreen_toggled)
        b.btn_menu.clicked.connect(lambda: self.show_menu(b.btn_menu.mapToGlobal(QPoint(0, 0))))
        b.btn_sub.clicked.connect(lambda: self._popup(self._sub_menu(), b.btn_sub))
        b.btn_audio.clicked.connect(lambda: self._popup(self._audio_menu(), b.btn_audio))
        b.btn_speed.clicked.connect(lambda: self._popup(self._speed_menu(), b.btn_speed))
        b.volume.valueChanged.connect(self._on_volume_slider)
        b.seek.dragged.connect(lambda t: self._cmd("seek", t, "absolute+keyframes"))
        b.seek.released.connect(self._on_seek_release)
        b.seek.hovered.connect(self._on_seek_hover)
        b.seek.left.connect(self.preview.hide)

    def _on_seek_release(self, t: float):
        self._cmd("seek", t, "absolute+exact")
        self._pos = t

    def _on_volume_slider(self, v: int):
        self._set("volume", v)
        self._set("mute", False)
        self.settings["volume"] = v
        self.bar.vol_label.setText(str(v))

    def _on_seek_hover(self, t: float, x: int):
        if not self.current:
            return
        kind = core.kind_of(self.current)
        g = self.bar.seek.mapToGlobal(QPoint(x, 0))
        with_image = kind == core.VIDEO
        self.preview.show_at(g, t, with_image and self.preview._has_image)
        if with_image and abs(t - self._preview_t) >= 1.0:
            self._preview_t = t
            if self.preview_worker is None:
                self.preview_worker = _PreviewWorker()
                self.preview_worker.image.connect(self._on_preview_image)
            self.preview_worker.request(self.current, t)

    def _on_preview_image(self, img: QImage, t: float):
        if self.preview.isVisible():
            self.preview.img.setVisible(True)
            self.preview.set_image(img)
            self.preview.adjustSize()

    def _popup(self, menu: QMenu, under: QWidget):
        pt = under.mapToGlobal(QPoint(0, 0))
        menu.adjustSize()
        menu.exec(QPoint(pt.x(), pt.y() - menu.sizeHint().height()))

    # ------------------------------------------------------------ 메뉴
    def _sub_menu(self) -> QMenu:
        m = QMenu("자막", self)
        tracks = [t for t in (self._get("track-list", []) or []) if t.get("type") == "sub"]
        g = QActionGroup(m)
        off = m.addAction("끄기")
        off.setCheckable(True)
        off.setChecked(not any(t.get("selected") for t in tracks))
        off.triggered.connect(lambda: self._set("sid", "no"))
        g.addAction(off)
        for t in tracks:
            a = m.addAction(track_name(t))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")))
            a.triggered.connect(lambda _=False, i=t.get("id"): self._set("sid", i))
            g.addAction(a)
        m.addSeparator()
        m.addAction("자막 파일 열기…", self._open_sub_file)
        m.addSeparator()
        d = float(self._get("sub-delay", 0.0) or 0.0)
        m.addAction("싱크 -0.5초  (,)", lambda: self.do("sub_delay_minus"))
        m.addAction("싱크 +0.5초  (.)", lambda: self.do("sub_delay_plus"))
        m.addAction(f"싱크 초기화 (지금 {d:+.1f}초)  (/)", lambda: self.do("sub_delay_reset"))
        m.addSeparator()
        m.addAction("자막 크게  (Alt+↑)", lambda: self.do("sub_bigger"))
        m.addAction("자막 작게  (Alt+↓)", lambda: self.do("sub_smaller"))
        vis = m.addAction("자막 보이기  (V)", lambda: self.do("sub_toggle"))
        vis.setCheckable(True)
        vis.setChecked(bool(self._get("sub-visibility", True)))
        return m

    def _audio_menu(self) -> QMenu:
        m = QMenu("음성", self)
        tracks = [t for t in (self._get("track-list", []) or []) if t.get("type") == "audio"]
        g = QActionGroup(m)
        if not tracks:
            a = m.addAction("음성 트랙 없음")
            a.setEnabled(False)
        for t in tracks:
            a = m.addAction(track_name(t))
            a.setCheckable(True)
            a.setChecked(bool(t.get("selected")))
            a.triggered.connect(lambda _=False, i=t.get("id"): self._set("aid", i))
            g.addAction(a)
        return m

    def _speed_menu(self) -> QMenu:
        m = QMenu("재생 속도", self)
        cur = float(self._get("speed", 1.0) or 1.0)
        g = QActionGroup(m)
        for sp in SPEEDS:
            a = m.addAction(f"{sp:g}배" + ("  (보통)" if sp == 1.0 else ""))
            a.setCheckable(True)
            a.setChecked(abs(sp - cur) < 0.01)
            a.triggered.connect(lambda _=False, v=sp: (self._set("speed", v), self.osd(f"재생 속도 {v:g}배")))
            g.addAction(a)
        return m

    def _view_menu(self) -> QMenu:
        m = QMenu("화면", self)
        cur_a = str(self._get("video-aspect-override", "no"))
        cur_p = float(self._get("panscan", 0.0) or 0.0)
        g = QActionGroup(m)
        for label, a, p in ASPECTS:
            act = m.addAction(label)
            act.setCheckable(True)
            act.setChecked((a == cur_a or (a == "no" and cur_a in ("-1", "no"))) and abs(p - cur_p) < 0.01)
            act.triggered.connect(lambda _=False, a=a, p=p: self._apply_view(aspect=a, panscan=p))
            g.addAction(act)
        m.addSeparator()
        rot = int(self._get("video-rotate", 0) or 0)
        g2 = QActionGroup(m)
        for r in (0, 90, 180, 270):
            act = m.addAction(f"회전 {r}°")
            act.setCheckable(True)
            act.setChecked(r == rot)
            act.triggered.connect(lambda _=False, r=r: self._apply_view(rotate=r))
            g2.addAction(act)
        m.addSeparator()
        m.addAction("확대  (Ctrl+↑)", lambda: self.do("zoom_in"))
        m.addAction("축소  (Ctrl+↓)", lambda: self.do("zoom_out"))
        m.addAction("확대 초기화  (Ctrl+0)", lambda: self.do("zoom_reset"))
        m.addSeparator()
        m.addAction("이 영상 화면 설정 되돌리기", lambda: self._apply_view(rotate=0, aspect="no", panscan=0.0, zoom=0.0))
        return m

    def show_menu(self, global_pos: QPoint):
        m = QMenu(self)
        m.addAction(icon("pause" if not self._paused else "play"), "재생/일시정지\tSpace", lambda: self.do("toggle_pause"))
        m.addAction(icon("prev"), "이전 파일\tPgUp", lambda: self.do("prev"))
        m.addAction(icon("next"), "다음 파일\tPgDn", lambda: self.do("next"))
        liked = bool(self.current and self.favorites.contains(self.current))
        m.addAction(icon("heart" if liked else "heart_outline", HEART if liked else TEXT),
                    ("좋아요 취소" if liked else "좋아요") + "\tL", lambda: self.do("like"))
        m.addSeparator()
        m.addMenu(self._sub_menu())
        m.addMenu(self._audio_menu())
        m.addMenu(self._speed_menu())
        m.addMenu(self._view_menu())
        play = m.addMenu("재생 순서")
        a = play.addAction("셔플\tCtrl+H", lambda: self.do("shuffle"))
        a.setCheckable(True)
        a.setChecked(self.playlist.shuffle)
        g = QActionGroup(play)
        for key, label in (("off", "반복 안 함"), ("all", "전체 반복"), ("one", "한 파일 반복")):
            act = play.addAction(label)
            act.setCheckable(True)
            act.setChecked(self.playlist.repeat == key)
            act.triggered.connect(lambda _=False, k=key: self._set_repeat(k))
            g.addAction(act)
        play.addSeparator()
        nx = play.addAction("끝나면 다음 파일 재생")
        nx.setCheckable(True)
        nx.setChecked(bool(self.settings["auto_next"]))
        nx.triggered.connect(lambda v: self.settings.__setitem__("auto_next", bool(v)))
        if self.playlist.items:
            play.addSeparator()
            lst = play.addMenu(f"재생 목록 ({len(self.playlist.items)})")
            for i, p in enumerate(self.playlist.items[:300]):
                act = lst.addAction(os.path.basename(p))
                act.setCheckable(True)
                act.setChecked(i == self.playlist.index)
                act.triggered.connect(lambda _=False, i=i: self._load(self.playlist.go(i)))
        m.addSeparator()
        m.addAction("스크린샷 저장\tCtrl+E", lambda: self.do("screenshot"))
        m.addAction("스크린샷 복사\tCtrl+C", lambda: self.do("screenshot_copy"))
        top = m.addMenu("항상 위")
        g3 = QActionGroup(top)
        for key, label in (("never", "끔"), ("playing", "재생 중에만"), ("always", "항상")):
            act = top.addAction(label)
            act.setCheckable(True)
            act.setChecked(self.settings["ontop"] == key)
            act.triggered.connect(lambda _=False, k=key: (self.settings.__setitem__("ontop", k), self._apply_ontop()))
            g3.addAction(act)
        m.addAction(icon("fullscreen_exit" if self._fullscreen else "fullscreen"),
                    ("전체 화면 끝내기" if self._fullscreen else "전체 화면") + "\tEnter", self.fullscreen_toggled.emit)
        m.addAction("재생 정보\tTab", lambda: self.do("info"))
        m.addAction(icon("open"), "파일 위치 열기", lambda: self.do("open_folder"))
        m.addSeparator()
        m.addAction(icon("back"), "목록으로\tBackspace", self.back_requested.emit)
        m.exec(global_pos)

    def _set_repeat(self, key: str):
        self.playlist.repeat = key
        self.settings["repeat"] = key
        self._update_mode_buttons()

    def _open_sub_file(self):
        start = os.path.dirname(self.current) if self.current else ""
        f, _ = QFileDialog.getOpenFileName(self, "자막 파일 열기", start,
                                           "자막 (*.smi *.srt *.ass *.ssa *.vtt *.sub *.sup);;모든 파일 (*)")
        if f:
            self._cmd("sub-add", f, "select")

    # ------------------------------------------------------------ 단축키 (Qt 쪽에 포커스가 있을 때)
    def _install_shortcuts(self):
        for act, _label, qt_keys, _mpv, _rep in ACTIONS:
            for k in qt_keys:
                sc = QShortcut(QKeySequence(k), self)
                sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
                sc.activated.connect(lambda a=act: self.do(a))
                self._shortcuts.append(sc)

    def wheelEvent(self, e):
        self.do("vol_up" if e.angleDelta().y() > 0 else "vol_down")

    # ------------------------------------------------------------ 전체 화면
    def set_fullscreen(self, on: bool):
        if on == self._fullscreen:
            return
        self._fullscreen = on
        self.bar.btn_full.setIcon(icon("fullscreen_exit" if on else "fullscreen"))
        if on:
            if self.overlay is None:
                self.overlay = OverlayWindow(self.window())
                self.overlay.hovered.connect(self._on_overlay_hover)
            self._layout.removeWidget(self.bar)
            self.overlay.lay.addWidget(self.bar)
            self.bar.show()
            self._show_overlay()
        else:
            self._hide_timer.stop()
            if self.overlay is not None:
                self.overlay.lay.removeWidget(self.bar)
                self.overlay.hide()
            self.bar.setParent(self)
            self._layout.addWidget(self.bar)
            self.bar.show()
        self.video.setFocus()

    def _place_overlay(self):
        if self.overlay is None:
            return
        scr = self.window().screen().geometry() if self.window().screen() else self.window().geometry()
        h = self.bar.sizeHint().height()
        self.overlay.setGeometry(scr.x(), scr.y() + scr.height() - h, scr.width(), h)

    def _show_overlay(self):
        if not self._fullscreen or self.overlay is None:
            return
        self._place_overlay()
        self.overlay.show()
        self.overlay.raise_()
        self._hide_timer.start()

    def _hide_overlay(self):
        if self._overlay_hover or not self._fullscreen:
            return
        if self.overlay is not None:
            self.overlay.hide()
            self.preview.hide()

    def _on_overlay_hover(self, inside: bool):
        self._overlay_hover = inside
        if not inside:
            self._hide_timer.start()

    def _on_mouse_move(self):
        if self._fullscreen:
            self._show_overlay()


def track_name(t: dict) -> str:
    parts = []
    if t.get("title"):
        parts.append(str(t["title"]))
    if t.get("lang"):
        parts.append(f"[{t['lang']}]")
    if t.get("codec"):
        parts.append(f"({t['codec']})")
    if t.get("external"):
        parts.append("· 외부 파일")
    if t.get("type") == "audio" and t.get("demux-channel-count"):
        parts.append(f"{t['demux-channel-count']}ch")
    return f"#{t.get('id')} " + (" ".join(parts) if parts else "트랙")


def reveal_in_explorer(path: str):
    import subprocess
    if IS_WIN:
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
