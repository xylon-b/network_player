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
