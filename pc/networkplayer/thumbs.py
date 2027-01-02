"""썸네일 만들기. 화면에 보이는 파일부터 뒤에서 하나씩 만들고 디스크에 저장해 둔다."""
from __future__ import annotations

import hashlib
import os
import threading
import time

from PySide6.QtCore import QObject, QSize, Qt, QThread, Signal
from PySide6.QtGui import QImage, QImageReader

from . import core

THUMB_W, THUMB_H = 320, 180


def _cache_key(path: str, size: int, mtime: float) -> str:
    raw = f"{core.norm_key(path)}|{size}|{int(mtime)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class _Worker(QThread):
    done = Signal(str, str, float)  # 원래 경로, 썸네일 파일, 길이(초, 모르면 0)

    def __init__(self, service: "ThumbnailService"):
        super().__init__()
        self.service = service
        self._player = None

    def _mpv(self):
        if self._player is None:
            import mpv
            self._player = mpv.MPV(
                vo="null", ao="null", audio="no", sid="no", pause=True, keep_open="yes",
                hr_seek="yes", hwdec="no", ytdl=False, load_scripts=False, config=False,
                osc=False, input_default_bindings=False, terminal=False,
                vd_lavc_skiploopfilter="all", vd_lavc_fast=True, demuxer_max_bytes="8MiB",
                network_timeout=8,
            )
        return self._player

    def _video_frame(self, path: str) -> tuple[QImage | None, float]:
        p = self._mpv()
        try:
            with p.prepare_and_wait_for_event("playback_restart", "end_file", timeout=12):
                p.loadfile(path, start="20%")
            if p.idle_active:
                return None, 0.0  # 열지 못함 (end_file)
            dur = float(p.duration or 0.0)
            res = p.command("screenshot-raw", "video")
            if not res or res.get("format") != "bgr0":
                return None, dur
            img = QImage(res["data"], res["w"], res["h"], res["stride"], QImage.Format.Format_RGB32).copy()
            return img, dur
        except Exception:
            return None, 0.0
        finally:
            try:
                p.command("stop")
            except Exception:
                pass

    @staticmethod
    def _image(path: str) -> QImage | None:
        r = QImageReader(path)
        r.setAutoTransform(True)
        s = r.size()
        if s.isValid() and s.width() > THUMB_W * 2:
            r.setScaledSize(s.scaled(QSize(THUMB_W * 2, THUMB_H * 2), Qt.AspectRatioMode.KeepAspectRatio))
        img = r.read()
        return None if img.isNull() else img

    def run(self):
        while not self.service._stop:
            job = self.service._next_job()
            if job is None:
                time.sleep(0.05)
                continue
            path, size, mtime = job
            key = _cache_key(path, size, mtime)
            out = os.path.join(self.service.dir, key + ".jpg")
            dur = 0.0
            kind = core.kind_of(path)
            img = None
            if kind == core.VIDEO:
                img, dur = self._video_frame(path)
            elif kind == core.IMAGE:
                img = self._image(path)
            if img is not None:
                img = img.scaled(THUMB_W, THUMB_H, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation)
                x = max(0, (img.width() - THUMB_W) // 2)
                y = max(0, (img.height() - THUMB_H) // 2)
                img = img.copy(x, y, THUMB_W, THUMB_H)
                img.save(out, "JPG", 85)
                self.service._remember(key, dur)
                self.done.emit(path, out, dur)
            else:
                self.service._failed.add(key)
                self.done.emit(path, "", dur)
        if self._player is not None:
            try:
                self._player.terminate()
            except Exception:
                pass


class ThumbnailService(QObject):
    ready = Signal(str, str, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.dir = os.path.join(core.cache_dir(), "thumbs")
        os.makedirs(self.dir, exist_ok=True)
        self._durations = core.JsonStore(os.path.join(core.cache_dir(), "durations.json"), {})
        self._lock = threading.Lock()
        self._queue: list[tuple[str, int, float]] = []
        self._failed: set[str] = set()
        self._stop = False
        self._dirty = 0
        self._worker = _Worker(self)
        self._worker.done.connect(self.ready)
        self._worker.start(QThread.Priority.LowPriority)

    def cached(self, path: str, size: int, mtime: float) -> str | None:
        f = os.path.join(self.dir, _cache_key(path, size, mtime) + ".jpg")
        return f if os.path.exists(f) else None

    def duration(self, path: str, size: int, mtime: float) -> float:
        return float(self._durations.data.get(_cache_key(path, size, mtime), 0) or 0)

    def request(self, path: str, size: int, mtime: float):
        key = _cache_key(path, size, mtime)
        if key in self._failed:
            return
        with self._lock:
            job = (path, size, mtime)
            if job in self._queue:
                self._queue.remove(job)
            self._queue.append(job)  # 나중에 요청한 것(지금 보이는 것)부터

    def clear_queue(self):
        with self._lock:
            self._queue.clear()

    def _next_job(self):
        with self._lock:
            return self._queue.pop() if self._queue else None

    def _remember(self, key: str, dur: float):
        if dur > 0:
            self._durations.data[key] = round(dur, 1)
            self._dirty += 1
            if self._dirty >= 10:
                self.flush()

    def flush(self):
        self._dirty = 0
        self._durations.save()

    def shutdown(self):
        self._stop = True
        self.clear_queue()
        self._worker.wait(3000)
        self.flush()
