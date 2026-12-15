"""Windows entry point for the self-contained build."""
import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tkinter import filedialog, messagebox

from werkzeug.serving import make_server

from clipworkbench import library, render, replay
from clipworkbench.web import create_app

TITLE = "TF2 剪辑台"
VERSION = "1.0.0"
BG, FG, MUTED, ACCENT, FIELD = "#171f1e", "#ecf2ef", "#b1c2bc", "#87e2c2", "#293735"
FONT = "Microsoft YaHei UI"


def data_root():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    return Path(os.environ.get("CLIP_WORKBENCH_DATA") or local / "TF2-Clip-Workbench").resolve()


def existing_url(port_file, db):
    try:
        port = int(port_file.read_text("ascii"))
        if not 0 < port < 65536:
            return None
        conn = HTTPConnection("127.0.0.1", port, timeout=.6)
        try:
            conn.request("GET", "/api/health")
            if conn.getresponse().read(128) == library.library_identity(db).encode():
                return f"http://127.0.0.1:{port}/"
        finally:
            conn.close()
    except (OSError, ValueError, HTTPException):
        pass
    return None


def button(parent, label, fn, primary=False):
    return tk.Button(parent, text=label, command=fn, bg=ACCENT if primary else FIELD,
                     fg=BG if primary else FG, activebackground="#a4efd5", activeforeground=BG,
                     font=(FONT, 10, "bold" if primary else "normal"), relief="flat", bd=0,
                     padx=14, pady=8, cursor="hand2")


def label(parent, text, size=10, color=MUTED, bold=False):
    return tk.Label(parent, text=text, font=(FONT, size, "bold" if bold else "normal"),
                    bg=BG, fg=color, anchor="w", justify="left")


def overhead_window(root):
    win = tk.Toplevel(root, bg=BG, padx=22, pady=20)
    win.title("离线俯视 MP4")
    win.transient(root)
    win.grab_set()
    win.resizable(False, False)
    label(win, "导出俯视回放", 15, FG, True).pack(fill="x")
    label(win, "无需启动 TF2 · 720p / 30 FPS · 静音 · 无地图时使用坐标网格").pack(fill="x", pady=(2, 16))
    fields = {}
    for key, title, ext in [("demo", "录像 DEM", "dem"), ("bsp", "地图 BSP（可选）", "bsp"),
                            ("start", "入点 Tick", ""), ("end", "出点 Tick", ""),
                            ("focus", "标记 Tick（可选）", "")]:
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", pady=4)
        label(row, title).pack(side="left")
        fields[key] = value = tk.StringVar()
        if ext:
            def choose(value=value, ext=ext):
                path = filedialog.askopenfilename(parent=win, filetypes=[(ext.upper(), "*." + ext)])
                if path:
                    value.set(path)
            button(row, "选择", choose).pack(side="right")
        tk.Entry(row, textvariable=value, bg=FIELD, fg=FG, insertbackground=FG,
                 relief="flat", font=(FONT, 10), width=31).pack(side="right", padx=8, ipady=6)
    fields["start"].set("0")
    info = label(win, "填入覆盖精彩片段的起止 Tick，短片段导出更快。")
    info.pack(fill="x", pady=10)
    result = queue.Queue()

    def export():
        try:
            demo = Path(fields["demo"].get().strip().strip('"'))
            if not demo.is_file() or demo.suffix.lower() != ".dem":
                raise ValueError("请先选择 DEM 录像。")
            start, end = int(fields["start"].get()), int(fields["end"].get())
            focus = int(fields["focus"].get()) if fields["focus"].get().strip() else None
            if not 0 <= start < end or (focus is not None and not start <= focus <= end):
                raise ValueError("请检查起止范围，标记 Tick 必须在片段内。")
            bsp = fields["bsp"].get().strip().strip('"')
            if bsp and (not Path(bsp).is_file() or Path(bsp).suffix.lower() != ".bsp"):
                raise ValueError("请选择有效的 BSP，或清空地图输入框。")
        except ValueError as exc:
            msg = "请填写整数 Tick。" if "invalid literal" in str(exc) else str(exc)
            messagebox.showwarning(TITLE, msg, parent=win)
            return
        target = filedialog.asksaveasfilename(parent=win, filetypes=[("视频 MP4", "*.mp4")],
                                              defaultextension=".mp4", initialfile=f"{demo.stem}_{start}-{end}.mp4")
        if not target:
            return

        def run():
            try:
                replay.export_demo(demo, Path(target), start, end, Path(bsp) if bsp else None, focus)
                result.put(None)
            except Exception as exc:
                result.put(str(exc) or "请检查 DEM 和时间范围。")

        def poll():
            if result.empty():
                win.after(250, poll)
                return
            error = result.get()
            win.protocol("WM_DELETE_WINDOW", win.destroy)
            submit.configure(state="normal")
            info.configure(text="导出失败" if error else "已保存 MP4")
            if error:
                messagebox.showerror(TITLE, error, parent=win)
            else:
                messagebox.showinfo(TITLE, "已保存到\n" + target, parent=win)

        win.protocol("WM_DELETE_WINDOW", lambda: messagebox.showinfo(TITLE, "请等导出结束后再关闭。", parent=win))
        submit.configure(state="disabled")
        info.configure(text="正在解析录像并编码，请保留这个窗口…")
        threading.Thread(target=run, daemon=True).start()
        poll()

    submit = button(win, "选择保存位置并导出", export, True)
    submit.pack(fill="x")


