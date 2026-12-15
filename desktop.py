"""Windows entry point for the self-contained build."""
import ctypes
import os
import sys
import threading
import time
import tkinter as tk
import webbrowser
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from werkzeug.serving import make_server

from clipworkbench import i18n, library, render
from clipworkbench.web import create_app

TITLE = "TF2 剪辑台"
VERSION = "1.2.0"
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


def launch(root, url, app, open_browser):
    preference = app.extensions["language"]
    labels = []

    def t(key):
        return i18n.translate(key, locale=preference.value)

    def localized(widget):
        labels.append((widget, widget.cget("text")))
        return widget

    def change_language(_event):
        try:
            preference.set(list(i18n.LANGUAGES)[picker.current()])
        except ValueError as error:
            messagebox.showerror(t(TITLE), t(str(error)), parent=root)
        update_language()

    def update_language():
        root.title(t(TITLE))
        picker.set(i18n.LANGUAGES[preference.value])
        family = {"en": "Segoe UI", "ko": "Malgun Gothic", "ja": "Yu Gothic UI"}.get(preference.value, FONT)
        for widget, key in labels:
            font = root.tk.splitlist(widget.cget("font"))
            widget.configure(text=t(key), font=(family, *font[1:]))
        status.configure(font=(family, 10))
        status.configure(text=t(busy() or "关闭此窗口即可退出剪辑台。"))

    root.configure(bg=BG, padx=24, pady=22)
    root.resizable(False, False)
    icon = library.PROJECT / "assets/workbench.ico"
    if icon.exists():
        root.iconbitmap(str(icon))
    top = tk.Frame(root, bg=BG)
    top.pack(fill="x")
    label(top, "TF2   /   CLIP WORKBENCH      v" + VERSION, 10, ACCENT, True).pack(side="left")
    picker = ttk.Combobox(top, values=list(i18n.LANGUAGES.values()), state="readonly", width=11,
                          font=(FONT, 10))
    picker.bind("<<ComboboxSelected>>", change_language)
    picker.pack(side="right", padx=(16, 0))
    localized(label(root, "TF2 剪辑台", 21, FG, True)).pack(fill="x", pady=(4, 0))
    localized(label(root, "剪辑台已在本机运行。使用期间请保留此窗口。")).pack(fill="x", pady=(3, 12))
    address = tk.Entry(root, width=45, readonlybackground=FIELD, fg=FG, relief="flat",
                       font=("Consolas", 11), selectbackground=ACCENT, selectforeground=BG)
    address.insert(0, url)
    address.configure(state="readonly")
    address.pack(fill="x", ipady=8)
    localized(button(root, "打开剪辑台", lambda: webbrowser.open(url), True)).pack(fill="x", pady=(12, 8))
    row = tk.Frame(root, bg=BG)
    row.pack(fill="x")
    for i, (title, action) in enumerate([
        ("数据目录", lambda: os.startfile(app.extensions["storage"].db.parent)),
        ("存储设置", lambda: webbrowser.open(url + "#storage")),
        ("许可说明", lambda: os.startfile(library.PROJECT / "NOTICES.txt")),
    ]):
        row.columnconfigure(i, weight=1)
        localized(button(row, title, action)).grid(row=0, column=i, sticky="ew", padx=(8 if i else 0, 0))
    status = label(root, "关闭此窗口即可退出剪辑台。")
    status.pack(fill="x", pady=(16, 0))
    renders = app.extensions["renders"]

    def choose_directory(folder):
        # Tk dispatches this dialog to the launcher's event loop even for a web request.
        return filedialog.askdirectory(parent=root, initialdir=str(folder), title=t("选择存储目录"))

    app.extensions["choose_directory"] = choose_directory

    def busy():
        if renders.active is not None:
            return "有视频正在排队或录制，请先等待完成或取消任务。"
        if renders.changing_storage:
            return "正在保存存储设置，请稍候。"
        if render.preview_owned():
            return "请先退出剪辑台打开的 TF2 回放窗口。"
        return ""

    def refresh():
        if picker.get() != i18n.LANGUAGES[preference.value]:
            update_language()
        else:
            status.configure(text=t(busy() or "关闭此窗口即可退出剪辑台。"))
        root.after(1200, refresh)

    def close():
        if root.grab_current():
            root.grab_current().lift()
        elif notice := busy():
            messagebox.showinfo(t(TITLE), t(notice), parent=root)
        else:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    update_language()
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
                launch(root, f"http://127.0.0.1:{server.server_port}/", app, open_browser)
            finally:
                server.shutdown()
                port_file.unlink(missing_ok=True)
    finally:
        kernel.CloseHandle(ctypes.c_void_p(mutex))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        language = i18n.Preference(data_root() / "workbench.sqlite3").value
        reason = i18n.translate("剪辑台无法启动。\n", locale=language) + i18n.message(str(exc), language)
        ctypes.windll.user32.MessageBoxW(None, reason, i18n.translate(TITLE, locale=language), 0x10)
