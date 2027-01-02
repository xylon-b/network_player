"""공유 폴더 좋아요 파일(.networkplayer_likes.json)로 휴대폰/TV 앱과 좋아요를 같이 쓴다.

형식과 규칙은 저장소의 docs/shared-likes.md. 공유 폴더(\\\\PC\\공유) 맨 위의 숨김 파일을 읽고,
이 PC의 좋아요와 합친 뒤(항목마다 가장 최근 켬/끔이 이긴다), 달라졌으면 다시 쓴다.
"""
from __future__ import annotations

import os
import sys
import threading
import time

from PySide6.QtCore import QObject, Signal

from . import core
from .smb import unc_share_root

MIN_INTERVAL = 60.0   # 같은 공유 폴더는 1분에 한 번만 (좋아요를 바꿨을 때는 바로)
DEBOUNCE = 1.5


def _root_key(root: str) -> str:
    return root.replace("/", "\\").strip("\\").lower()


def _path_key(path: str) -> str:
    return path.replace("/", "\\").strip("\\").lower()


def _split(favorites: core.Favorites, root: str):
    """이 공유 폴더(맨 위 = root)에 속한 좋아요/끈 기록을 공유 파일 키로 바꿔서 돌려준다."""
    rk = _root_key(root)
    likes, removed, full_of = {}, {}, {}
    for full_key, v in list(favorites.likes.items()):
        path = v.get("path", "")
        pk = _path_key(path)
        if not pk.startswith(rk + "\\"):
            continue
        rel = path.replace("/", "\\").strip("\\")[len(rk) + 1:].strip("\\")
        if not rel:
            continue
        k = core.like_key(rel, bool(v.get("dir")))
        likes[k] = {"path": rel, "dir": bool(v.get("dir")), "added": int(v.get("added", 0))}
        full_of[k] = full_key
    for full_key, at in list(favorites.removed.items()):
        if full_key.startswith("dir|" + rk + "\\"):
            removed["dir|" + full_key[len("dir|" + rk + "\\"):]] = int(at)
        elif full_key.startswith(rk + "\\"):
            removed[full_key[len(rk) + 1:]] = int(at)
    return likes, removed, full_of


def likes_file(root: str) -> str:
    return root.rstrip("\\/") + ("\\" if root.startswith("\\\\") else os.sep) + core.SHARED_LIKES_FILE


def find_root(path: str) -> str | None:
    """좋아요 파일을 둘 '공유 폴더 맨 위'를 찾는다.

    \\\\PC\\공유\\... 는 공유 이름까지. 그 밖의 경로(이 PC가 공유하는 D:\\영상, 네트워크 드라이브 Z:\\ 등)는
    위로 올라가며 .networkplayer_likes.json 이 있는 폴더를 찾는다. 폰이 이 PC의 공유 폴더에 쓴 파일을
    PC에서는 로컬 경로로 보게 되기 때문.
    """
    unc = unc_share_root(path)
    if unc:
        return unc
    cur = os.path.abspath(path)
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    for _ in range(40):
        if os.path.exists(os.path.join(cur, core.SHARED_LIKES_FILE)):
            return cur
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            return None
        cur = parent
    return None


def _set_hidden(path: str):
    if sys.platform == "win32":
        import ctypes
        attrs = ctypes.windll.kernel32.GetFileAttributesW(path)
        if attrs != -1 and attrs != 0xFFFFFFFF:
            ctypes.windll.kernel32.SetFileAttributesW(path, attrs | 0x2)  # FILE_ATTRIBUTE_HIDDEN


