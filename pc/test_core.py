"""화면 없이 도는 부분 시험. CI(윈도우)에서도 돌린다:  python test_core.py"""
import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from networkplayer import core, smb  # noqa: E402


def test_kinds_and_sort():
    assert core.kind_of("a.MKV") == core.VIDEO
    assert core.kind_of("b.jpeg") == core.IMAGE
    assert core.kind_of("c.smi") == core.OTHER
    names = ["10화.mp4", "2화.mp4", "1화.mp4", "B.mp4", "a.mp4"]
    assert sorted(names, key=core.natural_key) == ["1화.mp4", "2화.mp4", "10화.mp4", "a.mp4", "B.mp4"]
    assert core.fmt_time(65) == "01:05"
    assert core.fmt_time(3725) == "1:02:05"


def test_folder_and_playlist():
    with tempfile.TemporaryDirectory() as d:
        for n in ("ep2.mp4", "ep10.mp4", "ep1.mkv", "cover.jpg", "ep1.smi", "notes.txt"):
            open(os.path.join(d, n), "w").close()
        os.mkdir(os.path.join(d, "sub"))
        open(os.path.join(d, "sub", "deep ep1.mp4"), "w").close()
        entries = core.sort_entries(core.list_folder(d))
        assert [e.name for e in entries] == ["sub", "cover.jpg", "ep1.mkv", "ep2.mp4", "ep10.mp4"]
        pl = core.playlist_for(os.path.join(d, "ep2.mp4"))
        assert [os.path.basename(p) for p in pl.items] == ["ep1.mkv", "ep2.mp4", "ep10.mp4"]
        assert pl.index == 1
        assert os.path.basename(pl.go(pl.next_index(auto=True))) == "ep10.mp4"
        assert pl.next_index(auto=True) is None           # 반복 끔 → 끝
        pl.repeat = "all"
        assert pl.next_index(auto=True) == 0
        pl.repeat = "one"
        assert pl.next_index(auto=True) == pl.index
        assert core.subtitle_files_for(os.path.join(d, "ep1.mkv")) == [os.path.join(d, "ep1.smi")]
        found = [e.name for e in core.search_tree(d, "ep1")]
        assert set(found) == {"ep1.mkv", "ep10.mp4", "deep ep1.mp4"}, found


def test_shuffle_playlist_keeps_current_first():
    pl = core.Playlist([f"{i}.mp4" for i in range(20)], 5)
    pl.set_shuffle(True, random.Random(1))
    seen = [pl.current]
    for _ in range(19):
        seen.append(pl.go(pl.next_index(auto=True)))
    assert sorted(seen) == sorted(pl.items) and seen[0] == "5.mp4"


def test_stores():
    with tempfile.TemporaryDirectory() as d:
        h = core.History(os.path.join(d, "h.json"))
        h.update("C:\\Video\\A.mp4", 125.0, 600.0, counted=True)
        h2 = core.History(os.path.join(d, "h.json"))
        assert h2.resume_position("c:\\video\\a.mp4") == 125.0
        h2.update("C:\\Video\\A.mp4", 595.0, 600.0)
        assert h2.resume_position("C:\\Video\\A.mp4") == 0.0  # 거의 끝까지 봤으면 처음부터
        assert h2.get("C:\\Video\\A.mp4").play_count == 1
        f = core.Favorites(os.path.join(d, "f.json"))
        assert f.toggle("X:\\a.mkv") is True
        assert core.Favorites(os.path.join(d, "f.json")).contains("x:\\A.MKV")
        assert core.Favorites(os.path.join(d, "f.json")).contains("x:\\a.mp4")  # 다시 인코딩해도 같은 좋아요
        assert not f.contains("x:\\a.mkv", is_dir=True)
        s = core.Settings(os.path.join(d, "s.json"))
        assert s["volume"] == 80
        s["volume"] = 55
        assert core.Settings(os.path.join(d, "s.json"))["volume"] == 55
        v = core.VideoSettings(os.path.join(d, "v.json"))
        v.set("a.mp4", rotate=90)
        assert v.get("A.mp4") == {"rotate": 90}
        v.set("a.mp4", rotate=None)
        assert v.get("a.mp4") == {}


