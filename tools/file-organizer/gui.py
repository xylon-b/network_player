"""파일 정리 도우미 — 이름이 비슷한 영상/사진/폴더를 찾아 한 폴더로 모아 주는 윈도우 프로그램."""
from __future__ import annotations

import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import core

APP_TITLE = "파일 정리 도우미"


class App:
    def __init__(self, win: tk.Tk):
        self.win = win
        win.title(f"{APP_TITLE} - 비슷한 이름 한 폴더로 모으기")
        win.geometry("1100x700")
        win.minsize(800, 500)
        self.q: queue.Queue = queue.Queue()
        self.busy = False
        self.cancel_flag = False
        self.groups: list[core.Group] = []
        self.scan_root = ""
        self.scan_mode = "files"
        self.log_dir = core.default_log_dir()

        font = ("Malgun Gothic", 10)
        style = ttk.Style()
        try:
            style.theme_use("vista" if sys.platform == "win32" else "clam")
        except tk.TclError:
            pass
        style.configure(".", font=font)
        style.configure("Treeview", rowheight=24, font=font)
        style.configure("Treeview.Heading", font=(font[0], 10, "bold"))
        style.configure("Accent.TButton", font=(font[0], 10, "bold"))

        top = ttk.Frame(win, padding=10)
        top.pack(fill="x")
        ttk.Label(top, text="정리할 폴더").grid(row=0, column=0, sticky="w")
        self.root_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.root_var).grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(top, text="찾아보기…", command=self.pick_root).grid(row=0, column=2)
        self.scan_btn = ttk.Button(top, text="비슷한 것 찾기", style="Accent.TButton", command=self.start_scan)
        self.scan_btn.grid(row=0, column=3, padx=(6, 0))
        ttk.Label(top, text=r"예: D:\영상  또는  \\서버이름\공유폴더\영상  (공유폴더 주소도 됩니다)",
                  foreground="#777").grid(row=1, column=1, sticky="w", padx=6)
        top.columnconfigure(1, weight=1)

        opt = ttk.Frame(win, padding=(10, 0, 10, 6))
        opt.pack(fill="x")
        ttk.Label(opt, text="무엇을 기준으로").pack(side="left")
        self.mode_var = tk.StringVar(value="files")
        ttk.Radiobutton(opt, text="파일 이름", value="files", variable=self.mode_var).pack(side="left", padx=4)
        ttk.Radiobutton(opt, text="폴더 이름", value="folders", variable=self.mode_var).pack(side="left", padx=4)
        ttk.Separator(opt, orient="vertical").pack(side="left", fill="y", padx=10)
        ttk.Label(opt, text="얼마나 비슷해야").pack(side="left")
        self.th_var = tk.IntVar(value=85)
        self.th_label = ttk.Label(opt, width=5)
        ttk.Scale(opt, from_=60, to=100, variable=self.th_var, length=140,
                  command=lambda _=None: self._th_text()).pack(side="left", padx=4)
        self.th_label.pack(side="left")
        self._th_text()
        ttk.Separator(opt, orient="vertical").pack(side="left", fill="y", padx=10)
        self.media_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="영상·사진·자막만", variable=self.media_var).pack(side="left")
        self.all_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="한곳에 모여 있어도 폴더로 묶기", variable=self.all_var).pack(side="left", padx=8)

        mid = ttk.Frame(win, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(mid, columns=("from", "to"), selectmode="browse")
        self.tree.heading("#0", text="그룹 / 파일")
        self.tree.heading("from", text="지금 있는 곳")
        self.tree.heading("to", text="모을 곳")
        self.tree.column("#0", width=440)
        self.tree.column("from", width=300)
        self.tree.column("to", width=300)
        ys = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")
        self.tree.tag_configure("off", foreground="#aaa")
        self.tree.tag_configure("conflict", foreground="#c0392b")
        self.tree.tag_configure("group", font=("Malgun Gothic", 10, "bold"))
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.bind("<Button-3>", self.on_right)
        self.tree.bind("<space>", lambda e: self.toggle(self.tree.focus()))
        self.menu = tk.Menu(win, tearoff=0)
        self.menu.add_command(label="체크 켜기/끄기", command=lambda: self.toggle(self.tree.focus()))
        self.menu.add_command(label="모을 폴더 고르기…", command=lambda: self.change_target(pick=True))
        self.menu.add_command(label="새 폴더 이름 정하기…", command=lambda: self.change_target(pick=False))

        hint = ttk.Label(win, padding=(10, 4), foreground="#777",
                         text="그룹 앞 ☑를 눌러 켜고 끕니다. 그룹을 더블클릭하거나 오른쪽 클릭하면 모을 폴더를 바꿀 수 있어요. "
                              "파일 이름은 절대 바꾸지 않습니다.")
        hint.pack(fill="x")

        bot = ttk.Frame(win, padding=10)
        bot.pack(fill="x")
        ttk.Button(bot, text="모두 선택", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bot, text="모두 해제", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        self.summary = ttk.Label(bot, text="")
        self.summary.pack(side="left", padx=10)
        ttk.Button(bot, text="기록 폴더 열기", command=self.open_logs).pack(side="right")
        ttk.Button(bot, text="되돌리기…", command=self.start_undo).pack(side="right", padx=4)
        self.run_btn = ttk.Button(bot, text="정리 실행", style="Accent.TButton", command=self.start_run)
        self.run_btn.pack(side="right", padx=4)

        st = ttk.Frame(win, padding=(10, 0, 10, 10))
        st.pack(fill="x")
        self.pb = ttk.Progressbar(st, mode="determinate")
        self.pb.pack(side="left", fill="x", expand=True)
        self.stop_btn = ttk.Button(st, text="멈추기", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=6)
        self.status = ttk.Label(win, padding=(10, 0, 10, 10), text="폴더를 고르고 '비슷한 것 찾기'를 누르세요.")
        self.status.pack(fill="x")
        self.win.after(100, self.poll)

    # ---------------------------------------------------------- 공통
    def _th_text(self):
        self.th_label.config(text=f"{int(self.th_var.get())}%")

    def set_status(self, text):
        self.status.config(text=text)

    def poll(self):
        try:
            while True:
                fn, args = self.q.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        self.win.after(100, self.poll)

    def ui(self, fn, *args):
        self.q.put((fn, args))

    def set_busy(self, b):
        self.busy = b
        self.cancel_flag = False
        st = "disabled" if b else "normal"
        self.scan_btn.config(state=st)
        self.run_btn.config(state=st)
        self.stop_btn.config(state="normal" if b else "disabled")
        if not b:
            self.pb.stop()
            self.pb.config(mode="determinate", value=0)

    def stop(self):
        self.cancel_flag = True
        self.set_status("멈추는 중…")

    def pick_root(self):
        d = filedialog.askdirectory(title="정리할 폴더 고르기")
        if d:
            self.root_var.set(os.path.normpath(d))

    def open_logs(self):
        if sys.platform == "win32":
            os.startfile(self.log_dir)  # type: ignore[attr-defined]
        else:
            messagebox.showinfo(APP_TITLE, self.log_dir)

    def rel(self, p):
        try:
            r = os.path.relpath(p, self.scan_root)
            return "(맨 위 폴더)" if r == "." else r
        except ValueError:
            return p

    # ---------------------------------------------------------- 찾기
    def start_scan(self):
        root = self.root_var.get().strip().strip('"')
        if not root or not os.path.isdir(root):
            messagebox.showwarning(APP_TITLE, "폴더를 찾을 수 없어요. 경로를 확인해 주세요.")
            return
        self.scan_root, self.scan_mode = os.path.normpath(root), self.mode_var.get()
        th, media, all_ = int(self.th_var.get()), self.media_var.get(), self.all_var.get()
        self.tree.delete(*self.tree.get_children())
        self.groups = []
        self.set_busy(True)
        self.pb.config(mode="indeterminate")
        self.pb.start(15)
        self.set_status("폴더를 훑는 중…")

        def work():
            try:
                def prog(n, d):
                    self.ui(self.set_status, f"훑는 중… 파일 {n:,}개 ({self.rel(d) if d else ''})")
                items = core.scan(self.scan_root, self.scan_mode, media, prog, lambda: self.cancel_flag)
                if self.cancel_flag:
                    self.ui(self.done_scan, [], "멈췄습니다.")
                    return
                self.ui(self.set_status, f"{len(items):,}개 이름을 비교하는 중…")
                groups = core.build_plan(items, self.scan_root, self.scan_mode, th, scattered_only=not all_)
                self.ui(self.done_scan, groups, None)
            except Exception as ex:  # noqa: BLE001
                self.ui(self.done_scan, [], f"오류: {ex}")

        threading.Thread(target=work, daemon=True).start()

    def done_scan(self, groups, msg):
        self.set_busy(False)
        self.groups = groups
        self.render()
        if msg:
            self.set_status(msg)
        elif not groups:
            self.set_status("정리할 게 없어요. 비슷한 이름이 흩어져 있지 않습니다. (유사도를 낮춰 볼 수도 있어요)")
        else:
            self.set_status(f"비슷한 이름 그룹 {len(groups):,}개를 찾았어요. 확인하고 필요 없는 그룹은 체크를 끈 뒤 '정리 실행'을 누르세요.")

    def render(self):
        self.tree.delete(*self.tree.get_children())
        for gi, g in enumerate(self.groups):
            gid = f"g{gi}"
            self.tree.insert("", "end", iid=gid, open=False, tags=self._gtags(g))
            self._fill_group(gi)
        self.update_summary()

    def _gtags(self, g):
        return ("group",) if g.enabled else ("group", "off")

    def _fill_group(self, gi):
        g = self.groups[gi]
        gid = f"g{gi}"
        box = "☑" if g.enabled else "☐"
        what = "폴더" if self.scan_mode == "folders" else "파일"
        tgt = self.rel(g.target) + ("" if g.target_exists else "  (새로 만듦)")
        extra = f", 겹쳐서 건너뜀 {len(g.conflicts)}" if g.conflicts else ""
        self.tree.item(gid, text=f"{box}  {g.name}   — {what} {len(g.items)}개, {g.folders}곳에 흩어짐 · {len(g.moves)}개 이동{extra}",
                       values=("", tgt), tags=self._gtags(g))
        self.tree.delete(*self.tree.get_children(gid))
        for i, (src, dst) in enumerate(g.moves):
            self.tree.insert(gid, "end", iid=f"{gid}m{i}", text="      " + os.path.basename(src),
                             values=(self.rel(os.path.dirname(src)), self.rel(os.path.dirname(dst))))
        for i, c in enumerate(g.conflicts):
            self.tree.insert(gid, "end", iid=f"{gid}c{i}", text="      ⚠ " + os.path.basename(c),
                             values=(self.rel(os.path.dirname(c)), "같은 이름이 이미 있어서 건너뜀"), tags=("conflict",))

    def update_summary(self):
        on = [g for g in self.groups if g.enabled]
        n = sum(len(g.moves) for g in on)
        self.summary.config(text=f"선택: 그룹 {len(on):,}개 · 옮길 항목 {n:,}개" if self.groups else "")

    def _gi(self, iid):
        if not iid:
            return None
        return int(iid[1:].split("m")[0].split("c")[0])

    def on_click(self, e):
        iid = self.tree.identify_row(e.y)
        if iid and iid.startswith("g") and "m" not in iid[1:] and "c" not in iid[1:]:
            if self.tree.identify_element(e.x, e.y) in ("Treeitem.indicator",):
                return  # 펼치기 화살표
            # 글 앞 ☑ 부분을 눌렀을 때만 체크 전환
            bbox = self.tree.bbox(iid, "#0")
            if bbox and e.x - bbox[0] < 60:
                self.toggle(iid)
                return "break"

    def toggle(self, iid):
        gi = self._gi(iid)
        if gi is None:
            return
        g = self.groups[gi]
        g.enabled = not g.enabled
        self._fill_group(gi)
        self.update_summary()

    def set_all(self, on):
        for g in self.groups:
            g.enabled = on
        for gi in range(len(self.groups)):
            self._fill_group(gi)
        self.update_summary()

    def on_double(self, e):
        iid = self.tree.identify_row(e.y)
        if iid:
            self.tree.focus(iid)
            self.change_target(pick=True)
            return "break"

    def on_right(self, e):
        iid = self.tree.identify_row(e.y)
        if iid:
            self.tree.focus(iid)
            self.tree.selection_set(iid)
            self.menu.tk_popup(e.x_root, e.y_root)

    def change_target(self, pick: bool):
        gi = self._gi(self.tree.focus())
        if gi is None or self.busy:
            return
        g = self.groups[gi]
        if pick:
            d = filedialog.askdirectory(title=f"'{g.name}' 을(를) 모을 폴더", initialdir=g.target if os.path.isdir(g.target) else self.scan_root)
            if not d:
                return
            g.target = os.path.normpath(d)
        else:
            base = os.path.dirname(g.target) if not g.target_exists else self.scan_root
            name = simpledialog.askstring(APP_TITLE, f"새 폴더 이름 (만들 위치: {self.rel(base)})", initialvalue=g.name, parent=self.win)
            if not name:
                return
            name = core._safe_folder_name(name)
            g.target = os.path.join(base, name)
        g.target_exists = os.path.isdir(g.target)
        core.plan_moves(g, self.scan_mode)
        self._fill_group(gi)
        self.update_summary()

    # ---------------------------------------------------------- 실행 / 되돌리기
    def start_run(self):
        on = [g for g in self.groups if g.enabled and g.moves]
        n = sum(len(g.moves) for g in on)
        if not on:
            messagebox.showinfo(APP_TITLE, "옮길 게 없어요. 먼저 '비슷한 것 찾기'를 하고 그룹을 체크해 주세요.")
            return
        newdirs = sum(1 for g in on if not os.path.isdir(g.target))
        extra = "\n(폴더 모드: 내용을 다 옮겨서 빈 폴더는 지웁니다)" if self.scan_mode == "folders" else ""
        if not messagebox.askyesno(APP_TITLE,
                                   f"그룹 {len(on):,}개, 항목 {n:,}개를 옮깁니다.\n새로 만드는 폴더 {newdirs}개.{extra}\n\n"
                                   "파일 이름은 바뀌지 않고, 옮긴 기록이 남아서 '되돌리기'로 원래대로 돌릴 수 있어요.\n진행할까요?"):
            return
        self.set_busy(True)
        self.pb.config(maximum=max(n, 1), value=0)

        def work():
            def prog(done, total, src):
                self.ui(self._prog, done, f"옮기는 중… {done:,}/{total:,}  {os.path.basename(src)}")
            try:
                log, done, errors = core.execute(on, self.scan_root, self.scan_mode, self.log_dir, prog,
                                                 lambda: self.cancel_flag)
                self.ui(self.done_run, log, done, errors)
            except Exception as ex:  # noqa: BLE001
                self.ui(self.done_run, "", 0, [str(ex)])

        threading.Thread(target=work, daemon=True).start()

    def _prog(self, v, text):
        self.pb.config(value=v)
        self.set_status(text)

    def done_run(self, log, done, errors):
        self.set_busy(False)
        moved = {g.target for g in self.groups if g.enabled}
        self.groups = [g for g in self.groups if not g.enabled]
        self.render()
        msg = f"{done:,}개를 옮겼어요. 모은 폴더 {len(moved):,}곳."
        if log:
            msg += f"\n기록: {os.path.basename(log)}"
        if errors:
            msg += f"\n\n옮기지 못한 것 {len(errors)}개:\n" + "\n".join(errors[:15])
            if len(errors) > 15:
                msg += f"\n… 외 {len(errors) - 15}개"
        self.set_status(msg.replace("\n", "  "))
        (messagebox.showwarning if errors else messagebox.showinfo)(APP_TITLE, msg)

    def start_undo(self):
        if self.busy:
            return
        p = filedialog.askopenfilename(title="되돌릴 기록 고르기", initialdir=self.log_dir,
                                       filetypes=[("정리 기록", "*.jsonl"), ("모든 파일", "*.*")])
        if not p:
            return
        if "_되돌림완료" in os.path.basename(p):
            messagebox.showinfo(APP_TITLE, "이미 되돌린 기록이에요.")
            return
        if not messagebox.askyesno(APP_TITLE, f"'{os.path.basename(p)}' 때 옮긴 것들을 원래 자리로 돌릴까요?"):
            return
        self.set_busy(True)

        def work():
            def prog(done, total, src):
                self.ui(self._prog, done, f"되돌리는 중… {done:,}/{total:,}  {os.path.basename(src)}")
            try:
                done, errors = core.undo(p, prog)
            except Exception as ex:  # noqa: BLE001
                done, errors = 0, [str(ex)]
            self.ui(self.done_undo, done, errors)

        threading.Thread(target=work, daemon=True).start()

    def done_undo(self, done, errors):
        self.set_busy(False)
        self.tree.delete(*self.tree.get_children())
        self.groups = []
        msg = f"{done:,}개를 원래 자리로 돌렸어요."
        if errors:
            msg += f"\n\n돌리지 못한 것 {len(errors)}개:\n" + "\n".join(errors[:15])
        self.set_status(msg.replace("\n", "  "))
        (messagebox.showwarning if errors else messagebox.showinfo)(APP_TITLE, msg)


def main():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # 고해상도 화면에서 글씨 또렷하게
        except Exception:  # noqa: BLE001
            pass
    win = tk.Tk()
    App(win)
    win.mainloop()


if __name__ == "__main__":
    main()
