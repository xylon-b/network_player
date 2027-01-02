"""탐색 화면: 왼쪽 위치 목록 + 위쪽 경로 막대 + 썸네일 격자/목록."""
from __future__ import annotations

import os
import string
import sys
import threading

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QInputDialog, QLabel, \
    QLineEdit, QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QSplitter, QStyle, \
    QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget

from . import core
from .style import ACCENT, HEART, SURFACE2, TEXT, TEXT_DIM, icon
from .thumbs import ThumbnailService

IS_WIN = sys.platform == "win32"

RECENT = "::recent"
FAVORITES = "::favorites"
SEARCH = "::search"
COMPUTER = "::computer"
VIRTUAL_TITLES = {RECENT: "최근 재생", FAVORITES: "좋아요", SEARCH: "검색 결과", COMPUTER: "내 PC"}


def drives() -> list[str]:
    if IS_WIN:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return [f"{c}:\\" for i, c in enumerate(string.ascii_uppercase) if mask & (1 << i)]
    return ["/"]


def known_folders() -> list[tuple[str, str, str]]:
    home = os.path.expanduser("~")
    out = []
    for name, sub, ic in (("동영상", "Videos", "movie"), ("다운로드", "Downloads", "open"),
                          ("사진", "Pictures", "image"), ("바탕 화면", "Desktop", "computer")):
        p = os.path.join(home, sub)
        if os.path.isdir(p):
            out.append((name, p, ic))
    return out


class _Loader(QObject):
    loaded = Signal(int, object, str)  # token, entries, 오류 메시지

    def __init__(self):
        super().__init__()
        self.token = 0
        self._stop = threading.Event()

    def load(self, fn) -> int:
        self.token += 1
        self._stop.set()
        self._stop = threading.Event()
        tok, stop = self.token, self._stop

        def run():
            try:
                res = fn(stop)
                if not stop.is_set():
                    self.loaded.emit(tok, res, "")
            except OSError as ex:
                if not stop.is_set():
                    self.loaded.emit(tok, [], friendly_error(ex))
        threading.Thread(target=run, daemon=True).start()
        return tok


def friendly_error(ex: OSError) -> str:
    code = getattr(ex, "winerror", None) or getattr(ex, "errno", None)
    if code in (5, 13):
        return "접근 권한이 없어요. 공유 폴더라면 왼쪽 '공유 폴더 추가'에서 아이디/비밀번호로 연결해 주세요."
    if code in (53, 67, 64, 1231, 2):
        return "폴더를 찾을 수 없어요. 주소가 맞는지, 그 PC가 켜져 있는지 확인해 주세요."
    if code == 1326:
        return "로그인이 필요해요. 왼쪽 '공유 폴더 추가'에서 아이디/비밀번호를 넣어 주세요."
    return f"폴더를 열지 못했어요: {ex.strerror or ex}"


def stat_paths(paths: list[str], stop: threading.Event) -> list[core.Entry]:
    out = []
    for p in paths:
        if stop.is_set():
            break
        try:
            if not os.path.exists(p):
                p = _same_stem(p) or p  # 다시 인코딩해서 확장자가 바뀐 파일 (영상.mkv → 영상.mp4)
            st = os.stat(p)
            isdir = os.path.isdir(p)
            out.append(core.Entry(p, os.path.basename(p.rstrip("\\/")) or p, core.FOLDER if isdir else core.kind_of(p),
                                  0 if isdir else st.st_size, st.st_mtime))
        except OSError:
            continue
    return out


def _same_stem(path: str) -> str | None:
    folder, name = os.path.split(path)
    stem = name.rsplit(".", 1)[0].lower()
    try:
        for n in os.listdir(folder):
            if n.rsplit(".", 1)[0].lower() == stem and core.is_playable(n):
                return os.path.join(folder, n)
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- 목록 모델/그리기