def test_smart_shuffle():
    with tempfile.TemporaryDirectory() as d:
        h = core.History(os.path.join(d, "h.json"))
        h.update("long.mp4", 10, 3600, counted=True)
        h.update("short.mp4", 10, 60)
        order = core.smart_shuffle(["long.mp4", "short.mp4", "unknown.mp4"], h,
                                   core.ShuffleOptions(min_minutes=10), random.Random(0), now=time.time())
        assert order == ["long.mp4"]
        order = core.smart_shuffle(["long.mp4", "short.mp4"], h, core.ShuffleOptions(only_unwatched=True))
        assert order == ["short.mp4"]


def test_like_key_and_migration():
    assert core.like_key("드라마\\영상.MKV") == "드라마\\영상"
    assert core.like_key("/드라마/시즌1/", is_dir=True) == "dir|드라마\\시즌1"
    assert core.like_key("a\\noext") == "a\\noext"
    assert core.like_key("a\\.hidden") == "a\\.hidden"
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "f.json")
        import json
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"c:\\v\\a.mp4": {"path": "C:\\V\\a.mp4", "t": 100.0},
                       "c:\\v\\dir": {"path": "C:\\V\\Dir", "t": 50.0}}, fh)
        f = core.Favorites(p)
        assert f.contains("C:\\V\\a.mkv") and f.contains("C:\\V\\Dir", is_dir=True)
        assert f.paths() == ["C:\\V\\a.mp4", "C:\\V\\Dir"]


def test_merge_latest_wins():
    local = {"a": {"path": "A.mkv", "dir": False, "added": 100}}
    remote = {"a": {"path": "A.mp4", "dir": False, "added": 50}, "b": {"path": "B.mp4", "dir": False, "added": 10}}
    likes, removed = core.merge_likes(local, {}, remote, {"b": 20, "c": 5})
    assert likes == {"a": {"path": "A.mkv", "dir": False, "added": 100}}  # 이 기기 경로 유지
    assert removed == {"b": 20, "c": 5}
    likes, removed = core.merge_likes({}, {"a": 200}, remote, {})
    assert "a" not in likes and removed["a"] == 200
    text = core.write_shared_likes(likes, removed)
    assert core.parse_shared_likes(text) == (likes, removed)


def test_shared_file_sync():
    from networkplayer import sharedlikes
    with tempfile.TemporaryDirectory() as root:
        orig = sharedlikes.unc_share_root
        sharedlikes.unc_share_root = lambda p: root if p.startswith(root) else None
        try:
            import json
            f = core.Favorites(os.path.join(root, "local.json"))
            f.set(root + "\\드라마\\영상.mkv", True, at=1000)
            f.set(root + "\\옛날.mp4", True, at=1000)
            f.set(root + "\\옛날.mp4", False, at=3000)
            shared = os.path.join(root, core.SHARED_LIKES_FILE)
            with open(shared, "w", encoding="utf-8") as fh:
                json.dump({"format": "networkplayer-likes", "version": 1,
                       "likes": [{"path": "폰에서\\좋아요.mp4", "dir": False, "added": 2000},
                                 {"path": "옛날.mp4", "dir": False, "added": 2500},
                                 {"path": "시즌1", "dir": True, "added": 2000}],
                       "removed": [{"key": "드라마\\영상", "at": 500}]}, fh, ensure_ascii=False)
            assert sharedlikes.sync_share(f, root) is True
            assert f.contains(root + "\\폰에서\\좋아요.mp4")
            assert f.contains(root + "\\시즌1", is_dir=True)
            assert f.contains(root + "\\드라마\\영상.mp4")        # 켬(1000)이 끔(500)보다 늦다
            assert not f.contains(root + "\\옛날.mp4")              # 끔(3000)이 켬(2500)보다 늦다
            with open(shared, encoding="utf-8") as fh:
                doc = json.load(fh)
            paths = sorted(x["path"] for x in doc["likes"])
            assert paths == sorted(["드라마\\영상.mkv", "시즌1", "폰에서\\좋아요.mp4"]), paths
            assert {"key": "옛날", "at": 3000} in doc["removed"]
            assert sharedlikes.sync_share(f, root) is False          # 두 번째는 바뀐 것 없음
        finally:
            sharedlikes.unc_share_root = orig


