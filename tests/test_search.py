import csv
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from clipworkbench import library, search
from clipworkbench.web import create_app
from clipworkbench.weapons import lookup_weapon


def event(tick, killer, victim, weapon="knife", **details):
    return dict(tick=tick, killer=killer, victim=victim, weapon=weapon, **details)


class SearchTests(unittest.TestCase):
    def setUp(self):
        project = tempfile.TemporaryDirectory()
        self.addCleanup(project.cleanup)
        path = Path(project.name) / "test.sqlite3"
        self.db_path = path
        self.client = create_app(path).test_client()
        self.headers = {"X-Clip-Workbench": "1"}
        common = dict(
            header=dict(ticks=4000, map="cp_dustbowl"), intervalPerTick=0.015,
            users={"5": {"name": "Target", "steamId": "[U:1:42]"}, "6": {"name": "One"},
                   "7": {"name": "Two"}, "8": {"name": "Three"}, "9": {"name": "Four"}},
        )
        events = [
            event(900, 5, 6, "knife", custom=2, killer_class=8),
            event(1000, 5, 7, "revolver", killer_class=8),
            event(1000, 6, 5, death_flags=0x20),
            event(1000, 5, 8, "revolver", killer_class=8, crit=2, weapon_def=61),
            event(1060, 5, 9, "revolver", killer_class=8, crit=1, weapon_def=61),
            event(1150, 5, 5),
            event(1200, 5, 7, "minigun", killer_class=6),
        ]
        with library.connect(path) as db:
            self.demo = library.store_demo(db, "hash", "one.dem", dict(common, deaths=events, format=2))
        with library.connect(path) as db:
            new_player = {"4444": {"name": "New Alias", "steamId": "STEAM_0:0:21"}}
            library.store_demo(db, "hash2", "two.dem",
                               dict(common, users=new_player, deaths=[event(205, 4444, 9)]))

    def search(self, **options):
        response = self.client.get("/api/search", query_string=dict(
            {"demo": self.demo, "player": "u:5"}, **options,
        ))
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def test_same_tick_feign_and_time_window_preserve_original_streak(self):
        data = self.search(mode="same", k=2, unit="tick", start=1000, end=1060)
        clip, = data["results"]
        self.assertEqual([kill["streak"] for kill in clip["kills"]], [2, 3])
        self.assertEqual([kill["tick"] for kill in clip["kills"]], [1000, 1000])
        self.assertEqual(data["timelines"][0]["deaths"], [])

    def test_first_visit_shows_kills_and_quick_counts_share_filter_scope(self):
        data = self.search()
        self.assertEqual(len(data["results"]), 5)
        self.assertEqual(data["summary"], {"kills": 5, "highlights": 0, "fast": 1})
        self.assertEqual(len(self.search(k=4, seconds=8)["results"]), 1)
        filtered = self.search(mode="fast", method="backstab")
        self.assertEqual(filtered["results"], [])
        self.assertEqual(filtered["summary"], {"kills": 1, "highlights": 0, "fast": 0})
        timeline, = filtered["timelines"]
        self.assertEqual(timeline["total_kills"], 5)
        self.assertEqual([kill["tick"] for kill in timeline["kills"]], [900])
        narrow = self.search(mode="single", unit="tick", start=1000, end=1000)
        self.assertEqual(narrow["summary"]["kills"], 2)
        self.assertEqual(narrow["summary"]["fast"], 0)

    def test_player_visits_count_distinct_recordings(self):
        with library.connect(self.db_path) as db:
            db.execute("INSERT INTO players VALUES (?, ?, ?, ?)", (self.demo, 405, "Reconnect", "42"))
            player, = library.people(db)
        self.assertEqual(player["demos"], 2)
        self.assertEqual(player["name"], "New Alias")
        self.assertIn("Reconnect", player["aliases"])
        self.assertNotIn("New Alias", player["aliases"])
        self.assertEqual(len(player["aliases"]), len(set(player["aliases"])))

    def test_tick_lookup_distinguishes_exact_hits_from_pre_roll_and_groups_simultaneous_events(self):
        def locate(tick, before=5):
            response = self.client.get("/api/locate-tick", query_string={"tick": tick, "before": before})
            self.assertEqual(response.status_code, 200)
            return response.get_json()["matches"]

        hit, = locate(667)
        self.assertEqual((hit["first"], hit["count"], hit["exact"]), (1000, 2, False))
        self.assertEqual(locate(667, before=0), [])
        self.assertEqual(locate(1150), [])  # self kill
        exact, padded = locate(900, before=1.5)
        self.assertEqual((exact["first"], exact["exact"]), (900, True))
        self.assertEqual((padded["first"], padded["exact"]), (1000, False))
        for tick in ("", "oops", "-1", "1.5"):
            self.assertEqual(self.client.get("/api/locate-tick", query_string={"tick": tick}).status_code, 400)

    def test_tick_lookup_keeps_other_recordings_and_uses_each_interval(self):
        with library.connect(self.db_path) as db:
            library.store_demo(db, "extra", "extra.dem", dict(
                intervalPerTick=0.01, header={"ticks": 1400}, users={"5": {"name": "Target"}},
                deaths=[event(1167, 5, 9)]))
        hits = self.client.get("/api/locate-tick?tick=667").get_json()["matches"]
        self.assertEqual({(hit["demo"], hit["first"]) for hit in hits}, {("one.dem", 1000), ("extra.dem", 1167)})

    def test_valve_custom_kill_ids_do_not_shift_after_wrench_fix(self):
        for code in (7, 9, 10, 13, 15, 21, 24, 29, 33, 38, 52, 62, 82, 86):
            self.assertEqual(search.kill_methods({"custom": code}, "player"), ["taunt"])
        for code in (6, 8, 12, 14, 20, 23, 28, 32, 37, 51, 61, 81, 85):
            self.assertNotIn("taunt", search.kill_methods({"custom": code}, "player"))
        for code, tag in [(16, "telefrag"), (40, "environment"), (51, "headshot")]:
            self.assertIn(tag, search.kill_methods({"custom": code}, "player"))
            self.assertNotIn(tag, search.kill_methods({"custom": code - 1}, "player"))
        self.assertIn("taunt", search.kill_methods({}, "taunt_medic"))

    def test_special_methods_class_item_and_time(self):
        clip, = self.search(mode="single", **{"class": 8, "method": "critical",
                                           "weapon": "item:61", "start": "00:15", "end": "00:15"})["results"]
        self.assertEqual(clip["kills"][0]["victim"], "Three")
        upcoming, = self.search(mode="single", unit="tick", start=1200)["results"]
        self.assertEqual(upcoming["kills"][0]["streak"], 1)

    def test_life_switch_and_cross_demo_identity(self):
        clips = self.search(mode="life", k=4)["results"]
        self.assertEqual([len(clip["kills"]) for clip in clips], [4])
        switched, = self.search(mode="switch", k=4, seconds=3)["results"]
        self.assertEqual((switched["first"], switched["last"]), (900, 1060))
        cross = self.search(demo="", player="s:42", mode="single")["results"]
        self.assertEqual({clip["player"] for clip in cross}, {"Target", "New Alias"})

    def test_save_dedup_and_csv(self):
        clip, = self.search(mode="single", method="backstab")["results"]
        payload = dict(id=clip["id"], demo_id=clip["demo_id"], user=clip["user"],
                       ordinals=[clip["kills"][0]["ordinal"]], start=clip["start"], end=clip["end"],
                       note="=1+1", status="recorded")
        for _ in range(2):
            res = self.client.post("/api/clips", json=payload, headers=self.headers)
            self.assertEqual(res.status_code, 200, res.get_json())
        self.assertEqual(len(self.client.get("/api/clips").get_json()["clips"]), 1)
        response = self.client.get("/api/clips.csv?status=recorded")
        row, = csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")))
        self.assertEqual(row["备注"], "'=1+1")
        self.assertEqual(row["逐杀 tick"], "900")
        self.assertEqual(row["武器英文"], "Knife")

    def test_stale_saved_labels_are_recomputed_without_changing_notes_or_trim(self):
        clip, = self.search(mode="single", method="backstab")["results"]
        body = dict(id=clip["id"], demo_id=self.demo, user=5, ordinals=[0], start=800, end=950,
                    note="保留备注", status="recorded")
        self.assertEqual(self.client.post("/api/clips", json=body, headers=self.headers).status_code, 200)
        with library.connect(self.db_path) as db:
            db.execute("""UPDATE clips SET payload=json_set(payload,'$.kills[0].methods',json('["taunt"]'))""")
        saved, = self.client.get("/api/clips").get_json()["clips"]
        self.assertEqual(saved["kills"][0]["methods"], ["backstab"])
        self.assertEqual([saved[key] for key in ("start", "end", "note", "status")], [800, 950, "保留备注", "recorded"])
        exported = self.client.get("/api/clips.csv").data.decode("utf-8-sig")
        row, = csv.DictReader(io.StringIO(exported))
        self.assertEqual(row["击杀方式"], "背刺")

    def test_weapon_names_and_compatible_item_refinement(self):
        self.assertEqual(lookup_weapon("claidheamohmor")["zh"], "摩尔巨剑")
        self.assertEqual(lookup_weapon("ai_flamethrower")["zh"], "诺斯魔焰")
        self.assertEqual(lookup_weapon("scattergun")["zh"], "猎枪")
        self.assertEqual(lookup_weapon("shotgun")["zh"], "霰弹枪")
        self.assertEqual(lookup_weapon("sniperrifle", "sniperrifle", 851)["en"], "AWPer Hand")
        self.assertEqual(lookup_weapon("tf_projectile_pipe_remote", "", 1151)["key"],
                         lookup_weapon("tf_projectile_pipe_remote")["key"])
        self.assertEqual(lookup_weapon("future_event")["zh"], "future_event")
        clip, = self.search(mode="single", weapon="weapon:Knife")["results"]
        self.assertEqual(clip["kills"][0]["weapon_en"], "Knife")

    def test_highlights_require_victim_evidence_and_respect_projectile_identity(self):
        events = [
            event(100, 5, 6, "tf_projectile_rocket", killer_class=3, victim_airborne=True),
            event(110, 5, 6, "rocketlauncher_directhit", killer_class=3, custom=28, victim_airborne=False),
            event(120, 5, 6, "quake_rl", killer_class=3, rocket_jump=True),
            event(130, 5, 6, "sniperrifle", killer_class=2, custom=1, victim_airborne=True),
            event(140, 5, 6, "deflect_rocket", killer_class=7),
            event(150, 5, 6, "deflect_promode", killer_class=7),
            event(160, 5, 6, "tf_projectile_arrow", killer_class=2, custom=1, weapon_def=1092),
            event(170, 5, 6, "crusaders_crossbow", killer_class=5),
            event(180, 5, 6, "tf_projectile_pipe_remote", killer_class=4, weapon_def=1151),
            event(190, 5, 6, "deflect_sticky", killer_class=7),
        ]
        with library.connect(self.db_path) as db:
            demo = library.store_demo(db, "highlights", "highlights.dem", dict(
                format=3, header={"ticks": 300}, intervalPerTick=0.015,
                users={"5": {"name": "Target"}}, deaths=events,
            ))
        expected = {"soldier_air_rocket": [100], "sniper_airshot": [130], "pyro_reflect_rocket": [140],
                    "bow": [160], "bow_headshot": [160], "sticky": [180], "any": [100, 130, 140, 160, 180]}
        for highlight, ticks in expected.items():
            with self.subTest(highlight=highlight):
                data = self.search(demo=demo, highlight=highlight)
                self.assertEqual(data["summary"]["highlights"], len(expected["any"]))
                self.assertEqual([clip["first"] for clip in data["results"]], ticks)
                self.assertEqual([kill["tick"] for kill in data["timelines"][0]["kills"]], ticks)
        coverage = self.search(demo=demo, highlight="soldier_air_rocket")
        self.assertEqual(coverage["unknown_airborne"], 1)
        self.assertEqual(coverage["older_indexes"], 0)
        self.assertEqual(self.search(highlight="sniper_airshot")["older_indexes"], 1)

    def test_demo_index_removal_protects_saved_clips(self):
        clip, = self.search(mode="single", method="backstab")["results"]
        payload = dict(id=clip["id"], demo_id=clip["demo_id"], user=clip["user"],
                       ordinals=[clip["kills"][0]["ordinal"]], start=clip["start"], end=clip["end"])
        self.assertEqual(self.client.post("/api/clips", json=payload, headers=self.headers).status_code, 200)
        records = self.client.get("/api/library").get_json()["demos"]
        ids = [row["id"] for row in records]
        self.assertEqual(next(row["clips"] for row in records if row["id"] == self.demo), 1)
        blocked = self.client.post("/api/demos/remove", json={"ids": ids}, headers=self.headers)
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(blocked.get_json()["blocked"], [self.demo])
        self.assertEqual(len(self.client.get("/api/library").get_json()["demos"]), 2)
        self.client.delete("/api/clips/" + clip["id"], headers=self.headers)
        removed = self.client.post("/api/demos/remove", json={"ids": ids}, headers=self.headers)
        self.assertEqual(removed.get_json()["removed"], sorted(ids))

    def test_playback_command_matches_the_indexed_recording(self):
        source = self.db_path.parent / "round clip.dem"
        source.write_bytes(b"indexed recording")
        tf = self.db_path.parent / "tf"
        (tf / "demos").mkdir(parents=True)
        game_demo = tf / "demos" / source.name
        game_demo.write_bytes(b"different recording")
        with library.connect(self.db_path) as db:
            demo_id = library.store_demo(db, library.file_hash(source), source.name, {}, source)

        with patch.dict(os.environ, {"TF2_GAME_DIR": str(tf)}):
            route = f"/api/demos/{demo_id}/playback"
            fallback = self.client.get(route).get_json()
            self.assertEqual(fallback, {"source": str(source.resolve()), "command": None})
            game_demo.write_bytes(source.read_bytes())
            source.unlink()
            playback = self.client.get(route).get_json()
            self.assertEqual(playback, {
                "source": str(game_demo.resolve()),
                "command": 'playdemo "demos/round clip.dem"',
            })
