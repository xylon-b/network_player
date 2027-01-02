"""화면과 상관없는 부분: 파일 종류, 정렬, 저장소(설정/이어보기/좋아요), 셔플.

여기 있는 코드는 Qt 없이도 돌아가서 test_core.py로 바로 시험할 수 있다.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field

APP_NAME = "NetworkPlayerPC"
APP_TITLE = "네트워크 플레이어"
APP_VERSION = "1.0.0"

VIDEO_EXT = {
    "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "ts", "m2ts", "mts",
    "mpg", "mpeg", "3gp", "rmvb", "rm", "asf", "vob", "ogv", "divx", "f4v", "tp", "trp",
}
AUDIO_EXT = {"mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "ape", "alac"}
IMAGE_EXT = {"jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "avif", "tif", "tiff"}
SUBTITLE_EXT = {"smi", "srt", "ass", "ssa", "sub", "vtt", "sup", "idx"}

VIDEO, AUDIO, IMAGE, FOLDER, OTHER = "video", "audio", "image", "folder", "other"


def ext_of(name: str) -> str:
    _, dot, ext = name.rpartition(".")
    return ext.lower() if dot else ""


def kind_of(name: str) -> str:
    e = ext_of(name)
    if e in VIDEO_EXT:
        return VIDEO
    if e in AUDIO_EXT:
        return AUDIO
    if e in IMAGE_EXT:
        return IMAGE
    return OTHER


def is_playable(name: str) -> bool:
    return kind_of(name) in (VIDEO, AUDIO, IMAGE)


_num_re = re.compile(r"(\d+)")


def natural_key(name: str):
    """'2화' 가 '10화' 보다 앞에 오도록 숫자는 숫자로 비교한다."""
    parts = _num_re.split(name.lower())
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p != ""]


def fmt_time(seconds: float | None) -> str:
    if seconds is None or seconds != seconds or seconds < 0:
        seconds = 0
    s = int(seconds)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_size(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.0f}{unit}" if unit in ("B", "KB") else f"{size:.1f}{unit}"
        size /= 1024
    return f"{n}B"


def norm_key(path: str) -> str:
    """기록/좋아요의 키. 윈도우는 대소문자를 가리지 않으니 소문자로 맞춘다."""
    return os.path.normcase(os.path.normpath(path)).lower()


# ---------------------------------------------------------------- 폴더 목록

@dataclass
class Entry:
    path: str
    name: str
    kind: str
    size: int = 0
    mtime: float = 0.0

    @property
    def is_dir(self) -> bool:
        return self.kind == FOLDER


SORT_NAME, SORT_DATE, SORT_SIZE = "name", "date", "size"


def list_folder(path: str, show_all: bool = False) -> list[Entry]:
    """폴더 안의 하위 폴더와 재생할 수 있는 파일. 공유 폴더(\\\\PC\\공유)도 그대로 된다."""
    out: list[Entry] = []
    with os.scandir(path) as it:
        for de in it:
            name = de.name
            if name.startswith(".") or name.lower() in ("$recycle.bin", "system volume information", "thumbs.db"):
                continue
            try:
                if de.is_dir():
                    st = de.stat()
                    out.append(Entry(de.path, name, FOLDER, 0, st.st_mtime))
                    continue
                k = kind_of(name)
                if k == OTHER and not show_all:
                    continue
                st = de.stat()
                out.append(Entry(de.path, name, k, st.st_size, st.st_mtime))
            except OSError:
                continue
    return out


def sort_entries(entries: list[Entry], mode: str = SORT_NAME, descending: bool = False) -> list[Entry]:
    if mode == SORT_DATE:
        key = lambda e: (e.mtime, natural_key(e.name))
    elif mode == SORT_SIZE:
        key = lambda e: (e.size, natural_key(e.name))
    else:
        key = lambda e: natural_key(e.name)
    folders = sorted((e for e in entries if e.is_dir), key=key, reverse=descending)
    files = sorted((e for e in entries if not e.is_dir), key=key, reverse=descending)
    return folders + files


def search_tree(root: str, query: str, stop: threading.Event | None = None, limit: int = 2000):
    """하위 폴더까지 이름으로 찾기. 공유 폴더는 느릴 수 있어 하나씩 내보낸다."""
    q = query.lower().strip()
    if not q:
        return
    found = 0
    stack = [root]
    while stack:
        if stop is not None and stop.is_set():
            return
        cur = stack.pop()
        try:
            entries = list_folder(cur)
        except OSError:
            continue
        for e in sort_entries(entries):
            if e.is_dir:
                stack.append(e.path)
            if q in e.name.lower():
                found += 1
                yield e
                if found >= limit:
                    return


def subtitle_files_for(video_path: str) -> list[str]:
    """같은 폴더의 '영상이름*.smi/.srt...' 자막. mpv의 자동 자막(fuzzy)이 못 잡는 경우 대비."""
    folder, name = os.path.split(video_path)
    base = name.rsplit(".", 1)[0].lower()
    out = []
    try:
        for n in os.listdir(folder):
            if ext_of(n) in SUBTITLE_EXT and n.lower().startswith(base):
                out.append(os.path.join(folder, n))
    except OSError:
        pass
    return sorted(out, key=natural_key)


# ---------------------------------------------------------------- 저장소

def data_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def cache_dir() -> str:
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or data_dir()
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    d = os.path.join(base, APP_NAME)
    os.makedirs(d, exist_ok=True)
    return d


class JsonStore:
    """작은 JSON 파일 하나. 쓰기는 임시 파일에 쓴 뒤 바꿔치기해서 깨지지 않게 한다."""

    def __init__(self, path: str, default):
        self.path = path
        self._lock = threading.RLock()
        self.data = default
        try:
            with open(path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, type(default)):
                self.data = loaded
        except (OSError, ValueError):
            pass

    def save(self):
        with self._lock:
            d = os.path.dirname(self.path)
            os.makedirs(d, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self.data, f, ensure_ascii=False, indent=1)
                os.replace(tmp, self.path)
            except OSError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass


DEFAULT_SETTINGS = {
    "volume": 80,
    "muted": False,
    "resume": True,            # 이어보기
    "seek_small": 5,           # ← →
    "seek_big": 30,            # Ctrl + ← →
    "hwdec": "auto-safe",      # auto-safe / no
    "single_instance": True,   # 파일을 또 열면 떠 있는 창에서 재생
    "view": "grid",            # grid / list
    "sort": SORT_NAME,
    "sort_desc": False,
    "shuffle": False,
    "repeat": "off",           # off / one / all
    "sub_scale": 1.0,
    "auto_next": True,
    "ontop": "never",          # never / playing / always
    "screenshot_dir": "",
    "places": [],              # [{"name":..., "path":...}] 사이드바에 고정한 폴더
    "likes_roots": [],         # 좋아요 파일이 있는 로컬/드라이브 폴더 (이 PC가 공유하는 폴더 등)
    "last_folder": "",
    "geometry": "",
    "image_seconds": 0,        # 사진 슬라이드쇼 간격(0이면 끔)
    "max_volume": 130,
}


class Settings(JsonStore):
    def __init__(self, path: str | None = None):
        super().__init__(path or os.path.join(data_dir(), "settings.json"), {})
        for k, v in DEFAULT_SETTINGS.items():
            self.data.setdefault(k, v if not isinstance(v, list) else list(v))

    def __getitem__(self, k):
        return self.data.get(k, DEFAULT_SETTINGS.get(k))

    def __setitem__(self, k, v):
        self.data[k] = v
        self.save()


@dataclass
class WatchRecord:
    position: float = 0.0
    duration: float = 0.0
    play_count: int = 0
    last_played: float = 0.0


class History(JsonStore):
    """이어보기 위치와 시청 횟수. 키는 전체 경로(소문자)."""

    MAX = 5000

    def __init__(self, path: str | None = None):
        super().__init__(path or os.path.join(data_dir(), "history.json"), {})

    def get(self, path: str) -> WatchRecord:
        r = self.data.get(norm_key(path))
        if not isinstance(r, dict):
            return WatchRecord()
        return WatchRecord(
            float(r.get("pos", 0)), float(r.get("dur", 0)), int(r.get("count", 0)), float(r.get("t", 0))
        )

    def resume_position(self, path: str) -> float:
        """처음 10초 안이거나 끝나기 15초 전 이후면 처음부터."""
        r = self.get(path)
        if r.position < 10:
            return 0.0
        if r.duration > 0 and r.position > r.duration - 15:
            return 0.0
        return r.position

    def update(self, path: str, position: float, duration: float, counted: bool = False):
        k = norm_key(path)
        r = self.data.get(k) if isinstance(self.data.get(k), dict) else {}
        r["pos"] = round(max(0.0, position), 1)
        if duration and duration > 0:
            r["dur"] = round(duration, 1)
        if counted:
            r["count"] = int(r.get("count", 0)) + 1
        r["t"] = time.time()
        r["path"] = path
        self.data[k] = r
        if len(self.data) > self.MAX:
            old = sorted(self.data.items(), key=lambda kv: kv[1].get("t", 0) if isinstance(kv[1], dict) else 0)
            for key, _ in old[: len(self.data) - self.MAX]:
                del self.data[key]
        self.save()

    def recent(self, n: int = 200) -> list[str]:
        items = [v for v in self.data.values() if isinstance(v, dict) and v.get("path")]
        items.sort(key=lambda v: v.get("t", 0), reverse=True)
        return [v["path"] for v in items[:n]]

    def progress(self, path: str) -> float:
        r = self.get(path)
        if r.duration <= 0:
            return 0.0
        return max(0.0, min(1.0, r.position / r.duration))

    def forget(self, path: str):
        self.data.pop(norm_key(path), None)
        self.save()

    def rename(self, old: str, new: str):
        r = self.data.pop(norm_key(old), None)
        if isinstance(r, dict):
            r["path"] = new
            self.data[norm_key(new)] = r
            self.save()


def like_key(path: str, is_dir: bool = False) -> str:
    """좋아요를 맞춰 보는 키 (휴대폰/TV 앱과 같은 규칙, docs/shared-likes.md).

    소문자, 구분자는 '\\', 앞뒤 '\\'는 떼고, 폴더는 'dir|' 접두사, 파일은 확장자를 뺀다.
    PC에서 영상.mkv 를 영상.mp4 로 다시 인코딩해도 같은 좋아요로 본다.
    """
    p = path.replace("/", "\\").strip("\\").lower()
    if is_dir:
        return "dir|" + p
    name = p.rsplit("\\", 1)[-1]
    dot = name.rfind(".")
    return p[: len(p) - (len(name) - dot)] if dot > 0 else p


def _now_ms() -> int:
    return int(time.time() * 1000)


class Favorites(JsonStore):
    """좋아요한 파일/폴더.

    {"likes": {키: {"path", "dir", "added"(ms)}}, "removed": {키: ms}}
    removed 는 좋아요를 끈 기록. 공유 폴더 좋아요 파일과 합칠 때 예전 목록이 되살아나지 않게 남긴다.
    """

    REMOVED_KEEP_MS = 183 * 86400 * 1000  # 반년

    def __init__(self, path: str | None = None):
        super().__init__(path or os.path.join(data_dir(), "favorites.json"), {})
        self.listeners: list = []   # fn(path) : 좋아요가 바뀔 때
        if "likes" not in self.data or not isinstance(self.data.get("likes"), dict):
            # 예전 형식 {전체경로 소문자: {"path", "t"(초)}} 옮기기
            likes = {}
            for v in list(self.data.values()):
                if isinstance(v, dict) and v.get("path"):
                    d = not is_playable(v["path"])
                    likes[like_key(v["path"], d)] = {"path": v["path"], "dir": d, "added": int(float(v.get("t", 0)) * 1000)}
            self.data = {"likes": likes, "removed": {}}
            if likes:
                self.save()
        self.data.setdefault("removed", {})

    @property
    def likes(self) -> dict:
        return self.data["likes"]

    @property
    def removed(self) -> dict:
        return self.data["removed"]

    def contains(self, path: str, is_dir: bool = False) -> bool:
        return like_key(path, is_dir) in self.likes

    def set(self, path: str, liked: bool, is_dir: bool = False, at: int | None = None, notify: bool = True):
        k = like_key(path, is_dir)
        at = at or _now_ms()
        with self._lock:
            if liked:
                self.likes[k] = {"path": path, "dir": is_dir, "added": at}
                self.removed.pop(k, None)
            elif k in self.likes:
                del self.likes[k]
                self.removed[k] = at
            else:
                return
            self.save()
        if notify:
            for fn in list(self.listeners):
                fn(path)

    def toggle(self, path: str, is_dir: bool = False) -> bool:
        liked = not self.contains(path, is_dir)
        self.set(path, liked, is_dir)
        return liked

    def paths(self) -> list[str]:
        items = [v for v in list(self.likes.values()) if isinstance(v, dict) and v.get("path")]
        items.sort(key=lambda v: v.get("added", 0), reverse=True)
        return [v["path"] for v in items]

    def rename(self, old: str, new: str, is_dir: bool = False):
        k = like_key(old, is_dir)
        r = self.likes.get(k)
        if isinstance(r, dict):
            if like_key(new, is_dir) != k:
                self.set(old, False, is_dir, notify=False)
            self.set(new, True, is_dir, at=int(r.get("added", 0)) or None)

    def forget(self, path: str, is_dir: bool = False):
        self.set(path, False, is_dir)

    def prune(self, now_ms: int | None = None):
        cut = (now_ms or _now_ms()) - self.REMOVED_KEEP_MS
        with self._lock:
            for k in [k for k, t in self.removed.items() if t < cut]:
                del self.removed[k]


# ---------------------------------------------------------------- 공유 폴더 좋아요 파일

SHARED_LIKES_FILE = ".networkplayer_likes.json"


def parse_shared_likes(text: str) -> tuple[dict, dict]:
    """→ (likes {키: {"path","dir","added"}}, removed {키: ms})"""
    o = json.loads(text) if text.strip() else {}
    likes: dict = {}
    for x in o.get("likes") or []:
        if not isinstance(x, dict) or not x.get("path"):
            continue
        d = bool(x.get("dir"))
        added = int(x.get("added") or 0)
        k = like_key(x["path"], d)
        if likes.get(k, {}).get("added", -1) < added:
            likes[k] = {"path": x["path"], "dir": d, "added": added}
    removed: dict = {}
    for x in o.get("removed") or []:
        if isinstance(x, dict) and x.get("key"):
            removed[x["key"]] = max(removed.get(x["key"], 0), int(x.get("at") or 0))
    return likes, removed


def write_shared_likes(likes: dict, removed: dict) -> str:
    return json.dumps({
        "format": "networkplayer-likes",
        "version": 1,
        "likes": [{"path": v["path"], "dir": v["dir"], "added": v["added"]}
                  for v in sorted(likes.values(), key=lambda v: v["path"].lower())],
        "removed": [{"key": k, "at": removed[k]} for k in sorted(removed)],
    }, ensure_ascii=False, indent=2)


def merge_likes(local: dict, local_removed: dict, remote: dict, remote_removed: dict) -> tuple[dict, dict]:
    """키마다 가장 최근 일(켬/끔)이 이긴다. 켬과 끔이 같은 시각이면 켬."""
    likes, removed = {}, {}
    for k in set(local) | set(local_removed) | set(remote) | set(remote_removed):
        cands = [x for x in (local.get(k), remote.get(k)) if x]
        add = max(cands, key=lambda x: x["added"]) if cands else None
        gone = max(local_removed.get(k, 0), remote_removed.get(k, 0))
        if add is not None and add["added"] >= gone:
            base = local.get(k) or add  # 이 기기의 경로가 더 정확하다 (다시 인코딩 뒤 확장자가 바뀌었을 수 있음)
            likes[k] = {"path": base["path"], "dir": base["dir"], "added": add["added"]}
        elif gone > 0:
            removed[k] = gone
    return likes, removed


class VideoSettings(JsonStore):
    """영상마다 기억하는 화면 설정 (회전, 화면비, 확대). 휴대폰 앱과 같은 기능."""

    def __init__(self, path: str | None = None):
        super().__init__(path or os.path.join(data_dir(), "video_settings.json"), {})

    def get(self, path: str) -> dict:
        v = self.data.get(norm_key(path))
        return dict(v) if isinstance(v, dict) else {}

    def set(self, path: str, **values):
        k = norm_key(path)
        cur = self.data.get(k) if isinstance(self.data.get(k), dict) else {}
        for name, val in values.items():
            if val is None:
                cur.pop(name, None)
            else:
                cur[name] = val
        if cur:
            self.data[k] = cur
        else:
            self.data.pop(k, None)
        self.save()


# ---------------------------------------------------------------- 셔플 (휴대폰 앱의 SmartShuffle과 같은 규칙)

EVEN, LESS_WATCHED, OFTEN_WATCHED = "even", "less", "often"
BIAS_LABELS = {EVEN: "골고루 무작위", LESS_WATCHED: "덜 본 영상 위주", OFTEN_WATCHED: "자주 본 영상 위주"}


@dataclass
class ShuffleOptions:
    min_minutes: int = 0
    only_unwatched: bool = False
    bias: str = EVEN


def smart_shuffle(paths: list[str], history: History, options: ShuffleOptions | None = None,
                  rng: random.Random | None = None, now: float | None = None) -> list[str]:
    options = options or ShuffleOptions()
    rng = rng or random.Random()
    now = time.time() if now is None else now
    keyed = []
    for p in paths:
        r = history.get(p)
        if options.min_minutes > 0 and r.duration < options.min_minutes * 60:
            continue
        if options.only_unwatched and r.play_count > 0:
            continue
        if options.bias == LESS_WATCHED:
            days = 30.0 if r.last_played == 0 else min(30.0, (now - r.last_played) / 86400)
            w = (1.0 + days / 10.0) / (1.0 + r.play_count)
        elif options.bias == OFTEN_WATCHED:
            w = 1.0 + r.play_count * 2.0
        else:
            w = 1.0
        # 가중 무작위 정렬 (Efraimidis–Spirakis)
        keyed.append((rng.random() ** (1.0 / w), p))
    keyed.sort(key=lambda t: t[0], reverse=True)
    return [p for _, p in keyed]


# ---------------------------------------------------------------- 재생 목록

@dataclass
class Playlist:
    items: list[str] = field(default_factory=list)
    index: int = 0
    shuffle: bool = False
    repeat: str = "off"  # off / one / all
    _order: list[int] = field(default_factory=list)

    def __post_init__(self):
        self._rebuild()

    def _rebuild(self, rng: random.Random | None = None):
        self._order = list(range(len(self.items)))
        if self.shuffle and self.items:
            rng = rng or random.Random()
            rest = [i for i in self._order if i != self.index]
            rng.shuffle(rest)
            self._order = [self.index] + rest

    def set_shuffle(self, on: bool, rng: random.Random | None = None):
        self.shuffle = on
        self._rebuild(rng)

    @property
    def current(self) -> str | None:
        return self.items[self.index] if 0 <= self.index < len(self.items) else None

    def _step(self, delta: int, wrap: bool) -> int | None:
        if not self.items:
            return None
        pos = self._order.index(self.index) if self.index in self._order else 0
        nxt = pos + delta
        if 0 <= nxt < len(self._order):
            return self._order[nxt]
        if wrap:
            return self._order[nxt % len(self._order)]
        return None

    def next_index(self, auto: bool = False) -> int | None:
        """auto=True 는 영상이 끝나서 넘어가는 경우 (한 곡 반복/전체 반복 반영)."""
        if auto and self.repeat == "one":
            return self.index
        return self._step(1, wrap=(self.repeat == "all") or not auto)

    def prev_index(self) -> int | None:
        return self._step(-1, wrap=True)

    def go(self, index: int | None) -> str | None:
        if index is None or not (0 <= index < len(self.items)):
            return None
        self.index = index
        return self.items[index]

    def remove(self, path: str):
        k = norm_key(path)
        for i, p in enumerate(self.items):
            if norm_key(p) == k:
                del self.items[i]
                if i < self.index:
                    self.index -= 1
                self.index = max(0, min(self.index, len(self.items) - 1))
                self._rebuild()
                return


def playlist_for(path: str, entries: list[Entry] | None = None) -> Playlist:
    """파일 하나를 열면 같은 폴더의 같은 종류(영상/사진) 파일로 재생 목록을 만든다."""
    folder = os.path.dirname(path)
    want = kind_of(path)
    if want == AUDIO:
        want_set = {AUDIO}
    elif want == IMAGE:
        want_set = {IMAGE}
    else:
        want_set = {VIDEO}
    try:
        entries = entries if entries is not None else list_folder(folder)
    except OSError:
        entries = []
    files = [e.path for e in sort_entries(entries) if e.kind in want_set]
    k = norm_key(path)
    idx = next((i for i, p in enumerate(files) if norm_key(p) == k), None)
    if idx is None:
        files.insert(0, path)
        idx = 0
    return Playlist(files, idx)


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def is_nan(x) -> bool:
    return isinstance(x, float) and math.isnan(x)
