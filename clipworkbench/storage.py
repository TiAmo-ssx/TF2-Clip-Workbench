"""Persistent local storage settings and non-destructive library switching."""
import json
import os
import shutil
import sqlite3
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path

from flask import g, jsonify, request

from .i18n import translate
from . import library


def local_path(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("请填写完整的本地目录路径。")
    path = Path(value.strip().strip('"'))
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("请使用本机磁盘上的完整路径，例如 D:\\TF2\\Clips。")
    return path.resolve()


def writable(folder):
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"该路径指向文件，请选择文件夹。{folder}")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=folder):
        pass


def copy_library(source, target, rollback):
    """Take a consistent snapshot, including only uploaded DEMs referenced by this database."""
    if target.exists():
        raise ValueError("目标已有素材库。请取消勾选复制以打开该库，或换用新目录。")
    uploads = source.parent / "uploads"
    with target.open("xb"):
        rollback.callback(target.unlink, missing_ok=True)
    with library.connect(source) as src, library.connect(target) as dst:
        src.backup(dst)
        for row in dst.execute("SELECT id,hash,source FROM demos WHERE source IS NOT NULL").fetchall():
            old = Path(row["source"])
            if (old.parent.parent != uploads or old.parent.name != row["hash"]
                    or old.suffix.lower() != ".dem" or not old.is_file()):
                continue
            new = target.parent / "uploads" / row["hash"] / old.name
            if not new.resolve().is_relative_to(target.parent):
                raise ValueError("上传副本的目标路径异常，已停止复制。")
            new.parent.mkdir(parents=True, exist_ok=True)
            if not new.exists():
                with old.open("rb") as reader, new.open("xb") as writer:
                    rollback.callback(new.unlink, missing_ok=True)
                    shutil.copyfileobj(reader, writer)
            if library.file_hash(new) != row["hash"]:
                raise ValueError(f"上传副本校验失败，未切换目录。{old.name}")
            dst.execute("UPDATE demos SET source=? WHERE id=?", (str(new), row["id"]))


class Storage:
    def __init__(self, anchor):
        self.anchor = anchor.resolve()
        self.config = self.anchor.with_name(self.anchor.name + ".paths.json")
        self.lock = threading.Lock()
        self.writers = 0
        self.db = self.anchor
        self.video = self.default_video(self.db)
        self.history = []
        if self.config.is_file():
            saved = json.loads(self.config.read_text("utf8"))
            self.db = local_path(saved["data"]) / self.anchor.name
            self.video = local_path(saved["video"])
            self.history = [local_path(path) for path in saved.get("history", [])]
            if not self.db.exists() and self.db != self.anchor:
                raise ValueError(f"找不到已选素材库 {self.db}。请连接对应磁盘，或将 {self.config} 改名后恢复默认。")
        library.init(self.db)

    @staticmethod
    def default_video(db):
        return db.parent / "renders" / db.stem

    def info(self):
        return dict(data=str(self.db.parent), video=str(self.video), defaultData=str(self.anchor.parent),
                    defaultVideo=str(self.default_video(self.db)), stem=self.db.stem,
                    identity=library.library_identity(self.db), browse=os.name == "nt")

    def update(self, body, queue):
        if not isinstance(body, dict) or type(body.get("copy", True)) is not bool:
            raise ValueError("请检查存储设置。")
        target = local_path(body.get("data")) / self.anchor.name
        video = local_path(body.get("video"))
        changed = target != self.db
        if queue.active is not None:
            raise ValueError("请等视频队列完成或取消后再修改目录。")
        writable(target.parent)
        writable(video)
        history = list(dict.fromkeys(p for p in [self.video, *self.history] if p != video))
        with ExitStack() as rollback:
            if changed:
                if body.get("copy", True):
                    copy_library(self.db, target, rollback)
                elif target.exists():
                    with library.connect(target) as db:
                        db.execute("SELECT id,hash,source FROM demos LIMIT 1")
                        db.execute("SELECT id,payload FROM clips LIMIT 1")
                library.init(target)
            settings = dict(data=str(target.parent), video=str(video), history=list(map(str, history)))
            with tempfile.TemporaryDirectory(dir=self.config.parent) as tmp:
                staged = Path(tmp) / "paths.json"
                staged.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf8")
                staged.replace(self.config)
            rollback.pop_all()
        self.db, self.video, self.history = target, video, history
        queue.set_directories(video, history)
        return dict(**self.info(), changed=changed)


def choose_directory(folder):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(parent=root, initialdir=str(folder), title=translate("选择存储目录"))
    finally:
        root.destroy()


def register(app, storage):
    app.extensions["storage"] = storage
    queue = app.extensions["renders"]

    @app.before_request
    def guard_storage():
        if request.method not in {"POST", "DELETE"} or request.endpoint == "choose_storage":
            return
        with storage.lock:
            switching = request.endpoint == "change_storage"
            if queue.changing_storage or (switching and storage.writers):
                return jsonify(error="正在处理其他操作，请稍后再试。"), 409
            identity = request.headers.get("X-Clip-Library")
            if identity and identity != library.library_identity(storage.db):
                return jsonify(error="素材库已切换，请刷新页面。"), 409
            if switching:
                queue.changing_storage = True
            storage.writers += 1
            g.storage_writer = True

    @app.teardown_request
    def unlock_storage(_error):
        if g.pop("storage_writer", False):
            with storage.lock:
                storage.writers -= 1
                if request.endpoint == "change_storage":
                    queue.changing_storage = False

    @app.get("/api/storage")
    def storage_info():
        return jsonify(storage.info())

    @app.post("/api/storage")
    def change_storage():
        try:
            return jsonify(storage.update(request.get_json(silent=True), queue))
        except (OSError, sqlite3.Error, RuntimeError) as error:
            raise ValueError(f"无法保存目录，请检查磁盘空间、写入权限和目标素材库。{error}") from error

    @app.post("/api/storage/<kind>/<action>")
    def choose_storage(kind, action):
        if os.name != "nt" or kind not in ("data", "video") or action not in ("browse", "open"):
            raise ValueError("请选择有效的本机目录。")
        folder = storage.db.parent if kind == "data" else storage.video
        try:
            if action == "open":
                folder.mkdir(parents=True, exist_ok=True)
                os.startfile(folder)
                return jsonify(ok=True)
            chooser = app.extensions.get("choose_directory", choose_directory)
            return jsonify(path=chooser(folder if folder.exists() else folder.parent))
        except (OSError, ImportError, RuntimeError) as exc:
            raise ValueError("无法打开目录，请手动填写完整路径。") from exc