class EntryModel(QAbstractListModel):
    def __init__(self, thumbs: ThumbnailService, history: core.History, favorites: core.Favorites):
        super().__init__()
        self.thumbs, self.history, self.favorites = thumbs, history, favorites
        self.entries: list[core.Entry] = []
        self._pix: dict[str, QPixmap] = {}
        self._requested: set[str] = set()
        self._row_of: dict[str, int] = {}
        thumbs.ready.connect(self._on_thumb)

    def set_entries(self, entries: list[core.Entry]):
        self.beginResetModel()
        self.entries = entries
        self._row_of = {core.norm_key(e.path): i for i, e in enumerate(entries)}
        self.endResetModel()
        self.thumbs.clear_queue()
        self._requested.clear()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        e = self.entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return e.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return e.path
        if role == Qt.ItemDataRole.UserRole:
            return e
        return None

    def pixmap(self, e: core.Entry) -> QPixmap | None:
        if e.kind not in (core.VIDEO, core.IMAGE):
            return None
        k = core.norm_key(e.path)
        pm = self._pix.get(k)
        if pm is not None:
            return pm
        f = self.thumbs.cached(e.path, e.size, e.mtime)
        if f:
            pm = QPixmap(f)
            if not pm.isNull():
                self._pix[k] = pm
                return pm
        if k not in self._requested:
            self._requested.add(k)
            self.thumbs.request(e.path, e.size, e.mtime)
        return None

    def duration(self, e: core.Entry) -> float:
        d = self.thumbs.duration(e.path, e.size, e.mtime)
        if d <= 0:
            d = self.history.get(e.path).duration
        return d

    def _on_thumb(self, path: str, file: str, dur: float):
        k = core.norm_key(path)
        if file:
            pm = QPixmap(file)
            if not pm.isNull():
                self._pix[k] = pm
                if len(self._pix) > 3000:
                    self._pix.pop(next(iter(self._pix)))
        row = self._row_of.get(k)
        if row is not None and row < len(self.entries):
            idx = self.index(row)
            self.dataChanged.emit(idx, idx)


