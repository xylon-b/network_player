"""작은 창들: 공유 폴더 추가, 셔플 조건, 설정, 단축키 안내."""
from __future__ import annotations

import os
import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, \
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, \
    QVBoxLayout, QHeaderView

from . import core, smb
from .style import TEXT_DIM


class _Async(QObject):
    done = Signal(object, str)

    def run(self, fn):
        def work():
            try:
                self.done.emit(fn(), "")
            except smb.SmbError as ex:
                self.done.emit(None, str(ex))
            except OSError as ex:
                self.done.emit(None, str(ex.strerror or ex))
        threading.Thread(target=work, daemon=True).start()


class NetworkDialog(QDialog):
    """\\\\PC이름\\공유 연결. PC 이름만 넣으면 공유 폴더 목록을 보여 준다."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("공유 폴더 추가")
        self.setMinimumWidth(460)
        self.result_path = ""
        self.result_name = ""
        self.addr = QLineEdit()
        self.addr.setPlaceholderText("예: \\\\DESKTOP-PC\\영상  또는  192.168.0.10")
        self.user = QLineEdit()
        self.user.setPlaceholderText("필요할 때만 (마이크로소프트 계정이면 이메일)")
        self.pw = QLineEdit()
        self.pw.setEchoMode(QLineEdit.EchoMode.Password)
        self.name = QLineEdit()
        self.name.setPlaceholderText("왼쪽 목록에 보일 이름 (비워 두면 폴더 이름)")
        self.shares = QListWidget()
        self.shares.setMaximumHeight(140)
        self.shares.hide()
        self.shares.itemDoubleClicked.connect(lambda it: self._pick_share(it.text()))
        self.shares.itemClicked.connect(lambda it: self._pick_share(it.text(), connect=False))
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        self.msg.setStyleSheet(f"color:{TEXT_DIM};")
        hint = QLabel("PC 이름이나 IP만 넣고 '공유 목록'을 누르면 그 PC의 공유 폴더를 보여 줘요.\n"
                      "아이디/비밀번호는 윈도우 자격 증명 관리자에 저장돼서, 이 앱 파일에는 남지 않아요.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{TEXT_DIM}; font-size:9pt;")
        form = QFormLayout()
        form.addRow("주소", self.addr)
        form.addRow("", self.shares)
        form.addRow("아이디", self.user)
        form.addRow("비밀번호", self.pw)
        form.addRow("이름", self.name)
        self.btn_list = QPushButton("공유 목록")
        self.btn_ok = QPushButton("연결")
        self.btn_ok.setProperty("primary", True)
        self.btn_ok.setDefault(True)
        cancel = QPushButton("취소")
        btns = QHBoxLayout()
        btns.addWidget(self.btn_list)
        btns.addStretch(1)
        btns.addWidget(cancel)
        btns.addWidget(self.btn_ok)
        lay = QVBoxLayout(self)
        lay.addWidget(hint)
        lay.addLayout(form)
        lay.addWidget(self.msg)
        lay.addLayout(btns)
        cancel.clicked.connect(self.reject)
        self.btn_list.clicked.connect(self._list)
        self.btn_ok.clicked.connect(self._connect)
        self._async = _Async()

    def _busy(self, on: bool, text: str = ""):
        self.btn_ok.setEnabled(not on)
        self.btn_list.setEnabled(not on)
        self.msg.setText(text)

    def _list(self):
        unc = smb.normalize_unc(self.addr.text())
        server = smb.unc_server(unc)
        if not server:
            self.msg.setText("PC 이름이나 IP를 넣어 주세요.")
            return
        user, pw = self.user.text().strip(), self.pw.text()
        self._busy(True, f"{server} 의 공유 폴더를 찾는 중…")

        def work():
            if user:
                try:
                    smb.connect("\\\\" + server + "\\IPC$", user, pw)
                except smb.SmbError:
                    pass
            return smb.list_shares(server)
        self._async = _Async()
        self._async.done.connect(lambda res, err: self._on_list(server, res, err))
        self._async.run(work)

    def _on_list(self, server, res, err):
        self._busy(False, err)
        if res is None:
            return
        self.shares.clear()
        for name in res:
            self.shares.addItem(name)
        self.shares.setVisible(bool(res))
        self.shares.setProperty("server", server)
        if not res:
            self.msg.setText("보이는 공유 폴더가 없어요. 공유 폴더 이름을 주소에 직접 넣어 주세요.")
        else:
            self.msg.setText("공유 폴더를 고른 뒤 '연결'을 눌러 주세요.")

    def _pick_share(self, name: str, connect=True):
        server = self.shares.property("server") or smb.unc_server(smb.normalize_unc(self.addr.text()))
        self.addr.setText(f"\\\\{server}\\{name}")
        if connect:
            self._connect()

    def _connect(self):
        unc = smb.normalize_unc(self.addr.text())
        if not smb.unc_share_root(unc):
            if smb.unc_server(unc):
                self._list()
            else:
                self.msg.setText("주소를 \\\\PC이름\\공유폴더 형식으로 넣어 주세요.")
            return
        user, pw = self.user.text().strip(), self.pw.text()
        self._busy(True, "연결하는 중…")

        def work():
            if user:
                smb.connect(unc, user, pw)
            os.listdir(unc)  # 실제로 열리는지 확인
            return unc
        self._async = _Async()
        self._async.done.connect(self._on_connected)
        self._async.run(work)

    def _on_connected(self, res, err):
        if res is None:
            self._busy(False, err or "연결하지 못했어요.")
            if "거부" in (err or "") or "Access" in (err or "") or "권한" in (err or ""):
                self.user.setFocus()
            return
        self._busy(False, "")
        self.result_path = res
        self.result_name = self.name.text().strip() or res.rstrip("\\").split("\\")[-1]
        self.accept()


class ShuffleDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("셔플 재생")
        self.bias = QComboBox()
        for key, label in core.BIAS_LABELS.items():
            self.bias.addItem(label, key)
        self.min_minutes = QSpinBox()
        self.min_minutes.setRange(0, 600)
        self.min_minutes.setSuffix(" 분 이상")
        self.min_minutes.setSpecialValueText("길이 상관없음")
        self.unwatched = QCheckBox("안 본 영상만")
        form = QFormLayout()
        form.addRow("섞는 방법", self.bias)
        form.addRow("영상 길이", self.min_minutes)
        form.addRow("", self.unwatched)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("재생")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)

    def options(self) -> core.ShuffleOptions:
        return core.ShuffleOptions(self.min_minutes.value(), self.unwatched.isChecked(), self.bias.currentData())


class SettingsDialog(QDialog):
    def __init__(self, settings: core.Settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("설정")
        self.setMinimumWidth(440)
        s = settings
        self.resume = QCheckBox("이어서 재생 (마지막으로 본 위치부터)")
        self.resume.setChecked(bool(s["resume"]))
        self.auto_next = QCheckBox("영상이 끝나면 다음 파일 재생")
        self.auto_next.setChecked(bool(s["auto_next"]))
        self.single = QCheckBox("파일을 또 열면 지금 창에서 재생 (창 하나만)")
        self.single.setChecked(bool(s["single_instance"]))
        self.hwdec = QComboBox()
        self.hwdec.addItem("하드웨어 가속 (권장)", "auto-safe")
        self.hwdec.addItem("소프트웨어 (화면이 깨지거나 초록색일 때)", "no")
        self.hwdec.setCurrentIndex(max(0, self.hwdec.findData(s["hwdec"])))
        self.small = QSpinBox()
        self.small.setRange(1, 120)
        self.small.setSuffix(" 초")
        self.small.setValue(int(s["seek_small"]))
        self.big = QSpinBox()
        self.big.setRange(5, 600)
        self.big.setSuffix(" 초")
        self.big.setValue(int(s["seek_big"]))
        self.maxvol = QSpinBox()
        self.maxvol.setRange(100, 200)
        self.maxvol.setSuffix(" %")
        self.maxvol.setValue(int(s["max_volume"]))
        self.slide = QSpinBox()
        self.slide.setRange(0, 60)
        self.slide.setSuffix(" 초")
        self.slide.setSpecialValueText("끔 (←→로 넘기기)")
        self.slide.setValue(int(s["image_seconds"] or 0))
        self.shot = QLineEdit(s["screenshot_dir"] or "")
        self.shot.setPlaceholderText("사진\\네트워크 플레이어")
        pick = QPushButton("찾기…")
        pick.clicked.connect(self._pick_dir)
        shot_row = QHBoxLayout()
        shot_row.addWidget(self.shot, 1)
        shot_row.addWidget(pick)
        form = QFormLayout()
        form.addRow(self.resume)
        form.addRow(self.auto_next)
        form.addRow(self.single)
        form.addRow("영상 디코딩", self.hwdec)
        form.addRow("← → 이동", self.small)
        form.addRow("Ctrl + ← → 이동", self.big)
        form.addRow("최대 볼륨", self.maxvol)
        form.addRow("사진 슬라이드쇼", self.slide)
        form.addRow("스크린샷 폴더", shot_row)
        note = QLabel(f"{core.APP_TITLE} {core.APP_VERSION} · 광고 없음 · 자동 업데이트 없음 · 인터넷 연결 안 함\n"
                      f"설정/기록 위치: {core.data_dir()}")
        note.setStyleSheet(f"color:{TEXT_DIM}; font-size:9pt;")
        note.setWordWrap(True)
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("저장")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(bb)

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "스크린샷 폴더", self.shot.text())
        if d:
            self.shot.setText(os.path.normpath(d))

    def _save(self):
        s = self.settings
        s.data.update({
            "resume": self.resume.isChecked(), "auto_next": self.auto_next.isChecked(),
            "single_instance": self.single.isChecked(), "hwdec": self.hwdec.currentData(),
            "seek_small": self.small.value(), "seek_big": self.big.value(), "max_volume": self.maxvol.value(),
            "image_seconds": self.slide.value(), "screenshot_dir": self.shot.text().strip(),
        })
        s.save()
        self.accept()


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        from .player import ACTIONS
        self.setWindowTitle("단축키")
        self.resize(460, 620)
        rows = [(label, " / ".join(qt)) for _a, label, qt, _m, _r in ACTIONS]
        rows += [("재생/일시정지", "영상 클릭"), ("전체 화면", "영상 더블클릭"), ("메뉴", "오른쪽 클릭"),
                 ("볼륨", "마우스 휠"), ("파일 열기", "Ctrl+O"), ("탐색: 새로 고침", "F5"), ("탐색: 찾기", "Ctrl+F")]
        t = QTableWidget(len(rows), 2)
        t.setHorizontalHeaderLabels(["동작", "키"])
        t.verticalHeader().hide()
        t.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        t.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i, (a, k) in enumerate(rows):
            t.setItem(i, 0, QTableWidgetItem(a))
            t.setItem(i, 1, QTableWidgetItem(k))
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("닫기")
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(t)
        lay.addWidget(bb)
