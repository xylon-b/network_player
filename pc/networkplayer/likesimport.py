"""휴대폰 앱이 내보낸 좋아요목록.txt 를 읽어 PC 좋아요로 붙인다.

형식 (UTF-8, 탭 구분, '#' 줄은 설명, 첫 줄 '# networkplayer-likes-list 1'):
    공유폴더 UNC \\t 공유 기준 경로 \\t 파일 이름 \\t 길이(초, 모르면 0) \\t 크기(바이트, 모르면 0)
폴더는 파일 이름 칸이 비어 있고 경로가 '\\'로 끝난다.

찾는 순서: 경로 그대로 있으면 그것 → 없으면 고른 폴더 안에서 확장자를 뺀 이름이 같은 파일.
길이를 알면 ±2초(또는 1%) 안에 드는 것만, 여럿이면 같은 폴더 이름 → 경로 앞부분이 많이 겹치는 것 → 최신.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

from . import core

HEADER = "# networkplayer-likes-list"
LIST_FILE_NAME = "좋아요목록.txt"


@dataclass
class ListItem:
    unc: str
    rel: str          # 공유 기준 경로, 구분자 '\'
    name: str
    duration: float
    size: int
    is_dir: bool

    @property
    def label(self) -> str:
        return self.rel + ("\\" if self.is_dir else "")


@dataclass
class ImportResult:
    added: list[str] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def parse_list(text: str) -> list[ListItem]:
    items = []
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) < 2:
            continue
        cols += [""] * (5 - len(cols))
        unc, path, name, secs, size = (c.strip() for c in cols[:5])
        is_dir = path.endswith("\\") or path.endswith("/") or (not name and core.kind_of(path) == core.OTHER)
        rel = path.replace("/", "\\").strip("\\")
        if not rel:
            continue
        try:
            dur = float(secs or 0)
        except ValueError:
            dur = 0.0
        try:
            sz = int(size or 0)
        except ValueError:
            sz = 0
        items.append(ListItem(unc, rel, name or rel.rsplit("\\", 1)[-1], dur, sz, is_dir))
    return items


def _stem(name: str) -> str:
    n = name.lower()
    dot = n.rfind(".")
    return n[:dot] if dot > 0 else n


def _parts(path: str) -> list[str]:
    return [p for p in path.replace("/", "\\").lower().split("\\") if p]


class _Index:
    """폴더 트리 한 번 훑어서 이름으로 찾는 표."""

    def __init__(self, root: str, stop: threading.Event | None = None, progress=None):
        self.root = root
        self.files: dict[str, list[str]] = {}
        self.dirs: dict[str, list[str]] = {}
        n = 0
        for cur, dirnames, filenames in os.walk(root):
            if stop is not None and stop.is_set():
                break
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d.lower() not in
                           ("$recycle.bin", "system volume information")]
            for d in dirnames:
                self.dirs.setdefault(d.lower(), []).append(os.path.join(cur, d))
            for f in filenames:
                if core.is_playable(f):
                    self.files.setdefault(_stem(f), []).append(os.path.join(cur, f))
            n += 1
            if progress and n % 50 == 0:
                progress(f"폴더 훑는 중… {n}개")


def _duration_ok(want: float, got: float) -> bool:
    return abs(want - got) <= max(2.0, want * 0.01)


def pick(item: ListItem, candidates: list[str], root: str, duration_of=None) -> str | None:
    if not candidates:
        return None
    cands = list(dict.fromkeys(candidates))
    if not item.is_dir and item.size > 0:
        same_size = [c for c in cands if _size(c) == item.size]
        if len(same_size) == 1:
            return same_size[0]
        if same_size:
            cands = same_size
    if not item.is_dir and item.duration > 0 and duration_of is not None:
        known = [(c, duration_of(c)) for c in cands]
        ok = [c for c, d in known if d and d > 0 and _duration_ok(item.duration, d)]
        if ok:
            cands = ok
        elif any(d and d > 0 for _, d in known):
            return None  # 길이를 아는 후보가 모두 맞지 않으면 다른 영상이다
    want_parent = _parts(item.rel)[:-1]

    def score(c: str):
        rel = _parts(os.path.relpath(c, root)) if _under(c, root) else _parts(c)
        parent = rel[:-1]
        same_dir = 1 if parent and want_parent and parent[-1] == want_parent[-1] else 0
        common = 0
        for a, b in zip(parent, want_parent):
            if a != b:
                break
            common += 1
        try:
            mtime = os.path.getmtime(c)
        except OSError:
            mtime = 0
        return (same_dir, common, mtime)
    return max(cands, key=score)


def _size(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _under(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def _join(base: str, rel: str) -> str:
    sep = "\\" if base.startswith("\\\\") or "\\" in base else os.sep
    return base.rstrip("\\/") + sep + rel.replace("\\", sep)


def run_import(items: list[ListItem], favorites: core.Favorites, search_root: str, extra_bases: list[str] = (),
               duration_of=None, stop: threading.Event | None = None, progress=None) -> ImportResult:
    res = ImportResult()
    bases = [b for b in dict.fromkeys([search_root, *extra_bases]) if b]
    index: _Index | None = None
    chosen: set[str] = set()
    for i, item in enumerate(items):
        if stop is not None and stop.is_set():
            break
        if progress:
            progress(f"{i + 1} / {len(items)}  {item.name}")
        path = None
        # 1) 경로 그대로
        for base in bases + ([item.unc] if item.unc else []):
            p = _join(base, item.rel)
            try:
                if os.path.isdir(p) if item.is_dir else os.path.isfile(p):
                    path = p
                    break
            except OSError:
                continue
        # 2) 이름으로 찾기
        if path is None and search_root and os.path.isdir(search_root):
            if index is None:
                index = _Index(search_root, stop, progress)
            if item.is_dir:
                cands = index.dirs.get(item.rel.rsplit("\\", 1)[-1].lower(), [])
            else:
                cands = index.files.get(_stem(item.name), [])
            cands = [c for c in cands if core.norm_key(c) not in chosen]
            path = pick(item, cands, search_root, duration_of)
        if path is None:
            res.missing.append(item.label)
            continue
        chosen.add(core.norm_key(path))
        if favorites.contains(path, item.is_dir):
            res.already.append(path)
        else:
            favorites.set(path, True, item.is_dir)
            res.added.append(path)
    return res


class DurationProbe:
    """길이를 모르는 후보 영상의 길이를 mpv로 잠깐 열어 본다. 가져오기 스레드 안에서만 쓴다."""

    def __init__(self, known=None):
        self.known = known  # fn(path) -> float (썸네일/시청 기록에 있던 길이)
        self._p = None

    def __call__(self, path: str) -> float:
        if self.known is not None:
            d = self.known(path)
            if d and d > 0:
                return float(d)
        try:
            if self._p is None:
                import mpv
                self._p = mpv.MPV(vo="null", ao="null", audio="no", sid="no", pause=True, ytdl=False,
                                  load_scripts=False, config=False, terminal=False, osc=False,
                                  input_default_bindings=False)
            with self._p.prepare_and_wait_for_event("file_loaded", "end_file", timeout=10):
                self._p.loadfile(path)
            return float(self._p.duration or 0.0)
        except Exception:
            return 0.0

    def close(self):
        if self._p is not None:
            try:
                self._p.terminate()
            except Exception:
                pass
            self._p = None
