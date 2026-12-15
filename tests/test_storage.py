import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clipworkbench import library, render
from clipworkbench.web import create_app


class StorageTests(unittest.TestCase):
    headers = {"X-Clip-Workbench": "1"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.db = self.root / "old/workbench.sqlite3"
        self.data = self.root / "新 素材库"
        self.video = self.root / "新 成片"
        self.app = create_app(self.db)
        self.client = self.app.test_client()
        self.queue = self.app.extensions["renders"]

    def update(self, **kwargs):
        body = dict(data=str(self.data), video=str(self.video))
        body.update(kwargs)
        return self.client.post("/api/storage", json=body, headers=self.headers)

    def test_copy_and_switch_back_preserves_sources(self):
        raw = self.root / "local.dem"
        raw.write_bytes(b"original")
        digest = library.file_hash(raw)
        upload = self.db.parent / "uploads" / digest / "uploaded.dem"
        upload.parent.mkdir(parents=True)
        upload.write_bytes(raw.read_bytes())
        with library.connect(self.db) as db:
            demo = {"header": {"ticks": 2000}, "intervalPerTick": .015, "deaths": []}
            library.store_demo(db, digest, upload.name, demo, source=str(upload))
            db.commit()
            library.store_demo(db, "local", raw.name, demo, source=str(raw))
            db.execute("INSERT INTO presets VALUES('demo','{}')")
            db.execute("INSERT INTO clips(id,payload) VALUES('a','{}')")
        old_id = self.client.get("/api/health").text
        response = self.update()
        self.assertEqual(response.status_code, 200, response.text)
        copy = self.data / "uploads" / digest / "uploaded.dem"
        self.assertEqual(copy.read_bytes(), upload.read_bytes())
        stale = self.client.post("/api/storage", json={}, headers={**self.headers, "X-Clip-Library": old_id})
        self.assertEqual(stale.status_code, 409)
        client = create_app(self.db).test_client()
        self.assertEqual(client.get("/api/health").text, old_id)
        self.assertEqual(client.get("/api/storage").json["data"], str(self.data))
        self.assertEqual(client.get("/api/renders").json["directory"], str(self.video))
        with library.connect(self.data / self.db.name) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT source FROM demos")}, {str(raw), str(copy)})
            for table in ("presets", "clips"):
                self.assertEqual(db.execute("SELECT count(*) FROM " + table).fetchone()[0], 1)
        self.assertEqual(self.update(data=str(self.db.parent)).status_code, 400)
        self.assertEqual(self.update(data=str(self.db.parent), copy=False).status_code, 200)
        with library.connect(self.db) as db:
            self.assertIn(str(upload), {r[0] for r in db.execute("SELECT source FROM demos")})

    def test_failed_configuration_write_leaves_original_library_active(self):
        with patch.object(Path, "replace", side_effect=PermissionError):
            self.assertEqual(self.update().status_code, 400)
        self.assertFalse((self.data / self.db.name).exists())
        self.assertEqual(self.client.get("/api/storage").json["data"], str(self.db.parent))

    def test_invalid_and_busy_directories(self):
        self.assertEqual(self.client.post("/api/storage", json={}).status_code, 403)
        for value in ("", "foo", str(self.db), None, 42):
            self.assertEqual(self.update(video=value).status_code, 400)
        self.queue.active = object()
        self.assertEqual(self.update().status_code, 400)
        self.assertEqual(self.client.get("/api/storage").json["data"], str(self.db.parent))
        self.assertFalse(self.queue.changing_storage)

    def test_historical_edits_and_new_renders_use_their_own_directories(self):
        key = "9" * 32
        old = self.queue.root
        old.mkdir(parents=True)
        row = dict(id=key, state="done", title="video", settings=render.options({}), seconds=1)
        (old / (key + ".json")).write_text(json.dumps(row))
        (old / (key + ".mp4")).write_bytes(b"old")
        self.assertEqual(self.update(data=str(self.db.parent)).status_code, 200)
        url = "/api/renders/" + key
        self.assertEqual(self.client.post(url, json=dict(title="old"), headers=self.headers).status_code, 200)
        self.assertTrue((old / ("old_" + key + ".mp4")).exists())
        with self.client.get(url + "/video") as response:
            self.assertEqual(response.data, b"old")
        with patch.object(render, "prerequisites", return_value=""), \
                patch.object(render, "capture", side_effect=lambda *args: args[4].write_bytes(b"x"*2048)):
            self.queue.submit([dict(ranges=[(0, 20)], selected=1, duration=.3, demo={"name": "x"})],
                              render.options({}))
            if worker := self.queue.active:
                worker.join(5)
        self.assertEqual(len(list(self.video.glob("*.mp4"))), 1)
        restarted = create_app(self.db).test_client()
        jobs = restarted.get("/api/renders").json["jobs"]
        self.assertEqual({j["directory"] for j in jobs}, {str(old), str(self.video)})
        self.assertEqual(restarted.delete(url, headers=self.headers).status_code, 200)
        self.assertEqual(list(old.iterdir()), [])
        self.assertEqual(len(list(self.video.glob("*.mp4"))), 1)

    def test_both_import_methods_write_to_selected_library(self):
        self.assertEqual(self.update(copy=False).status_code, 200)
        demo = self.root / "recording.dem"
        demo.write_bytes(b"local")
        with patch.object(library, "parse_path", return_value={"header": {"ticks": 2000}, "deaths": []}):
            path_import = self.client.post("/api/import", json={"path": str(demo)}, headers=self.headers)
            upload = self.client.post("/api/import", data={"demos": (io.BytesIO(b"upload"), "upload.dem")},
                                      headers=self.headers)
        self.assertEqual(path_import.json["count"], 1)
        self.assertEqual(upload.json["count"], 1)
        with library.connect(self.db) as db:
            self.assertEqual(len(library.list_demos(db)), 0)
        with library.connect(self.data / self.db.name) as db:
            rows = library.list_demos(db)
            self.assertEqual(len(rows), 2)
            self.assertTrue(any(Path(r["source"]).is_relative_to(self.data / "uploads") for r in rows))
