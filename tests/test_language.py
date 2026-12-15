import csv
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from clipworkbench import i18n, library, search
from clipworkbench.web import create_app


class Languages(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "test.sqlite3"
        self.app = create_app(self.db)
        self.client = self.app.test_client()
        self.headers = {"X-Clip-Workbench": "1"}

    def switch(self, language):
        return self.client.post("/api/language", headers=self.headers, json={"language": language})

    def test_preference_is_local_validated_and_persistent(self):
        self.assertEqual(self.client.get("/api/language").json["language"], "zh-CN")
        self.assertEqual(self.client.post("/api/language", json={"language": "en"}).status_code, 403)
        self.assertEqual(self.switch("ja").status_code, 200)
        for invalid in ("../ja", [], None, "zh", "fr"):
            self.assertEqual(self.switch(invalid).status_code, 400)
        client = create_app(self.db).test_client()
        for route in ("/", "/demos"):
            html = client.get(route).get_data(as_text=True)
            self.assertIn('<html lang="ja">', html)
            self.assertIn("クリップ検索", html)
        self.app.extensions["language"].path.write_bytes(b"\xff")
        self.assertEqual(i18n.Preference(self.db).value, "zh-CN")

    def test_catalogs_cover_ui_and_placeholders(self):
        root = Path(i18n.__file__).parent
        required = set(search.CLASSES.values()) | set(search.METHODS.values()) | set(search.HIGHLIGHTS.values())
        for path in [root / "templates/index.html", *(root / "static").glob("*.js")]:
            required.update(re.findall(r"""\bt\(["']([^"']+)["']""", path.read_text("utf-8")))
        for lang in ("en", "ko", "ja"):
            catalog = i18n.MESSAGES[lang]
            self.assertFalse(required - catalog.keys())
            self.assertEqual(catalog.keys(), i18n.MESSAGES["en"].keys())
            for text, translated in catalog.items():
                self.assertTrue(translated.strip())
                self.assertCountEqual(re.findall(r"\{\d+\}", text), re.findall(r"\{\d+\}", translated), text)
        weapons = json.loads((root / "weapon_catalog.json").read_text("utf-8"))
        self.assertEqual(weapons["names"].keys(), weapons["localized"].keys())
        self.assertTrue(all(len(pair) == 2 and all(pair) for pair in weapons["localized"].values()))

    def test_search_saved_clips_and_csv_keep_user_data(self):
        with library.connect(self.db) as db:
            demo = library.store_demo(db, "hash", "查找素材.dem", dict(
                format=3, intervalPerTick=.015, header=dict(ticks=2000, map="cp_process"),
                users={"1": dict(name="查找素材"), "2": dict(name="테스트")},
                deaths=[dict(killer=1, victim=2, tick=1100, weapon="rocketlauncher",
                             killer_class=3, victim_airborne=True)]))
        args = {"player": "u:1", "demo": demo}
        url = "/api/search"
        clip = self.client.get(url, query_string=args).json["results"][0]
        note = "已完成 · 保存 · 메모"
        for lang, name, header in [("en", "Rocket Launcher", "Demo"), ("ko", "로켓 발사기", "데모"),
                                   ("ja", "ロケットランチャー", "デモ"), ("zh-CN", clip["kills"][0]["label"], "录像")]:
            self.switch(lang)
            result = self.client.get(url, query_string=args).json
            found = result["results"][0]
            self.assertEqual(found["id"], clip["id"])
            self.assertEqual(found["kills"][0]["label"], name)
            self.assertEqual(found["player"], "查找素材")
            self.assertEqual(found["kills"][0]["victim"], "테스트")
            self.assertEqual(result["timelines"][0]["kills"][0]["label"], name)
            self.assertIn("로켓 발사기", [result["weapons"][0]["label"], *result["weapons"][0]["aliases"]])
            self.assertIn(name, self.client.get("/api/locate-tick?tick=1100").json["matches"][0]["weapons"])
            saved = self.client.post("/api/clips", headers=self.headers,
                                     json=dict(found, ordinals=[0], note=note))
            self.assertEqual(saved.json["clip"]["kills"][0]["label"], name)
            self.assertEqual(self.client.get("/api/clips").json["clips"][0]["kills"][0]["label"], name)
            content = self.client.get("/api/clips.csv").data.decode("utf-8-sig")
            fields, row = list(csv.reader(io.StringIO(content)))
            self.assertEqual(fields[0], header)
            self.assertEqual(row[3], name)
            self.assertEqual(row[12], note)
            self.assertEqual(row[0], "查找素材.dem")
            with library.connect(self.db) as db:
                stored = json.loads(db.execute("SELECT payload FROM clips").fetchone()[0])
                self.assertEqual(stored["kills"][0]["label"], clip["kills"][0]["label"])

    def test_messages_do_not_change_queue_or_user_text(self):
        job = dict(id="demo", state="running", title="已完成", message="第 1/2 段 · 复用 TF2 · 定位 Tick 321")
        self.app.extensions["renders"].jobs.append(job)
        self.switch("en")
        row = self.client.get("/api/renders").json["jobs"][0]
        self.assertEqual(row["message"], "Range 1/2 · Reusing TF2 · Seeking to tick 321")
        self.assertEqual(row["title"], "已完成")
        self.assertNotEqual(row["message"], job["message"])
        self.assertEqual(self.client.get("/api/search").json["error"], "Select a player first.")
        self.assertEqual(i18n.message("正在检查 查找素材 的可见区间", "en"), "Checking visibility for 查找素材")