def launch(root, url, app, data, open_browser):
    root.title(TITLE)
    root.configure(bg=BG, padx=24, pady=22)
    root.resizable(False, False)
    icon = library.PROJECT / "assets/workbench.ico"
    if icon.exists():
        root.iconbitmap(str(icon))
    label(root, "TF2   /   CLIP WORKBENCH      v" + VERSION, 10, ACCENT, True).pack(fill="x")
    label(root, "TF2 剪辑台", 21, FG, True).pack(fill="x", pady=(4, 0))
    label(root, "剪辑台已在本机运行。使用期间请保留此窗口。").pack(fill="x", pady=(3, 12))
    address = tk.Entry(root, width=45, readonlybackground=FIELD, fg=FG, relief="flat",
                       font=("Consolas", 11), selectbackground=ACCENT, selectforeground=BG)
    address.insert(0, url)
    address.configure(state="readonly")
    address.pack(fill="x", ipady=8)
    button(root, "打开剪辑台", lambda: webbrowser.open(url), True).pack(fill="x", pady=(12, 8))
    row = tk.Frame(root, bg=BG)
    row.pack(fill="x")
    for i, (title, action) in enumerate([
        ("数据目录", lambda: os.startfile(data)),
        ("离线俯视 MP4", lambda: overhead_window(root)),
        ("许可说明", lambda: os.startfile(library.PROJECT / "NOTICES.txt")),
    ]):
        row.columnconfigure(i, weight=1)
        button(row, title, action).grid(row=0, column=i, sticky="ew", padx=(8 if i else 0, 0))
    status = label(root, "关闭此窗口即可退出剪辑台。")
    status.pack(fill="x", pady=(16, 0))
    renders = app.extensions["renders"]

    def busy():
        if renders.active is not None:
            return "有视频正在排队或录制，请先等待完成或取消任务。"
        if render._preview and render._preview[0].poll() is None:
            return "请先退出剪辑台打开的 TF2 回放窗口。"
        return ""

    def refresh():
        status.configure(text=busy() or "关闭此窗口即可退出剪辑台。")
        root.after(1200, refresh)

    def close():
        if root.grab_current():
            root.grab_current().lift()
        elif notice := busy():
            messagebox.showinfo(TITLE, notice, parent=root)
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    refresh()
    root.deiconify()
    if open_browser:
        root.after(200, lambda: webbrowser.open(url))
    root.mainloop()


def main():
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = sys.stderr
    ctypes.windll.user32.SetProcessDPIAware()
    data = data_root()
    data.mkdir(parents=True, exist_ok=True)
    db = data / "workbench.sqlite3"
    port_file = data / "desktop.port"
    open_browser = "--no-browser" not in sys.argv
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\" + library.library_identity(db))
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            for _ in range(25):
                if url := existing_url(port_file, db):
                    if open_browser:
                        webbrowser.open(url)
                    return
                time.sleep(.2)
            raise RuntimeError("剪辑台正在启动或退出，请稍后再试。")
        app = create_app(db)
        with make_server("127.0.0.1", 0, app, threaded=True) as server:
            port_file.write_text(str(server.server_port), encoding="ascii")
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                root = tk.Tk()
                root.withdraw()
                launch(root, f"http://127.0.0.1:{server.server_port}/", app, data, open_browser)
            finally:
                server.shutdown()
                port_file.unlink(missing_ok=True)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(mutex))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, "剪辑台无法启动。\n" + str(exc), TITLE, 0x10)
