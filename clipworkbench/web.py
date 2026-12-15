import csv
import io
import json
import re
import sqlite3
import tempfile
from pathlib import Path
from subprocess import TimeoutExpired

from flask import Flask, Response, jsonify, render_template, request

from .i18n import current, translate as t
from . import i18n, library, playback, render, search, storage


def refresh_tags(db, clips, locale="zh-CN"):
    """Recompute saved labels from the matching raw event, keeping user edits."""
    events = {}
    for clip in clips:
        demo_id = clip["demo_id"]
        if demo_id not in events:
            row = db.execute("SELECT payload FROM demos WHERE id=?", (demo_id,)).fetchone()
            events[demo_id] = json.loads(row[0]).get("deaths", []) if row else []
        deaths = events[demo_id]
        for kill in clip["kills"]:
            ordinal = kill.get("ordinal")
            if isinstance(ordinal, int) and 0 <= ordinal < len(deaths):
                event = deaths[ordinal]
                if event.get("tick") == kill["tick"] and event.get("killer") == clip["user"]:
                    kill["methods"] = search.kill_methods(event, kill["weapon"])
            search.translate_kill(kill, locale)
            search.tag_highlights(kill)


def create_app(db_path=None):
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=2 * 1024**3, MAX_FORM_PARTS=32,
                      TRUSTED_HOSTS=["127.0.0.1", "localhost"])
    db_path = Path(db_path or library.DEMO_DIR / "workbench.sqlite3")
    paths = storage.Storage(db_path)
    i18n.register(app, paths.anchor)
    render.register(app, paths)

    @app.before_request
    def protect_local_writes():
        if request.method in {"POST", "DELETE"} and request.headers.get("X-Clip-Workbench") != "1":
            return jsonify(error="请从本地工作台执行此操作。"), 403

    storage.register(app, paths)

    @app.errorhandler(ValueError)
    def bad_request(error):
        return jsonify(error=str(error) if type(error) is ValueError else "输入无效。"), 400

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error="一次上传不能超过 2 GB。可以直接输入本地录像路径。"), 413

    @app.get("/")
    @app.get("/demos")
    def index():
        page = "demos" if request.path == "/demos" else "search"

        def labels(mapping):
            return {key: t(name) for key, name in mapping.items()}

        return render_template("index.html", classes=labels(search.CLASSES), methods=labels(search.METHODS),
                               highlights=labels(search.HIGHLIGHTS), page=page, identity=library.library_identity(paths.db),
                               locale=current(), languages=i18n.LANGUAGES, messages=i18n.MESSAGES[current()], t=t)

    @app.get("/api/health")
    def health():
        return Response(library.library_identity(db_path), mimetype="text/plain")

    @app.get("/api/library")
    def list_library():
        with library.connect(paths.db) as db:
            return jsonify(demos=library.list_demos(db))

    @app.get("/api/demos/<int:demo_id>/playback")
    def demo_playback(demo_id):
        with library.connect(paths.db) as db:
            row = db.execute("SELECT name, source, hash FROM demos WHERE id=?", (demo_id,)).fetchone()
        if row is None:
            return jsonify(error="找不到这份录像。"), 404
        return jsonify(playback.replay_source(row))

    @app.get("/api/players")
    def list_players():
        demo_id = request.args.get("demo", "", type=str)
        with library.connect(paths.db) as db:
            return jsonify(players=library.people(db, int(demo_id) if demo_id else None))

    @app.get("/api/search")
    def run_search():
        with library.connect(paths.db) as db:
            return jsonify(search.find_clips(db, request.args, current()))

    @app.get("/api/locate-tick")
    def locate_tick():
        with library.connect(paths.db) as db:
            return jsonify(matches=search.locate_tick(db, request.args, current()))

    @app.post("/api/import")
    def import_files():
        results = []
        if request.is_json:
            body = request.get_json()
            if not isinstance(body, dict):
                raise ValueError("请输入本地文件路径。")
            source = str(body.get("path", "")).strip().strip('"')
            if not source:
                raise ValueError("请输入本地文件路径。")
            path = Path(source).expanduser()
            if body.get("kind") == "legacy":
                try:
                    return jsonify(imported=[], count=library.import_legacy(paths.db, path), errors=[], results=[])
                except (OSError, sqlite3.Error) as error:
                    raise ValueError(f"无法读取旧库。{error}") from error
            candidates = sorted(path.glob("*")) if path.is_dir() else [path]
            candidates = [candidate for candidate in candidates if candidate.suffix.lower() == ".dem" and candidate.is_file()]
            if not candidates:
                raise ValueError("在该路径没有找到 .dem 文件。")
            for candidate in candidates:
                try:
                    demo_id = library.import_demo(paths.db, candidate)
                    results.append(dict(name=candidate.name, id=demo_id))
                except (OSError, ValueError, TimeoutExpired) as error:
                    results.append(dict(name=candidate.name, error=str(error)))
        else:
            upload_root = paths.db.parent / "uploads"
            upload_root.mkdir(exist_ok=True)
            for upload in request.files.getlist("demos"):
                name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1]
                if Path(name).suffix.lower() != ".dem":
                    results.append(dict(name=name, error="请选择 .dem 文件。"))
                    continue
                with tempfile.TemporaryDirectory(dir=upload_root) as tmp:
                    incoming = Path(tmp) / name
                    try:
                        upload.save(incoming)
                        destination = upload_root / library.file_hash(incoming)
                        destination.mkdir(exist_ok=True)
                        target = next(destination.glob("*.dem"), destination / name)
                        created = not target.exists()
                        if created:
                            incoming.replace(target)
                        try:
                            demo_id = library.import_demo(paths.db, target)
                        except (OSError, ValueError, TimeoutExpired):
                            if created:
                                target.unlink(missing_ok=True)
                            raise
                        results.append(dict(name=name, id=demo_id))
                    except (OSError, ValueError, TimeoutExpired) as error:
                        results.append(dict(name=name, error=str(error)))
        imported = [result["id"] for result in results if "id" in result]
        for result in results:
            if "error" in result:
                result["error"] = i18n.message(result["error"])
        errors = [f"{result['name']} · {result['error']}" for result in results if "error" in result]
        return jsonify(imported=imported, count=len(set(imported)), errors=errors, results=results)

    @app.post("/api/demos/<int:demo_id>/link")
    def link_demo(demo_id):
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("path"), str):
            raise ValueError("请粘贴原始 .dem 的完整路径。")
        path = Path(body["path"].strip().strip('"')).expanduser()
        try:
            library.import_demo(paths.db, path, expected_id=demo_id)
        except (OSError, TimeoutExpired) as error:
            raise ValueError(f"无法关联 Demo。{error}") from error
        return jsonify(source=str(path.resolve()))

    @app.post("/api/demos/<int:demo_id>/reparse")
    def reparse_demo(demo_id):
        with library.connect(paths.db) as db:
            row = db.execute("SELECT source FROM demos WHERE id=?", (demo_id,)).fetchone()
        if row is None:
            return jsonify(error="找不到这份录像的索引。"), 404
        if not row["source"]:
            raise ValueError("请先关联原始录像。")
        path = Path(row["source"])
        try:
            library.import_demo(paths.db, path, expected_id=demo_id, reparse=True)
        except (OSError, TimeoutExpired) as error:
            raise ValueError(f"无法重新解析 Demo。{error}") from error
        return jsonify(id=demo_id, source=str(path))

    @app.post("/api/demos/remove")
    def remove_demos():
        body = request.get_json(silent=True)
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or not ids or any(type(id_) is not int or not 0 < id_ < 2**63 for id_ in ids):
            raise ValueError("请选择要移除的录像。")
        with library.connect(paths.db) as db:
            removed, blocked = library.remove_demos(db, ids)
        if blocked:
            return jsonify(error="选中的录像含有收藏片段。请先在素材箱中移除相关片段。", blocked=blocked), 409
        return jsonify(removed=removed)

    @app.get("/api/clips")
    def list_clips():
        with library.connect(paths.db) as db:
            clips = [json.loads(row[0]) for row in db.execute(
                "SELECT payload FROM clips ORDER BY saved_at DESC, rowid DESC"
            )]
            refresh_tags(db, clips, current())
        return jsonify(clips=clips)

    @app.post("/api/clips")
    def save_clip():
        body = request.get_json()
        start, end = int(body["start"]), int(body["end"])
        status = body.get("status", "queued")
        if status not in {"queued", "recorded"}:
            raise ValueError("无效的录制状态。")
        with library.connect(paths.db) as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT payload FROM clips WHERE id=?", (body.get("id"),)).fetchone()
            if prior:
                clip = json.loads(prior[0])
            else:
                demo = db.execute("SELECT * FROM demos WHERE id=?", (int(body["demo_id"]),)).fetchone()
                if demo is None:
                    raise ValueError("找不到片段的 Demo。")
                who = int(body["user"])
                names = dict(db.execute("SELECT user_id,name FROM players WHERE demo_id=?", (demo["id"],)))
                kills, _ = search.player_events(demo, names, who)
                ordinals = set(body["ordinals"])
                matched = [kill for kill in kills if kill["ordinal"] in ordinals]
                if not matched or len(matched) != len(ordinals):
                    raise ValueError("找不到这段素材的击杀。请重新查询。")
                clip = search.make_clip(demo, who, matched)
                if clip["id"] != body.get("id"):
                    raise ValueError("片段已变化。请重新查询。")
            if not 0 <= start <= clip["first"] <= clip["last"] <= end <= clip["extent"]:
                raise ValueError("入点和出点必须覆盖全部击杀，并位于 Demo 范围内。")
            if prior:
                refresh_tags(db, [clip])
            clip.update(start=start, end=end, note=str(body.get("note", ""))[:1000], status=status)
            db.execute(
                """INSERT INTO clips(id,payload) VALUES (?,?) ON CONFLICT(id)
                   DO UPDATE SET payload=excluded.payload""",
                (clip["id"], json.dumps(clip, ensure_ascii=False)),
            )
        for kill in clip["kills"]:
            search.translate_kill(kill, current())
        return jsonify(clip=clip)

    @app.delete("/api/clips/<clip_id>")
    def remove_clip(clip_id):
        with library.connect(paths.db) as db:
            db.execute("DELETE FROM clips WHERE id=?", (clip_id,))
        return jsonify(ok=True)

    @app.get("/api/clips.csv")
    def export_clips():
        status = request.args.get("status", "")
        with library.connect(paths.db) as db:
            clips = [json.loads(row[0]) for row in db.execute("SELECT payload FROM clips ORDER BY saved_at DESC")]
            refresh_tags(db, clips, current())
            sources = dict(db.execute("SELECT id,source FROM demos"))
        rows = io.StringIO(newline="")
        writer = csv.writer(rows)
        writer.writerow(map(t, ["录像", "地图", "玩家", "武器", "击杀方式", "击杀数", "逐杀 tick", "入点 tick",
                                "出点 tick", "入点秒数", "出点秒数", "录制状态", "备注", "录像路径", "武器英文", "精彩一击"]))
        for clip in clips:
            if status and status != clip["status"]:
                continue
            interval = clip["interval"]
            weapon_names = list(dict.fromkeys(kill["label"] for kill in clip["kills"]))
            english_names = dict.fromkeys(kill["weapon_en"] for kill in clip["kills"] if kill["weapon_en"])
            highlights = dict.fromkeys(t(search.HIGHLIGHTS[tag]) for kill in clip["kills"] for tag in kill["highlights"])
            methods = dict.fromkeys(t(search.METHODS[tag]) for kill in clip["kills"] for tag in kill["methods"])
            map_name = t("未知地图") if clip["map"] == "未知地图" else clip["map"]
            values = [clip["demo"], map_name, clip["player"], " / ".join(weapon_names), " / ".join(methods),
                      len(clip["kills"]), " ".join(str(kill["tick"]) for kill in clip["kills"]),
                      clip["start"], clip["end"], round(clip["start"] * interval, 3) if interval else "",
                      round(clip["end"] * interval, 3) if interval else "",
                      t("已录制" if clip["status"] == "recorded" else "待录制"), clip["note"],
                      sources.get(clip["demo_id"]) or "", " / ".join(english_names), " / ".join(highlights)]
            writer.writerow([
                "'" + value if isinstance(value, str) and re.match(r"^\s*[=+@-]|^[\t\r\n]", value) else value
                for value in values
            ])
        return Response("\ufeff" + rows.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=tf2-clips.csv"})

    @app.get("/api/presets")
    def list_presets():
        with library.connect(paths.db) as db:
            return jsonify(presets=[dict(name=row["name"], values=json.loads(row["payload"])) for row in
                                    db.execute("SELECT name,payload FROM presets ORDER BY name COLLATE NOCASE")])

    @app.post("/api/presets")
    def save_preset():
        body = request.get_json()
        name, values = str(body.get("name", "")).strip(), body.get("values", {})
        if not 1 <= len(name) <= 48:
            raise ValueError("请输入 1–48 个字符的预设名。")
        fields = {"mode", "weapon", "method", "class", "highlight", "k", "seconds", "before", "after", "sort"}
        values = {key: str(value) for key, value in values.items() if key in fields}
        search.options(values)
        with library.connect(paths.db) as db:
            db.execute(
                """INSERT INTO presets(name,payload) VALUES (?,?) ON CONFLICT(name)
                   DO UPDATE SET payload=excluded.payload""", (name, json.dumps(values)),
            )
        return jsonify(ok=True)

    @app.delete("/api/presets")
    def remove_preset():
        with library.connect(paths.db) as db:
            db.execute("DELETE FROM presets WHERE name=?", (request.args.get("name", ""),))
        return jsonify(ok=True)

    return app
