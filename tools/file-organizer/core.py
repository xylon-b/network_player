"""유사 이름 파일/폴더 정리의 핵심 로직 (화면 없이도 동작).

흐름: scan() -> find_groups() -> plan_moves() -> execute() / undo()
모든 이동은 실행 즉시 기록 파일(.jsonl)에 한 줄씩 남겨서, 중간에 끊겨도 되돌릴 수 있다.
파일 이름은 절대 바꾸지 않는다 (폰 앱의 썸네일·좋아요·시청기록이 파일 이름 기준이라서).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field

try:
    from rapidfuzz import fuzz, process  # 빠른 유사도 계산 (없으면 difflib로 대체)
except ImportError:  # pragma: no cover
    fuzz = process = None
    import difflib

VIDEO_EXT = {"mp4", "m4v", "mkv", "avi", "mov", "wmv", "flv", "webm", "ts", "m2ts", "mts",
             "mpg", "mpeg", "3gp", "rmvb", "rm", "asf", "vob", "ogv", "divx"}
PHOTO_EXT = {"jpg", "jpeg", "png", "gif", "bmp", "webp", "heic", "heif", "tif", "tiff"}
SUB_EXT = {"srt", "smi", "ass", "ssa", "vtt", "sub", "idx"}
MEDIA_EXT = VIDEO_EXT | PHOTO_EXT | SUB_EXT

SKIP_DIRS = {"$recycle.bin", "system volume information", "#recycle", "@eadir", ".thumbnails",
             "recycler", "$windows.~bt", "found.000"}

# 이름 비교 때 지우는 '잡음' 단어 (화질, 코덱, 출처 등)
NOISE = {
    "1080p", "720p", "480p", "360p", "2160p", "1440p", "4k", "8k", "uhd", "fhd", "hd", "sd",
    "x264", "x265", "h264", "h265", "hevc", "avc", "av1", "vp9", "aac", "ac3", "dts", "flac",
    "mp3", "10bit", "8bit", "hdr", "web", "dl", "webdl", "webrip", "bluray", "bdrip", "brrip",
    "dvdrip", "hdtv", "hdrip", "remux", "proper", "repack", "uncut", "korsub", "kor", "eng",
    "sub", "subs", "dub", "자막", "한글자막", "고화질", "저화질", "완결", "full", "final", "end",
    "final", "copy", "복사본", "사본",
}

# 이런 이름끼리는 묶지 않는다 (카메라 사진, '시즌 1' 같은 흔한 폴더 이름 등)
GENERIC = {
    "img", "image", "images", "dsc", "dscn", "dscf", "dcim", "pxl", "mvimg", "vid", "video", "videos",
    "mov", "movie", "movies", "photo", "photos", "picture", "pictures", "screenshot", "screenshots",
    "screenrecording", "kakaotalk", "kakaotalkphoto", "kakaotalkvideo", "camera", "snapchat",
    "스크린샷", "화면녹화", "사진", "동영상", "영상", "이미지", "카톡", "카카오톡",
    "season", "시즌", "disc", "disk", "cd", "dvd", "extras", "extra", "special", "specials", "featurettes",
    "sample", "samples", "subs", "subtitles", "자막", "newfolder", "새폴더", "기타", "etc", "misc",
    "download", "downloads", "다운로드", "temp", "tmp", "미분류", "백업", "backup", "untitled", "제목없음",
}

_BRACKETS = re.compile(r"\[[^\]]*\]|【[^】]*】|\([^)]*\)|\{[^}]*\}|（[^）]*）")
_EPISODE = re.compile(
    r"(?i)\bs\d{1,2}\s*e\d{1,4}\b|\bs\d{1,2}\b|\be(?:p|pi|pisode)?\s*\d{1,4}\b|"
    r"\d+\s*(?:화|회|부|편|기|탄|권|장|話|集)|第\s*\d+\s*[話话集回]|\bpart\s*\d+\b|\bcd\s*\d+\b|\bvol\.?\s*\d+\b|"
    r"\b(?:상|중|하|前|後|前編|後編)\b"
)
_NUMBER = re.compile(r"\d+")
_SEP = re.compile(r"[\s._\-–—~+,!#&'\"`=]+")


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def display_key(name: str) -> str:
    """사람이 볼 그룹 이름 (대소문자 유지). 예: '[XX] 진격의.거인.S01E03.1080p.mkv' -> '진격의 거인'"""
    base = _nfc(name)
    stem = base.rsplit(".", 1)[0] if "." in base and not base.startswith(".") else base
    s = _BRACKETS.sub(" ", stem)
    if not s.strip():
        s = stem
    s = _SEP.sub(" ", s)
    s = _EPISODE.sub(" ", s)
    words = [w for w in s.split() if w.lower() not in NOISE]
    s = " ".join(words)
    s = _NUMBER.sub(" ", s)  # 남은 숫자(회차, 날짜, 연도)도 지운다
    s = " ".join(w for w in s.split() if w.lower() not in NOISE)
    s = s.strip(" .")
    return s


def compare_key(name: str) -> str:
    """비교용 키: 소문자, 띄어쓰기 없음 ('진격의 거인'과 '진격의거인'을 같게)."""
    return display_key(name).lower().replace(" ", "")


@dataclass
class Item:
    path: str        # 전체 경로
    name: str        # 파일/폴더 이름
    parent: str      # 들어 있는 폴더
    is_dir: bool
    size: int = 0
    file_count: int = 0  # 폴더일 때 안에 든 파일 수


@dataclass
class Group:
    name: str                 # 보여줄 그룹 이름 (새 폴더 이름으로도 씀)
    items: list[Item]
    target: str = ""          # 모을 폴더 전체 경로
    target_exists: bool = False
    enabled: bool = True
    moves: list[tuple[str, str]] = field(default_factory=list)  # (원래 경로, 옮길 경로)
    conflicts: list[str] = field(default_factory=list)          # 같은 이름이 이미 있어 건너뛸 것

    @property
    def folders(self) -> int:
        return len({i.parent for i in self.items})


# ---------------------------------------------------------------- 스캔

def scan(root: str, mode: str = "files", media_only: bool = True, progress=None, cancel=None):
    """root 아래를 훑어서 Item 목록을 돌려준다.
    mode='files': 파일들, mode='folders': 폴더들 (root 자신은 제외)."""
    files: list[Item] = []
    folders: dict[str, Item] = {}
    count = 0
    stack = [root]
    while stack:
        if cancel and cancel():
            break
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            n = e.name
            if n.startswith(".") or n.lower() in SKIP_DIRS:
                continue
            try:
                if e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                    folders[e.path] = Item(e.path, n, d, True)
                elif e.is_file(follow_symlinks=False):
                    ext = n.rsplit(".", 1)[-1].lower() if "." in n else ""
                    if media_only and ext not in MEDIA_EXT:
                        if mode == "folders":
                            _bump(folders, d, root)
                        continue
                    count += 1
                    if mode == "files":
                        try:
                            size = e.stat(follow_symlinks=False).st_size
                        except OSError:
                            size = 0
                        files.append(Item(e.path, n, d, False, size))
                    else:
                        _bump(folders, d, root)
                    if progress and count % 200 == 0:
                        progress(count, d)
            except OSError:
                continue
    if progress:
        progress(count, "")
    if mode == "files":
        return files
    return list(folders.values())


def _bump(folders, d, root):
    if d != root and d in folders:
        folders[d].file_count += 1


# ---------------------------------------------------------------- 그룹 찾기

class _UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[b] = a


def similarity(a: str, b: str) -> float:
    if fuzz:
        return fuzz.ratio(a, b)
    return difflib.SequenceMatcher(None, a, b).ratio() * 100


def find_groups(items: list[Item], threshold: int = 85, min_len: int = 2) -> list[Group]:
    """이름이 비슷한 것끼리 묶는다. 같은 비교키는 무조건 한 그룹, 키끼리는 유사도 threshold 이상이면 묶음."""
    by_key: dict[str, list[Item]] = defaultdict(list)
    for it in items:
        k = compare_key(it.name)
        if len(k) >= min_len and k not in GENERIC:
            by_key[k].append(it)
    keys = list(by_key)
    uf = _UF(len(keys))
    # 너무 짧은 키(3글자 이하)는 정확히 같을 때만 묶는다 — 'ab'와 'ac' 같은 오탐 방지
    long_idx = [i for i, k in enumerate(keys) if len(k) > 3]
    long_keys = [keys[i] for i in long_idx]
    if fuzz and long_keys:
        # 키마다 나머지 키 전체와 비교 (rapidfuzz가 C로 계산해서 수천 개도 몇 초면 끝남)
        for a, k in enumerate(long_keys):
            for _, _, b in process.extract(k, long_keys, scorer=fuzz.ratio, score_cutoff=threshold, limit=None):
                if b > a:
                    uf.union(long_idx[a], long_idx[b])
    else:
        # 대체 경로: 첫 글자가 같은 것끼리만 비교 (느린 difflib용)
        buckets = defaultdict(list)
        for i in long_idx:
            buckets[keys[i][:1]].append(i)
        for idxs in buckets.values():
            for x in range(len(idxs)):
                for y in range(x + 1, len(idxs)):
                    if similarity(keys[idxs[x]], keys[idxs[y]]) >= threshold:
                        uf.union(idxs[x], idxs[y])
    clusters: dict[int, list[str]] = defaultdict(list)
    for i, k in enumerate(keys):
        clusters[uf.find(i)].append(k)
    groups = []
    for ks in clusters.values():
        members = [it for k in ks for it in by_key[k]]
        if len(members) < 2:
            continue
        names = Counter(display_key(it.name) for it in members)
        name = _safe_folder_name(names.most_common(1)[0][0])
        groups.append(Group(name=name, items=sorted(members, key=lambda i: i.path.lower())))
    groups.sort(key=lambda g: (-len(g.items), g.name.lower()))
    return groups


_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _safe_folder_name(s: str) -> str:
    s = _BAD.sub(" ", s).strip(" .")
    return " ".join(s.split()) or "정리됨"


# ---------------------------------------------------------------- 계획 세우기

def choose_target(group: Group, root: str, all_dirs: list[str], threshold: int, mode: str) -> None:
    """모을 폴더를 고른다.
    파일 모드: 이름이 그룹과 비슷한 기존 폴더가 있으면 그곳(그룹 파일이 많이 든 곳 우선), 없으면 root\\그룹이름 새로 만듦.
    폴더 모드: 비슷한 폴더 중 파일이 가장 많은 폴더로 나머지 폴더 내용을 합친다."""
    key = compare_key(group.name)
    if mode == "folders":
        best = max(group.items, key=lambda i: (i.file_count, -len(i.path)))
        group.target, group.target_exists = best.path, True
        return
    counts = Counter(i.parent for i in group.items)
    best, best_score = None, -1.0
    for d in all_dirs:
        if d == root:
            continue
        dk = compare_key(os.path.basename(d))
        if len(dk) < 2:
            continue
        sc = 100.0 if dk == key else similarity(dk, key)
        if sc >= threshold:
            score = (counts.get(d, 0), sc, -len(d))
            if best is None or score > best_score:
                best, best_score = d, score
    if best:
        group.target, group.target_exists = best, True
        group.name = os.path.basename(best)
    else:
        group.target = os.path.join(root, group.name)
        group.target_exists = os.path.isdir(group.target)


def plan_moves(group: Group, mode: str) -> None:
    """group.target 기준으로 실제 이동 목록을 만든다. 이름이 겹치면 이동하지 않고 conflicts에 넣는다."""
    group.moves, group.conflicts = [], []
    target = group.target
    taken = set()
    if os.path.isdir(target):
        try:
            taken = {n.lower() for n in os.listdir(target)}
        except OSError:
            pass
    if mode == "files":
        for it in group.items:
            if _same(it.parent, target):
                continue
            if it.name.lower() in taken:
                group.conflicts.append(it.path)
                continue
            taken.add(it.name.lower())
            group.moves.append((it.path, os.path.join(target, it.name)))
    else:
        for it in group.items:
            if _same(it.path, target):
                continue
            if _inside(target, it.path) or _inside(it.path, target):
                continue  # 서로 안에 든 폴더는 건드리지 않음
            try:
                children = os.listdir(it.path)
            except OSError:
                continue
            for c in children:
                if c.lower() in taken:
                    group.conflicts.append(os.path.join(it.path, c))
                    continue
                taken.add(c.lower())
                group.moves.append((os.path.join(it.path, c), os.path.join(target, c)))


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p))


def _same(a: str, b: str) -> bool:
    return _norm(a) == _norm(b)


def _inside(child: str, parent: str) -> bool:
    c, p = _norm(child), _norm(parent)
    return c != p and c.startswith(p.rstrip(os.sep) + os.sep)


def build_plan(items, root, mode, threshold, scattered_only=True):
    """그룹을 찾고, 그룹마다 모을 폴더와 이동 목록을 정한다. 옮길 게 없는 그룹은 뺀다.
    scattered_only: 파일 모드에서 이미 한 폴더에 모여 있는 그룹은 건드리지 않음."""
    groups = find_groups(items, threshold)
    dirs = _all_dirs(root) if mode == "files" else []
    out = []
    for g in groups:
        if mode == "files" and scattered_only and g.folders < 2:
            continue
        choose_target(g, root, dirs, threshold, mode)
        plan_moves(g, mode)
        if g.moves:
            out.append(g)
    return out


def _all_dirs(root):
    res = []
    for d, sub, _ in os.walk(root):
        sub[:] = [s for s in sub if not s.startswith(".") and s.lower() not in SKIP_DIRS]
        res.append(d)
    return res


# ---------------------------------------------------------------- 실행 / 되돌리기

def default_log_dir() -> str:
    base = os.path.join(os.path.expanduser("~"), "Documents")
    if not os.path.isdir(base):
        base = os.path.expanduser("~")
    d = os.path.join(base, "파일정리_기록")
    os.makedirs(d, exist_ok=True)
    return d


def _move(src: str, dst: str) -> None:
    if os.path.exists(dst):
        raise FileExistsError(dst)
    try:
        os.rename(src, dst)  # 같은 공유폴더 안에서는 서버가 이름만 바꿔서 순식간에 끝남
    except OSError:
        shutil.move(src, dst)


def execute(groups: list[Group], root: str, mode: str, log_dir: str | None = None,
            progress=None, cancel=None) -> tuple[str, int, list[str]]:
    """선택된 그룹의 이동을 실행. (기록 파일 경로, 성공 수, 오류 목록)을 돌려준다."""
    log_dir = log_dir or default_log_dir()
    log_path = os.path.join(log_dir, time.strftime("정리_%Y%m%d_%H%M%S.jsonl"))
    total = sum(len(g.moves) for g in groups if g.enabled)
    done, errors = 0, []
    with open(log_path, "w", encoding="utf-8") as log:
        log.write(json.dumps({"type": "header", "root": root, "mode": mode,
                              "time": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False) + "\n")
        for g in groups:
            if not g.enabled:
                continue
            if cancel and cancel():
                break
            if not os.path.isdir(g.target):
                try:
                    os.makedirs(g.target)
                    log.write(json.dumps({"type": "mkdir", "path": g.target}, ensure_ascii=False) + "\n")
                    log.flush()
                except OSError as ex:
                    errors.append(f"폴더 만들기 실패: {g.target} ({ex})")
                    continue
            emptied = set()
            for src, dst in g.moves:
                if cancel and cancel():
                    break
                try:
                    _move(src, dst)
                    log.write(json.dumps({"type": "move", "src": src, "dst": dst}, ensure_ascii=False) + "\n")
                    log.flush()
                    done += 1
                    emptied.add(os.path.dirname(src))
                except Exception as ex:  # noqa: BLE001
                    errors.append(f"{src} → {ex}")
                if progress:
                    progress(done, total, src)
            if mode == "folders":
                # 내용을 다 옮긴 빈 폴더는 지운다 (기록해 두었다가 되돌릴 때 다시 만듦)
                for d in sorted(emptied, key=len, reverse=True):
                    try:
                        if not os.listdir(d):
                            os.rmdir(d)
                            log.write(json.dumps({"type": "rmdir", "path": d}, ensure_ascii=False) + "\n")
                            log.flush()
                    except OSError:
                        pass
    return log_path, done, errors


def undo(log_path: str, progress=None) -> tuple[int, list[str]]:
    """기록 파일을 거꾸로 따라가며 원래대로 돌린다."""
    with open(log_path, encoding="utf-8") as f:
        ops = [json.loads(line) for line in f if line.strip()]
    ops = [o for o in ops if o.get("type") != "header"]
    done, errors = 0, []
    total = sum(1 for o in ops if o["type"] == "move")
    for o in reversed(ops):
        t = o["type"]
        try:
            if t == "move":
                os.makedirs(os.path.dirname(o["src"]), exist_ok=True)
                _move(o["dst"], o["src"])
                done += 1
                if progress:
                    progress(done, total, o["src"])
            elif t == "rmdir":
                os.makedirs(o["path"], exist_ok=True)
            elif t == "mkdir":
                if os.path.isdir(o["path"]) and not os.listdir(o["path"]):
                    os.rmdir(o["path"])
        except Exception as ex:  # noqa: BLE001
            errors.append(f"{o.get('dst', o.get('path'))} → {ex}")
    try:
        os.rename(log_path, log_path[:-6] + "_되돌림완료.jsonl")
    except OSError:
        pass
    return done, errors