class EntryDelegate(QStyledItemDelegate):
    GRID_W, GRID_H, THUMB_H = 220, 178, 124

    def __init__(self, model: EntryModel, view: QListView):
        super().__init__(view)
        self.model, self.view = model, view
        self.grid = True

    def sizeHint(self, option, index):
        if self.grid:
            return QSize(self.GRID_W, self.GRID_H)
        return QSize(self.view.viewport().width() - 4, 44)

    def paint(self, p: QPainter, option, index):
        e: core.Entry = index.data(Qt.ItemDataRole.UserRole)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        r = option.rect.adjusted(4, 4, -4, -4)
        if selected or hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(31, 111, 235, 70) if selected else QColor(255, 255, 255, 14))
            p.drawRoundedRect(r, 8, 8)
        if self.grid:
            self._paint_grid(p, r, e)
        else:
            self._paint_row(p, r, e)
        p.restore()

    def _badge(self, p: QPainter, rect: QRect, text: str):
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        f.setBold(True)
        p.setFont(f)
        fm = QFontMetrics(f)
        w = fm.horizontalAdvance(text) + 10
        br = QRect(rect.right() - w - 6, rect.bottom() - 22, w, 17)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawRoundedRect(br, 4, 4)
        p.setPen(QColor("white"))
        p.drawText(br, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_grid(self, p: QPainter, r: QRect, e: core.Entry):
        thumb = QRect(r.x() + 6, r.y() + 6, r.width() - 12, self.THUMB_H)
        path = QPainterPath()
        path.addRoundedRect(thumb, 6, 6)
        p.setClipPath(path)
        p.fillRect(thumb, QColor(SURFACE2))
        pm = self.model.pixmap(e)
        if pm is not None:
            scaled = pm.scaled(thumb.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            sx = (scaled.width() - thumb.width()) // 2
            sy = (scaled.height() - thumb.height()) // 2
            p.drawPixmap(thumb, scaled, QRect(sx, sy, thumb.width(), thumb.height()))
        else:
            name = {core.FOLDER: "folder", core.VIDEO: "movie", core.IMAGE: "image", core.AUDIO: "music"}.get(e.kind, "open")
            color = "#F2B84B" if e.kind == core.FOLDER else TEXT_DIM
            ic = icon(name, color, 96)
            s = 56 if e.kind == core.FOLDER else 44
            ic.paint(p, QRect(thumb.center().x() - s // 2, thumb.center().y() - s // 2, s, s))
        if e.kind == core.VIDEO:
            prog = self.model.history.progress(e.path)
            if prog > 0.01:
                p.fillRect(QRect(thumb.x(), thumb.bottom() - 3, thumb.width(), 4), QColor(255, 255, 255, 60))
                p.fillRect(QRect(thumb.x(), thumb.bottom() - 3, int(thumb.width() * prog), 4), QColor(ACCENT))
            d = self.model.duration(e)
            if d > 0:
                self._badge(p, thumb, core.fmt_time(d))
        p.setClipping(False)
        if self.model.favorites.contains(e.path, e.is_dir):
            icon("heart", HEART, 48).paint(p, QRect(thumb.right() - 26, thumb.y() + 6, 20, 20))
        text_r = QRect(r.x() + 8, thumb.bottom() + 6, r.width() - 16, r.bottom() - thumb.bottom() - 8)
        f = QFont(p.font())
        f.setPointSizeF(9.5)
        p.setFont(f)
        p.setPen(QColor(TEXT))
        fm = QFontMetrics(f)
        lines = _wrap2(e.name, fm, text_r.width())
        p.drawText(text_r, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, "\n".join(lines))

    def _paint_row(self, p: QPainter, r: QRect, e: core.Entry):
        thumb = QRect(r.x() + 6, r.y() + 3, 56, r.height() - 6)
        pm = self.model.pixmap(e)
        if pm is not None:
            path = QPainterPath()
            path.addRoundedRect(thumb, 4, 4)
            p.setClipPath(path)
            scaled = pm.scaled(thumb.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(thumb, scaled, QRect((scaled.width() - thumb.width()) // 2,
                                              (scaled.height() - thumb.height()) // 2, thumb.width(), thumb.height()))
            p.setClipping(False)
        else:
            name = {core.FOLDER: "folder", core.VIDEO: "movie", core.IMAGE: "image", core.AUDIO: "music"}.get(e.kind, "open")
            icon(name, "#F2B84B" if e.kind == core.FOLDER else TEXT_DIM, 64).paint(
                p, QRect(thumb.center().x() - 13, thumb.center().y() - 13, 26, 26))
        x = thumb.right() + 12
        right_w = 260
        name_r = QRect(x, r.y(), r.width() - (x - r.x()) - right_w, r.height())
        p.setPen(QColor(TEXT))
        fm = QFontMetrics(p.font())
        p.drawText(name_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(e.name, Qt.TextElideMode.ElideMiddle, name_r.width()))
        info = []
        if e.kind == core.VIDEO:
            d = self.model.duration(e)
            if d > 0:
                info.append(core.fmt_time(d))
            prog = self.model.history.progress(e.path)
            if prog > 0.01:
                info.append(f"{int(prog * 100)}% 봄")
        if not e.is_dir:
            info.append(core.fmt_size(e.size))
        if e.mtime:
            import time as _t
            info.append(_t.strftime("%Y-%m-%d", _t.localtime(e.mtime)))
        p.setPen(QColor(TEXT_DIM))
        info_r = QRect(r.right() - right_w, r.y(), right_w - 30, r.height())
        p.drawText(info_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "   ".join(info))
        if self.model.favorites.contains(e.path, e.is_dir):
            icon("heart", HEART, 48).paint(p, QRect(r.right() - 24, r.center().y() - 9, 18, 18))


def _wrap2(text: str, fm: QFontMetrics, width: int) -> list[str]:
    """두 줄까지 줄바꿈, 넘치면 가운데를 '…'로."""
    if fm.horizontalAdvance(text) <= width:
        return [text]
    cut = len(text)
    while cut > 1 and fm.horizontalAdvance(text[:cut]) > width:
        cut -= 1
    first, rest = text[:cut], text[cut:]
    return [first, fm.elidedText(rest, Qt.TextElideMode.ElideMiddle, width)]


# ---------------------------------------------------------------- 탐색 화면

class BrowserWidget(QWidget):
    play_requested = Signal(object)        # core.Playlist
    add_network_requested = Signal()
    settings_requested = Signal()
    open_file_requested = Signal()

    def __init__(self, settings: core.Settings, history: core.History, favorites: core.Favorites,
                 thumbs: ThumbnailService, parent=None):
        super().__init__(parent)
        self.settings, self.history, self.favorites, self.thumbs = settings, history, favorites, thumbs
        self.location: str = ""
        self._back: list[str] = []
        self._fwd: list[str] = []
        self._all: list[core.Entry] = []
        self._search_results: list[core.Entry] = []
        self._scroll_memory: dict[str, int] = {}
        self._pending_select: str | None = None
        self.shared = None  # SharedLikes (메인 창이 넣어 준다)
        self.loader = _Loader()
        self.loader.loaded.connect(self._on_loaded)

        # 왼쪽
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setIconSize(QSize(18, 18))
        self.sidebar.setMinimumWidth(190)
        self.sidebar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sidebar.customContextMenuRequested.connect(self._sidebar_menu)
        self.sidebar.itemClicked.connect(self._sidebar_clicked)

        # 경로 막대
        bar = QFrame()
        bar.setObjectName("pathBar")
        self.btn_back = self._tool("back", "뒤로 (Alt+←)")
        self.btn_up = self._tool("up", "상위 폴더 (Backspace)")
        self.btn_refresh = self._tool("refresh", "새로 고침 (F5)")
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("폴더 경로 또는 \\\\PC이름\\공유폴더  입력 후 Enter")
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("이 폴더에서 찾기 (Enter: 하위 폴더까지)")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(240)
        self.sort_combo = QComboBox()
        for label, key in (("이름순", core.SORT_NAME), ("날짜순", core.SORT_DATE), ("크기순", core.SORT_SIZE)):
            self.sort_combo.addItem(label, key)
        self.sort_combo.setCurrentIndex(max(0, self.sort_combo.findData(settings["sort"])))
        self.btn_desc = QToolButton()
        self.btn_desc.setProperty("textButton", True)
        self.btn_desc.setCheckable(True)
        self.btn_desc.setChecked(bool(settings["sort_desc"]))
        self.btn_desc.setText("↓" if settings["sort_desc"] else "↑")
        self.btn_desc.setToolTip("오름차순/내림차순")
        self.btn_view = self._tool("list" if settings["view"] == "grid" else "grid", "격자/목록 보기")
        self.btn_shuffle = self._tool("shuffle", "이 목록 셔플 재생")
        self.btn_open = self._tool("open", "파일 열기 (Ctrl+O)")
        self.btn_settings = self._tool("more", "설정")
        row = QHBoxLayout(bar)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(4)
        for w in (self.btn_back, self.btn_up, self.btn_refresh):
            row.addWidget(w)
        row.addWidget(self.path_edit, 1)
        row.addWidget(self.filter_edit)
        row.addWidget(self.sort_combo)
        row.addWidget(self.btn_desc)
        for w in (self.btn_view, self.btn_shuffle, self.btn_open, self.btn_settings):
            row.addWidget(w)

        # 목록
        self.model = EntryModel(thumbs, history, favorites)
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setMouseTracking(True)
        self.view.setUniformItemSizes(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._item_menu)
        self.view.activated.connect(self._activate)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.verticalScrollBar().setSingleStep(30)
        self.delegate = EntryDelegate(self.model, self.view)
        self.view.setItemDelegate(self.delegate)
        self.status = QLabel("")
        self.status.setObjectName("dim")
        self.status.setContentsMargins(10, 4, 10, 4)
        self.message = QLabel("")
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color:{TEXT_DIM}; font-size: 11pt; padding: 40px;")
        self.message.hide()

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(bar)
        rl.addWidget(self.message)
        rl.addWidget(self.view, 1)
        rl.addWidget(self.status)

        split = QSplitter()
        split.addWidget(self.sidebar)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([210, 900])
        split.setHandleWidth(1)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        self.btn_back.clicked.connect(self.go_back)
        self.btn_up.clicked.connect(self.go_up)
        self.btn_refresh.clicked.connect(self.refresh)
        self.path_edit.returnPressed.connect(lambda: self.navigate(self.path_edit.text().strip().strip('"')))
        self.filter_edit.textChanged.connect(self._apply_filter)
        self.filter_edit.returnPressed.connect(self._deep_search)
        self.sort_combo.currentIndexChanged.connect(self._sort_changed)
        self.btn_desc.toggled.connect(self._sort_changed)
        self.btn_view.clicked.connect(self._toggle_view)
        self.btn_shuffle.clicked.connect(self._shuffle_dialog)
        self.btn_open.clicked.connect(self.open_file_requested)
        self.btn_settings.clicked.connect(self.settings_requested)

        for key, fn in (("F5", self.refresh), ("Backspace", self.go_up), ("Alt+Left", self.go_back),
                        ("Alt+Right", self.go_forward), ("Ctrl+F", lambda: self.filter_edit.setFocus()),
                        ("F2", self._rename_selected), ("Delete", self._delete_selected),
                        ("L", self._like_selected), ("Ctrl+L", lambda: (self.path_edit.setFocus(), self.path_edit.selectAll()))):
            sc = QShortcut(QKeySequence(key), self.view if key in ("Backspace", "F2", "Delete", "L") else self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

        self._apply_view_mode()
        self.rebuild_sidebar()

    def _tool(self, name, tip):
        b = QToolButton()
        b.setIcon(icon(name))
        b.setIconSize(QSize(20, 20))
        b.setToolTip(tip)
        return b

    # ------------------------------------------------------------ 왼쪽 목록
    def rebuild_sidebar(self):
        sb = self.sidebar
        sb.clear()

        def header(text):
            it = QListWidgetItem(text)
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            f = it.font()
            f.setPointSizeF(8.5)
            f.setBold(True)
            it.setFont(f)
            it.setForeground(QColor(TEXT_DIM))
            sb.addItem(it)

        def add(text, ic, path, color=TEXT, removable=False):
            it = QListWidgetItem(icon(ic, color), text)
            it.setData(Qt.ItemDataRole.UserRole, path)
            it.setData(Qt.ItemDataRole.UserRole + 1, removable)
            it.setToolTip(path if not path.startswith("::") else "")
            sb.addItem(it)

        header("라이브러리")
        add("최근 재생", "history", RECENT)
        add("좋아요", "heart", FAVORITES, HEART)
        places = self.settings["places"] or []
        net = [p for p in places if p.get("path", "").startswith("\\\\")]
        local = [p for p in places if not p.get("path", "").startswith("\\\\")]
        header("네트워크 (공유 폴더)")
        for p in net:
            add(p.get("name") or p["path"], "lan", p["path"], ACCENT, True)
        add("공유 폴더 추가…", "add", "::add-network", TEXT_DIM)
        if local:
            header("고정한 폴더")
            for p in local:
                add(p.get("name") or p["path"], "pin", p["path"], TEXT, True)
        header("내 PC")
        for name, path, ic in known_folders():
            add(name, ic, path)
        for d in drives():
            add(d, "drive", d)
        self._select_sidebar(self.location)

    def _select_sidebar(self, loc: str):
        for i in range(self.sidebar.count()):
            it = self.sidebar.item(i)
            if it.data(Qt.ItemDataRole.UserRole) and core.norm_key(str(it.data(Qt.ItemDataRole.UserRole))) == core.norm_key(loc or "-"):
                self.sidebar.setCurrentRow(i)
                return
        self.sidebar.clearSelection()

    def _sidebar_clicked(self, it: QListWidgetItem):
        path = it.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        if path == "::add-network":
            self.add_network_requested.emit()
            self._select_sidebar(self.location)
            return
        self.navigate(path)

    def _sidebar_menu(self, pos):
        it = self.sidebar.itemAt(pos)
        if it is None or not it.data(Qt.ItemDataRole.UserRole + 1):
            return
        path = it.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        m.addAction("이름 바꾸기", lambda: self._rename_place(path))
        m.addAction("목록에서 빼기", lambda: self.remove_place(path))
        m.exec(self.sidebar.mapToGlobal(pos))

    def add_place(self, path: str, name: str = ""):
        places = [p for p in (self.settings["places"] or []) if core.norm_key(p["path"]) != core.norm_key(path)]
        places.append({"path": path, "name": name or os.path.basename(path.rstrip("\\/")) or path})
        self.settings["places"] = places
        self.rebuild_sidebar()

    def remove_place(self, path: str):
        self.settings["places"] = [p for p in (self.settings["places"] or [])
                                   if core.norm_key(p["path"]) != core.norm_key(path)]
        self.rebuild_sidebar()

    def _rename_place(self, path: str):
        places = self.settings["places"] or []
        cur = next((p for p in places if core.norm_key(p["path"]) == core.norm_key(path)), None)
        if not cur:
            return
        name, ok = QInputDialog.getText(self, "이름 바꾸기", "왼쪽 목록에 보일 이름", text=cur.get("name", ""))
        if ok and name.strip():
            cur["name"] = name.strip()
            self.settings["places"] = places
            self.rebuild_sidebar()

    # ------------------------------------------------------------ 이동
    def navigate(self, loc: str, push: bool = True, select: str | None = None):
        if not loc:
            return
        if not loc.startswith("::"):
            if loc.lower().startswith("smb://") or loc.startswith("//"):
                from .smb import normalize_unc
                loc = normalize_unc(loc)
            loc = os.path.normpath(loc) if not loc.startswith("\\\\") or len(loc) > 2 else loc
            if os.path.isfile(loc):
                if core.is_playable(loc):
                    self.play_requested.emit(core.playlist_for(loc))
                return
        if push and self.location and self.location != loc:
            self._back.append(self.location)
            self._fwd.clear()
        if self.location:
            self._scroll_memory[core.norm_key(self.location)] = self.view.verticalScrollBar().value()
        self.location = loc
        self._pending_select = select
        self.path_edit.setText(VIRTUAL_TITLES.get(loc, loc))
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self._select_sidebar(loc)
        self.btn_back.setEnabled(bool(self._back))
        self.btn_up.setEnabled(not loc.startswith("::") and os.path.dirname(loc.rstrip("\\/")) not in ("", loc))
        if not loc.startswith("::"):
            self.settings["last_folder"] = loc
        self._load()

    def _load(self):
        loc = self.location
        self.status.setText("불러오는 중…")
        if loc == RECENT:
            paths = self.history.recent()
            self.loader.load(lambda stop: stat_paths(paths, stop))
        elif loc == FAVORITES:
            if self.shared is not None:
                self.shared.sync_all()
            paths = self.favorites.paths()
            self.loader.load(lambda stop: stat_paths(paths, stop))
        elif loc == SEARCH:
            self._on_loaded(self.loader.token, self._search_results, "")
        else:
            if self.shared is not None:
                self.shared.sync_soon(loc)
            self.loader.load(lambda stop: core.list_folder(loc))

    def _on_loaded(self, token: int, entries, error: str):
        if token != self.loader.token:
            return
        self._all = list(entries)
        if error:
            self.message.setText(error)
            self.message.show()
        elif not entries:
            self.message.setText({RECENT: "아직 재생한 파일이 없어요.", FAVORITES: "좋아요한 파일이 없어요. 파일에서 오른쪽 클릭 → 좋아요, 또는 L 키.",
                                  SEARCH: "찾은 파일이 없어요."}.get(self.location, "재생할 수 있는 파일이 없어요."))
            self.message.show()
        else:
            self.message.hide()
        self._apply_filter()
        mem = self._scroll_memory.get(core.norm_key(self.location))
        if self._pending_select:
            k = core.norm_key(self._pending_select)
            for i, e in enumerate(self.model.entries):
                if core.norm_key(e.path) == k:
                    idx = self.model.index(i)
                    self.view.setCurrentIndex(idx)
                    self.view.scrollTo(idx, QAbstractItemView.ScrollHint.PositionAtCenter)
                    break
            self._pending_select = None
        elif mem is not None:
            QTimer.singleShot(0, lambda: self.view.verticalScrollBar().setValue(mem))
        else:
            self.view.scrollToTop()
        self.view.setFocus()

    def _sorted(self, entries):
        if self.location in (RECENT, FAVORITES, SEARCH):
            return entries  # 최근/좋아요는 시간 순서 그대로
        return core.sort_entries(entries, self.sort_combo.currentData(), self.btn_desc.isChecked())

    def _apply_filter(self):
        q = self.filter_edit.text().strip().lower()
        entries = [e for e in self._all if q in e.name.lower()] if q else self._all
        entries = self._sorted(entries)
        self.model.set_entries(entries)
        n_dir = sum(1 for e in entries if e.is_dir)
        n_vid = sum(1 for e in entries if e.kind == core.VIDEO)
        n_img = sum(1 for e in entries if e.kind == core.IMAGE)
        parts = []
        if n_dir:
            parts.append(f"폴더 {n_dir}")
        if n_vid:
            parts.append(f"영상 {n_vid}")
        if n_img:
            parts.append(f"사진 {n_img}")
        rest = len(entries) - n_dir - n_vid - n_img
        if rest:
            parts.append(f"기타 {rest}")
        self.status.setText("  ·  ".join(parts) if parts else "")

    def _deep_search(self):
        q = self.filter_edit.text().strip()
        if not q or self.location.startswith("::"):
            return
        root = self.location
        self._search_results = []
        self.status.setText(f"'{q}' 하위 폴더까지 찾는 중…")

        def run(stop):
            return list(core.search_tree(root, q, stop))

        self._back.append(self.location)
        self.location = SEARCH
        self.path_edit.setText(f"'{q}' 검색 결과 ({root})")
        self.btn_back.setEnabled(True)
        self.btn_up.setEnabled(False)
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        tok = self.loader.load(run)
        self._search_token = tok

    def refresh(self):
        if self.location:
            self._scroll_memory[core.norm_key(self.location)] = self.view.verticalScrollBar().value()
            self._load()

    def go_back(self):
        if self._back:
            self._fwd.append(self.location)
            prev = self._back.pop()
            self.navigate(prev, push=False)

    def go_forward(self):
        if self._fwd:
            self._back.append(self.location)
            self.navigate(self._fwd.pop(), push=False)

    def go_up(self):
        if self.location.startswith("::"):
            self.go_back()
            return
        cur = self.location.rstrip("\\/")
        parent = os.path.dirname(cur)
        if parent and parent != cur and not (parent.startswith("\\\\") and parent.count("\\") < 3):
            self.navigate(parent, select=self.location)

    def _sort_changed(self, *_):
        self.btn_desc.setText("↓" if self.btn_desc.isChecked() else "↑")
        self.settings["sort"] = self.sort_combo.currentData()
        self.settings["sort_desc"] = self.btn_desc.isChecked()
        self._apply_filter()

    def _toggle_view(self):
        self.settings["view"] = "list" if self.settings["view"] == "grid" else "grid"
        self._apply_view_mode()

    def _apply_view_mode(self):
        grid = self.settings["view"] == "grid"
        self.delegate.grid = grid
        self.btn_view.setIcon(icon("list" if grid else "grid"))
        if grid:
            self.view.setViewMode(QListView.ViewMode.IconMode)
            self.view.setFlow(QListView.Flow.LeftToRight)
            self.view.setWrapping(True)
            self.view.setResizeMode(QListView.ResizeMode.Adjust)
            self.view.setMovement(QListView.Movement.Static)
            self.view.setSpacing(2)
        else:
            self.view.setViewMode(QListView.ViewMode.ListMode)
            self.view.setFlow(QListView.Flow.TopToBottom)
            self.view.setWrapping(False)
            self.view.setSpacing(0)
        self.view.setUniformItemSizes(True)
        self.view.doItemsLayout()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self.delegate.grid:
            self.view.doItemsLayout()

    # ------------------------------------------------------------ 열기/재생
    def _activate(self, index: QModelIndex):
        e: core.Entry = index.data(Qt.ItemDataRole.UserRole)
        if e.is_dir:
            self.navigate(e.path)
            return
        if not core.is_playable(e.name):
            os.startfile(e.path) if IS_WIN else None
            return
        self.play_requested.emit(self.playlist_from_view(e))

    def playlist_from_view(self, e: core.Entry) -> core.Playlist:
        want = {core.IMAGE} if e.kind == core.IMAGE else {core.AUDIO} if e.kind == core.AUDIO else {core.VIDEO}
        if self.location in (RECENT, FAVORITES, SEARCH):
            want = {core.VIDEO, core.AUDIO} if e.kind != core.IMAGE else {core.IMAGE}
        items = [x.path for x in self.model.entries if x.kind in want]
        idx = next((i for i, p in enumerate(items) if p == e.path), 0)
        return core.Playlist(items, idx)

    def _shuffle_dialog(self):
        from .dialogs import ShuffleDialog
        videos = [e.path for e in self.model.entries if e.kind == core.VIDEO]
        if not videos:
            QMessageBox.information(self, "셔플 재생", "이 목록에 영상이 없어요.")
            return
        dlg = ShuffleDialog(self)
        if dlg.exec():
            order = core.smart_shuffle(videos, self.history, dlg.options())
            if not order:
                QMessageBox.information(self, "셔플 재생", "조건에 맞는 영상이 없어요.\n(길이 조건은 썸네일이 만들어진 영상만 알 수 있어요.)")
                return
            self.play_requested.emit(core.Playlist(order, 0))

    def select_path(self, path: str):
        """재생 화면에서 돌아왔을 때 마지막 파일을 가리킨다."""
        k = core.norm_key(path)
        for i, e in enumerate(self.model.entries):
            if core.norm_key(e.path) == k:
                idx = self.model.index(i)
                self.view.setCurrentIndex(idx)
                self.view.scrollTo(idx)
                break
        self.view.viewport().update()

    # ------------------------------------------------------------ 파일 메뉴
    def _selected(self) -> list[core.Entry]:
        return [i.data(Qt.ItemDataRole.UserRole) for i in self.view.selectionModel().selectedIndexes()]

    def _item_menu(self, pos: QPoint):
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            m = QMenu(self)
            m.addAction(icon("refresh"), "새로 고침\tF5", self.refresh)
            if not self.location.startswith("::"):
                m.addAction(icon("pin"), "이 폴더를 왼쪽에 고정", lambda: self.add_place(self.location))
                m.addAction(icon("open"), "탐색기에서 열기", lambda: _open_folder(self.location))
            m.exec(self.view.viewport().mapToGlobal(pos))
            return
        if not self.view.selectionModel().isSelected(idx):
            self.view.setCurrentIndex(idx)
        sel = self._selected()
        e: core.Entry = idx.data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        if e.is_dir:
            m.addAction(icon("folder"), "열기", lambda: self.navigate(e.path))
            m.addAction(icon("pin"), "왼쪽에 고정", lambda: self.add_place(e.path))
        else:
            m.addAction(icon("play"), "재생", lambda: self._activate(idx))
            if e.kind == core.VIDEO and self.history.resume_position(e.path) > 0:
                m.addAction("처음부터 재생", lambda: (self.history.forget(e.path), self._activate(idx)))
        liked = self.favorites.contains(e.path, e.is_dir)
        m.addAction(icon("heart" if liked else "heart_outline", HEART if liked else TEXT),
                    ("좋아요 취소" if liked else "좋아요") + "\tL", self._like_selected)
        m.addSeparator()
        if len(sel) == 1:
            m.addAction("이름 바꾸기\tF2", self._rename_selected)
        m.addAction("삭제\tDelete", self._delete_selected)
        m.addSeparator()
        m.addAction(icon("open"), "파일 위치 열기", lambda: _reveal(e.path))
        m.addAction("경로 복사", lambda: _copy_text("\n".join(x.path for x in sel)))
        if self.location == RECENT:
            m.addAction("최근 재생에서 지우기", lambda: ([self.history.forget(x.path) for x in sel], self.refresh()))
        elif e.kind == core.VIDEO and self.history.progress(e.path) > 0:
            m.addAction("시청 기록 지우기", lambda: ([self.history.forget(x.path) for x in sel], self.view.viewport().update()))
        m.exec(self.view.viewport().mapToGlobal(pos))

    def _like_selected(self):
        sel = self._selected()
        if not sel:
            return
        liked = not all(self.favorites.contains(e.path, e.is_dir) for e in sel)
        for e in sel:
            self.favorites.set(e.path, liked, e.is_dir)
        if self.location == FAVORITES:
            self.refresh()
        self.view.viewport().update()

    def _rename_selected(self):
        sel = self._selected()
        if len(sel) != 1:
            return
        e = sel[0]
        name, ok = QInputDialog.getText(self, "이름 바꾸기", "새 이름", text=e.name)
        if not ok or not name.strip() or name.strip() == e.name:
            return
        new = os.path.join(os.path.dirname(e.path), name.strip())
        try:
            os.rename(e.path, new)
        except OSError as ex:
            QMessageBox.warning(self, "이름 바꾸기", f"바꾸지 못했어요: {ex.strerror or ex}")
            return
        self.history.rename(e.path, new)
        self.favorites.rename(e.path, new, e.is_dir)
        self.refresh()

    def _delete_selected(self):
        sel = [e for e in self._selected()]
        if not sel:
            return
        net = any(e.path.startswith("\\\\") for e in sel)
        what = sel[0].name if len(sel) == 1 else f"{len(sel)}개 항목"
        msg = f"'{what}'을(를) 삭제할까요?"
        msg += "\n\n공유 폴더의 파일은 휴지통으로 가지 않고 바로 지워져요." if net else "\n\n휴지통으로 보내요."
        if QMessageBox.question(self, "삭제", msg) != QMessageBox.StandardButton.Yes:
            return
        from PySide6.QtCore import QFile
        failed = []
        for e in sel:
            ok = QFile.moveToTrash(e.path)
            if not ok:
                try:
                    if e.is_dir:
                        import shutil
                        shutil.rmtree(e.path)
                    else:
                        os.remove(e.path)
                    ok = True
                except OSError:
                    ok = False
            if ok:
                self.history.forget(e.path)
                self.favorites.forget(e.path, e.is_dir)
            else:
                failed.append(e.name)
        if failed:
            QMessageBox.warning(self, "삭제", "지우지 못한 항목:\n" + "\n".join(failed[:10]))
        self.refresh()


def _reveal(path: str):
    from .player import reveal_in_explorer
    reveal_in_explorer(path)


def _open_folder(path: str):
    if IS_WIN:
        os.startfile(path)
    else:
        import subprocess
        subprocess.Popen(["xdg-open", path])


def _copy_text(text: str):
    from PySide6.QtGui import QGuiApplication
    QGuiApplication.clipboard().setText(text)