def read_file(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8-sig") as f:
            return f.read()
    except FileNotFoundError:
        return None


def write_file(path: str, text: str):
    """숨김 파일은 윈도우에서 'w'(새로 만들기)로 열면 거부된다. 있으면 'r+'로 열어 덮어쓴다."""
    data = text.encode("utf-8")
    if os.path.exists(path):
        with open(path, "r+b") as f:
            f.write(data)
            f.truncate()
    else:
        with open(path, "xb") as f:
            f.write(data)
    _set_hidden(path)


def sync_share(favorites: core.Favorites, root: str) -> bool:
    """공유 폴더 하나를 맞춘다. 이 PC 좋아요가 바뀌었으면 True. 실패하면 OSError/ValueError."""
    file = likes_file(root)
    text = read_file(file)
    try:
        remote, remote_removed = core.parse_shared_likes(text) if text else ({}, {})
    except ValueError:
        remote, remote_removed = {}, {}  # 깨진 파일은 빈 것으로 보고 다시 쓴다
    with favorites._lock:
        local, local_removed, full_of = _split(favorites, root)
        likes, removed = core.merge_likes(local, local_removed, remote, remote_removed)
        changed_local = False
        base = root.rstrip("\\/")
        sep = "\\" if root.startswith("\\\\") or "\\" in root else os.sep
        for k, v in likes.items():
            if k not in local:
                rel = v["path"].replace("/", "\\").strip("\\")
                favorites.set(base + sep + rel.replace("\\", sep), True, v["dir"], at=v["added"] or 1, notify=False)
                changed_local = True
        for k in local:
            if k not in likes:
                v = local[k]
                favorites.set(base + sep + v["path"].replace("\\", sep), False, v["dir"],
                              at=removed.get(k) or None, notify=False)
                changed_local = True
        rk = _root_key(root)
        for k, at in removed.items():
            full = ("dir|" + rk + "\\" + k[4:]) if k.startswith("dir|") else (rk + "\\" + k)
            if favorites.removed.get(full, 0) < at:
                favorites.removed[full] = at
        favorites.save()
    if text is None or (likes, removed) != (remote, remote_removed):
        try:
            write_file(file, core.write_shared_likes(likes, removed))
        except OSError:
            pass  # 읽기 전용 공유 폴더면 읽기만 한다
    return changed_local


class SharedLikes(QObject):
    changed = Signal()   # 다른 기기의 좋아요가 들어왔다

    def __init__(self, favorites: core.Favorites, settings: core.Settings, parent=None):
        super().__init__(parent)
        self.favorites, self.settings = favorites, settings
        self._lock = threading.Lock()
        self._last: dict[str, float] = {}
        self._timers: dict[str, threading.Timer] = {}
        self._roots: dict[str, str] = {}
        self._root_cache: dict[str, str | None] = {}
        favorites.listeners.append(self._on_local_change)

    def known_roots(self) -> list[str]:
        roots = dict(self._roots)
        for r in self.settings["likes_roots"] or []:
            roots.setdefault(_root_key(r), r)
        for p in [x.get("path", "") for x in (self.settings["places"] or [])] + self.favorites.paths():
            r = unc_share_root(p)
            if r:
                roots.setdefault(_root_key(r), r)
        return list(roots.values())

    def _remember_root(self, root: str):
        rk = _root_key(root)
        self._roots.setdefault(rk, root)
        if not root.startswith("\\\\"):
            saved = list(self.settings["likes_roots"] or [])
            if all(_root_key(r) != rk for r in saved):
                saved.append(root)
                self.settings["likes_roots"] = saved

    def _root_for(self, path: str) -> str | None:
        d = _path_key(path)
        if d in self._root_cache:
            return self._root_cache[d]
        r = find_root(path)
        self._root_cache[d] = r
        return r

    def _run(self, root: str):
        with self._lock:
            try:
                got = sync_share(self.favorites, root)
            except (OSError, ValueError):
                return
            self._last[_root_key(root)] = time.monotonic()
        if got:
            self.changed.emit()

    def sync_soon(self, path: str, force: bool = False):
        """이 경로가 속한 공유 폴더의 좋아요 파일과 맞춘다 (뒤에서, 1분에 한 번)."""
        def work():
            root = self._root_for(path)
            if not root:
                return
            rk = _root_key(root)
            self._remember_root(root)
            if not force and time.monotonic() - self._last.get(rk, -1e9) < MIN_INTERVAL:
                return
            self._last[rk] = time.monotonic()
            self._run(root)
        threading.Thread(target=work, daemon=True).start()

    def sync_all(self, force: bool = False):
        for r in self.known_roots():
            self.sync_soon(r, force)

    def _on_local_change(self, path: str):
        def schedule():
            root = self._root_for(path)
            if not root:
                return
            rk = _root_key(root)
            self._remember_root(root)
            t = self._timers.pop(rk, None)
            if t:
                t.cancel()
            t = threading.Timer(DEBOUNCE, self._run, args=(root,))
            t.daemon = True
            self._timers[rk] = t
            t.start()
        threading.Thread(target=schedule, daemon=True).start()