def test_local_share_root():
    """이 PC가 공유하는 폴더를 로컬 경로(D:\\영상)로 볼 때도 좋아요 파일을 찾는다."""
    from networkplayer import sharedlikes
    import json
    with tempfile.TemporaryDirectory() as root:
        deep = os.path.join(root, "드라마", "시즌1")
        os.makedirs(deep)
        open(os.path.join(deep, "1화.mp4"), "w").close()
        assert sharedlikes.find_root(deep) is None
        with open(os.path.join(root, core.SHARED_LIKES_FILE), "w", encoding="utf-8") as fh:
            json.dump({"likes": [{"path": "드라마\\시즌1\\1화.mkv", "dir": False, "added": 5}], "removed": []}, fh)
        assert sharedlikes.find_root(os.path.join(deep, "1화.mp4")) == os.path.abspath(root)
        f = core.Favorites(os.path.join(tempfile.gettempdir(), f"np_fav_{os.getpid()}.json"))
        try:
            assert sharedlikes.sync_share(f, root) is True
            assert f.contains(os.path.join(deep, "1화.mp4"))
            from networkplayer.browser import stat_paths
            import threading
            got = stat_paths(f.paths(), threading.Event())
            assert [e.name for e in got] == ["1화.mp4"], got  # .mkv 로 적혀 있어도 .mp4 를 찾는다
        finally:
            os.remove(f.path)


def test_likes_list_import():
    from networkplayer import likesimport as li
    text = ("\ufeff# networkplayer-likes-list 1\n# 공유폴더: \\\\1.2.3.4\\영상\n"
            "\\\\1.2.3.4\\영상\t드라마\\1화.mkv\t1화.mkv\t1500\t0\n"
            "\\\\1.2.3.4\\영상\t영화\\옮긴영상.mp4\t옮긴영상.mp4\t600\t0\n"
            "\\\\1.2.3.4\\영상\t드라마\\시즌2\\\t\t0\t0\n"
            "\\\\1.2.3.4\\영상\t없는\\파일.mp4\t파일.mp4\t0\t0\n")
    items = li.parse_list(text)
    assert [(i.rel, i.is_dir) for i in items] == [("드라마\\1화.mkv", False), ("영화\\옮긴영상.mp4", False),
                                                 ("드라마\\시즌2", True), ("없는\\파일.mp4", False)]
    with tempfile.TemporaryDirectory() as root:
        for rel in ("드라마/1화.mkv", "백업/영화/옮긴영상.mp4", "영화2/옮긴영상.mkv", "드라마/시즌2/a.mp4"):
            p = os.path.join(root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()
        durs = {os.path.join(root, "백업", "영화", "옮긴영상.mp4"): 601.0,   # 1초 차이 → 맞음
                os.path.join(root, "영화2", "옮긴영상.mkv"): 300.0}         # 다른 영상
        f = core.Favorites(os.path.join(tempfile.gettempdir(), f"np_fav_imp_{os.getpid()}.json"))
        try:
            res = li.run_import(items, f, root, duration_of=lambda p: durs.get(p, 0.0))
            assert sorted(os.path.relpath(p, root) for p in res.added) == sorted(
                [os.path.join("드라마", "1화.mkv"), os.path.join("백업", "영화", "옮긴영상.mp4"),
                 os.path.join("드라마", "시즌2")]), res.added
            assert res.missing == ["없는\\파일.mp4"]
            again = li.run_import(items, f, root, duration_of=lambda p: durs.get(p, 0.0))
            assert len(again.added) == 0 and len(again.already) == 3   # 두 번 달지 않음
        finally:
            os.remove(f.path)


def test_unc():
    assert smb.normalize_unc("smb://PC/영상/") == "\\\\PC\\영상"
    assert smb.normalize_unc("PC/영상") == "\\\\PC\\영상"
    assert smb.unc_share_root("\\\\PC\\영상\\폴더\\a.mp4") == "\\\\PC\\영상"
    assert smb.unc_server("\\\\192.168.0.10") == "192.168.0.10"
    assert smb.unc_share_root("\\\\PC") is None


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print(f"{n} tests passed")
