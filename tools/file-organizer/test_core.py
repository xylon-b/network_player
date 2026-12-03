"""간단 자체 테스트: 임시 폴더에 가짜 파일을 만들고 정리 → 되돌리기가 원래대로 돌아오는지 확인."""
import os
import tempfile

import core


def tree(root):
    return sorted(os.path.relpath(os.path.join(d, f), root) for d, _, fs in os.walk(root) for f in fs)


def main():
    assert core.compare_key("[Sub] 진격의.거인.S01E07.1080p.mkv") == "진격의거인"
    assert core.compare_key("진격의거인 2기 05화.mp4") == "진격의거인"
    assert core.compare_key("런닝맨 231203 E680.mp4") == "런닝맨"
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as logs:
        files = ["a/진격의거인 05화.mp4", "b/[Sub] 진격의.거인.S01E07.1080p.mkv", "진격의 거인/진격의 거인 01화.mp4",
                 "a/런닝맨 231203.mp4", "b/런닝맨 231210.mp4", "c/런닝맨 E681.mp4", "a/IMG_0001.jpg", "b/IMG_0002.jpg",
                 "아이언맨 1/a.mkv", "아이언맨2/b.mkv"]
        for f in files:
            p = os.path.join(root, f)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").close()
        before = tree(root)
        for mode in ("files", "folders"):
            groups = core.build_plan(core.scan(root, mode), root, mode, 85)
            assert groups, mode
            names = {os.path.basename(g.target) for g in groups}
            assert not any("IMG" in n for n in names), names
            log, n, err = core.execute(groups, root, mode, logs)
            assert n > 0 and not err, (n, err)
            assert tree(root) != before
            _, err = core.undo(log)
            assert not err, err
            assert tree(root) == before, (mode, tree(root))
    print("OK")


if __name__ == "__main__":
    main()
