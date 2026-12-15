import contextlib
import json
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from clipworkbench import camera, library, playback, render, session
from clipworkbench.web import create_app


class RenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.sqlite3"
        self.app = create_app(self.path)
        self.client = self.app.test_client()
        with library.connect(self.path) as db:
            did = library.store_demo(db, "abc", "match.dem", {
                "header": {"ticks": 25000}, "intervalPerTick": .015, "deaths": []})
            db.commit()
            other = library.store_demo(db, "def", "other.dem", {
                "header": {"ticks": 25000}, "intervalPerTick": .015, "deaths": []})
            self.other = dict(demo_id=other, start=19000, end=19859)
            self.clip = dict(demo_id=did, start=19326, end=19859)
            db.execute("INSERT INTO clips(id,payload) VALUES (?,?)", ("saved", json.dumps(self.clip)))
        self.headers = {"X-Clip-Workbench": "1"}

    def submit(self, **body):
        return self.client.post("/api/renders", json=body, headers=self.headers)

    def rows(self):
        return self.client.get("/api/renders").get_json()["jobs"]

    def existing_movie(self):
        root = self.app.extensions["renders"].root
        root.mkdir(parents=True, exist_ok=True)
        key = "a" * 32
        row = dict(id=key, title="match.dem · 100–400", state="done", seconds=4.5,
                   settings=render.options({}), message="已完成")
        (root / (key + ".json")).write_text(json.dumps(row), encoding="utf8")
        (root / (key + ".mp4")).write_bytes(b"sample")
        self.app = create_app(self.path)
        self.client = self.app.test_client()
        return root, key, "/api/renders/" + key

    def test_edit_restart_download_delete(self):
        root, key, url = self.existing_movie()
        self.assertEqual(self.client.delete(url).status_code, 403)
        for body in [None, {}, dict(title="  "), dict(title="abc", note="x"*1001)]:
            self.assertEqual(self.client.post(url, json=body, headers=self.headers).status_code, 400)
        res = self.client.post(url, json=dict(title="高光", note="剪辑素材"), headers=self.headers)
        self.assertEqual(res.status_code, 200)
        self.assertFalse((root / (key + ".mp4")).exists())
        self.client = create_app(self.path).test_client()
        movie, = self.rows()
        self.assertEqual(movie["note"], "剪辑素材")
        self.assertIn("match.dem", movie["originalTitle"])
        self.assertEqual((root / movie["filename"]).read_bytes(), b"sample")
        with self.client.get(url + "/video?download=1") as response:
            self.assertEqual(response.data, b"sample")
            self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertEqual(self.client.delete(url, headers=self.headers).status_code, 200)
        self.assertEqual(list(root.iterdir()), [])
        self.assertEqual(self.client.get(url + "/video").status_code, 404)

    def test_merge_lock_and_busy_movie(self):
        root, key, url = self.existing_movie()
        queue = self.app.extensions["renders"]
        queue.jobs.append(dict(id="b"*32, sources=[key], state="waiting"))
        self.assertEqual(self.client.delete(url, headers=self.headers).status_code, 400)
        queue.jobs.pop()
        with patch.object(Path, "unlink", side_effect=PermissionError):
            self.assertEqual(self.client.delete(url, headers=self.headers).status_code, 409)
        self.assertTrue((root / (key + ".json")).is_file())
        self.assertEqual(len(self.rows()), 1)
        res = self.client.post(url, headers=self.headers, json=dict(title="../test:clip"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual((root / self.rows()[0]["filename"]).resolve().parent, root.resolve())

    def wait(self):
        worker = self.app.extensions["renders"].active
        if worker:
            worker.join(4)
            self.assertFalse(worker.is_alive())

    def test_validation_before_launch(self):
        self.assertEqual(self.client.post("/api/renders", json={}).status_code, 403)
        for items in [[], ["bad"], [{"id": "gone"}], [dict(self.clip, end=1)],
                      [dict(self.clip, start=True)], [dict(self.clip, end=30000)],
                      [dict(self.clip, start="19326;quit")]]:
            self.assertEqual(self.submit(clips=items).status_code, 400)
        for change in [dict(height=480), dict(audio=1), dict(fps=0), dict(fastSeek="1"), dict(engine="other")]:
            self.assertEqual(self.submit(clips=[self.clip], **change).status_code, 400)
        self.assertEqual(self.rows(), [])

    def test_script_uses_exact_tick_range_and_pre_roll(self):
        for hide in (False, True):
            text = render.make_vdm([(19326, 19859)], .015, "cwtest", render.options({"hideHud": hide}))
            self.assertIn('skiptotick "19303"', text)
            self.assertIn('starttick "19326"\ncommands "startmovie cwtest/s0/frame"', text)
            self.assertIn('starttick "19859"\ncommands "endmovie', text)
            self.assertEqual("r_drawvgui 0" in text, hide)
            self.assertTrue(text.index("endmovie") < text.index('quit'))
        self.assertNotIn("SkipAhead", render.make_vdm([(0, 200)], .015, "cwtest", render.options({})))

    def test_only_notification_keypresses_in_private_console_packets_are_muted(self):
        header = bytearray(1072)
        struct.pack_into("<8sII", header, 0, b"HL2DEMO", 3, 24)
        header[796:799] = b"tf\0"

        def packet(kind, payload, tick=0):
            extra = {1: 84, 2: 84, 5: 4}.get(kind, 0)
            return struct.pack("<Bi", kind, tick) + bytes(extra) + struct.pack("<I", len(payload)) + payload

        trigger = b"cl_trigger_first_notification\0"
        decline = b" CL_DECLINE_FIRST_NOTIFICATION;\n\0"
        # A network packet can contain a byte-for-byte copy of a console packet.
        # Neither that data nor commands with arguments should be rewritten.
        prefix = (header + packet(1, b"init") + struct.pack("<Bi", 3, 0) +
                  packet(2, packet(4, trigger)) + packet(5, trigger) + packet(6, trigger) +
                  packet(8, trigger) + packet(4, b"echo " + trigger) + packet(4, b"gameui_hide\0"))
        tail = b"\x07\0\0\0" + packet(4, trigger)
        original = prefix + packet(4, trigger, 12511) + packet(4, decline, 30000) + tail
        expected = (prefix + packet(4, b" " * (len(trigger)-1) + b"\0", 12511) +
                    packet(4, b" " * (len(decline)-1) + b"\0", 30000) + tail)
        source = self.path.parent / "source.dem"
        source.write_bytes(original)
        demo = dict(hash=library.file_hash(source))
        with contextlib.ExitStack() as cleanup:
            render.prepare_demo(cleanup, source.parent, "private", demo, source, "demoactions\n{}")
            copy = source.with_name("private.dem")
            self.assertEqual(playback.suppress_recorded_notifications(copy), 2)
            self.assertEqual(copy.read_bytes(), expected)
            self.assertEqual(playback.suppress_recorded_notifications(copy), 0)
        self.assertFalse(copy.exists())
        self.assertEqual(source.read_bytes(), original)

    def test_notification_filter_stops_on_unknown_or_truncated_demo_data(self):
        copy = self.path.parent / "private.dem"
        header = bytearray(1072)
        struct.pack_into("<8sII", header, 0, b"HL2DEMO", 3, 24)
        header[796:799] = b"tf\0"
        command = struct.pack("<BiI", 4, 12, 30) + b"cl_trigger_first_notification\0"
        for data in [b"", header + command[:-1], header + command[:7], header + b"\xff" + command,
                     header + struct.pack("<BiI", 4, 12, 0xffffffff) + command,
                     header.replace(b"tf\0", b"xx\0") + command,
                     header[:8] + b"\x04" + header[9:] + command]:
            copy.write_bytes(data)
            self.assertEqual(playback.suppress_recorded_notifications(copy), 0)
            self.assertEqual(copy.read_bytes(), data)

    def test_overlap_chain_duplicates_and_gaps(self):
        clips = [dict(self.clip, start=a, end=b) for a, b in [
            (900, 1000), (100, 200), (100, 200), (120, 160), (300, 400),
            (200, 250), (240, 310), (880, 960)]]
        with library.connect(self.path) as db:
            jobs = render.inputs(db, dict(clips=clips))
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["ranges"], [(100, 400), (880, 1000)])
        self.assertAlmostEqual(jobs[0]["duration"], 6.3)
        text = render.make_vdm(jobs[0]["ranges"], .015, "cwtest", render.options({}))
        self.assertEqual(text.count("startmovie"), 2)
        self.assertEqual(text.count("endmovie"), 2)
        self.assertEqual(text.count("quit"), 1)
        self.assertIn('skiptotick "857"', text)
        self.assertLess(text.index("endmovie"), text.index("cwtest/s1/frame"))

    def test_opt_in_fast_seek_restores_capture_rate_before_each_take(self):
        ranges = [(1500, 1700), (3300, 3600), (3650, 3850)]
        default = render.make_vdm(ranges, .015, "cwtest", render.options({}))
        self.assertNotIn("host_framerate", default)
        for fps in (30, 60, 120):
            settings = render.options(dict(fastSeek=True, fps=fps))
            text = render.make_vdm(ranges, .015, "cwtest", settings, dict(user=2), True)
            self.assertEqual(text.count("host_framerate 0"), 2)
            self.assertEqual(text.count(f"host_framerate {fps}"), 2)
            sections = text.split('commands "endmovie"')
            for section, (start, _) in zip(sections, ranges[:2]):
                self.assertLess(section.index("host_framerate 0"), section.index("SkipAhead"))
                self.assertLess(section.index("SkipAhead"), section.index(f"host_framerate {fps}"))
                self.assertIn(f'starttick "{start-21}"\ncommands "host_framerate {fps}"', section)
                self.assertLess(section.index(f"host_framerate {fps}"), section.index("spec_player"))
                self.assertLess(section.index("spec_player"), section.index("startmovie"))
            self.assertNotIn("host_framerate", sections[2])
            self.assertNotIn("host_framerate", render.make_vdm([(0, 90)], .015, "cwtest", settings))
        self.assertNotIn("host_framerate", render.playback_vdm(33905))

    @patch("clipworkbench.render.prerequisites", return_value="")
    def test_one_capture_per_demo(self, _):
        def write(job, settings, tf, encoder, target, cancel, status):
            target.write_bytes(b"x" * 2048)
        with patch.object(render, "capture", side_effect=write) as capture:
            self.submit(clips=[{"id": "saved"}, dict(self.clip, start=100, end=200),
                               dict(self.clip, start=150, end=300)], merge=True)
            self.wait()
            capture.assert_called_once()
        row, = self.rows()
        self.assertEqual(row["ranges"], [[100, 300], [19326, 19859]])
        self.assertEqual(row["selected"], 3)
        self.assertTrue(row["settings"]["background"])

    @patch("clipworkbench.render.launch_playback")
    def test_quick_play(self, launch):
        url = f"/api/demos/{self.clip['demo_id']}/play"
        for tick in [-1, 25000, True, "5;quit"]:
            self.assertEqual(self.client.post(url, headers=self.headers, json=dict(tick=tick)).status_code, 400)
        launch.assert_not_called()
        self.assertEqual(self.client.post(url, headers=self.headers, json=dict(tick=19326)).status_code, 200)
        launch.assert_called_once()
        script = render.playback_vdm(19326)
        self.assertIn('skiptotick "19325"', script)
        self.assertIn('commands "demoui"', script)
        self.assertNotIn("startmovie", script)

    def test_follow_player_and_saved_clip_are_grouped_by_view(self):
        did = self.clip["demo_id"]
        with library.connect(self.path) as db:
            db.execute("UPDATE demos SET recorder='local' WHERE id=?", (did,))
            db.executemany("INSERT INTO players(demo_id,user_id,name) VALUES (?,?,?)",
                           [(did, 1, "local"), (did, 2, "other;quit"), (did, 3, "guest")])
            db.execute("UPDATE clips SET payload=?", (json.dumps(dict(self.clip, user=2)),))
            clips = [{"id":"saved"}, dict(self.clip, user=2), dict(self.clip, user=1), dict(self.clip, user=3)]
            jobs = render.inputs(db, dict(clips=clips))
            self.assertEqual(len(jobs), 3)
            self.assertEqual(jobs[0]["selected"], 2)
            self.assertIsNone(jobs[1]["player"])
            self.assertEqual(len(render.inputs(db, dict(clips=clips, original=True))), 1)
            for user in [True, "2;quit", 100]:
                with self.assertRaises(ValueError):
                    render.inputs(db, dict(clips=[dict(self.clip, user=user)]))
        job = jobs[0]
        script = render.make_vdm(job["ranges"], .015, "cwtest", render.options({}), job["player"], True)
        self.assertLess(script.index("spec_player #2"), script.index("startmovie"))
        self.assertNotIn("other;quit", script)
        self.assertIn("CW_IDLE_cwtest", script)
        self.assertIn("spec_player #2", render.playback_vdm(125, job["player"]))

    def test_missing_camera_rejected_and_handles_trimmed(self):
        player = dict(user=2, name="guest")
        spans = {"2": [[20, 130], [160, 300]]}
        self.assertEqual(camera.visible_range(spans, player, 0, 170, 80, 90), (24, 131))
        with self.assertRaises(ValueError):
            camera.visible_range(spans, player, 0, 220, 80, 190)
        bad = self.path.parent / "bad.dem"
        bad.write_bytes(b"bad")
        with self.assertRaises(ValueError):
            camera.enable_spectator(bad)
        self.assertEqual(bad.read_bytes(), b"bad")

    def test_idle_process_reuse_and_shutdown(self):
        cache = render.WarmGame()
        game = unittest.mock.Mock(workbench_logs=[])
        game.poll.return_value = None
        cache.save(game, ("720p",))
        self.assertIs(cache.take(("720p",)), game)
        game.terminate.assert_not_called()
        cache.save(game, ("720p",))
        self.assertIsNone(cache.take(("1080p",)))
        game.terminate.assert_called_once()

    @unittest.skipUnless(render.encoder(), "FFmpeg unavailable")
    def test_stream_frames_and_export_silent_movie(self):
        temporary = tempfile.TemporaryDirectory(dir=library.PROJECT)
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        settings = render.options(dict(height=720, fps=30, audio=False))
        job = dict(duration=.3, start=0, demo=dict(interval=.015))
        cancel = threading.Event()
        video = folder / "video.mp4"
        target = folder / "result.mp4"
        header = struct.pack("<BBB9xHHBB", 0, 0, 2, 1280, 720, 24, 32)
        for index in range(9):
            (folder / f"frame{index:04d}.tga").write_bytes(header + bytes(1280 * 720 * 3))
        game = unittest.mock.Mock()
        game.poll.return_value = 0
        def encode():
            return render.pipe_frames(folder, video, settings, render.encoder(), game,
                                      job, cancel, lambda message: None)
        self.assertEqual(encode(), 9)
        self.assertFalse(list(folder.glob("*.tga")))
        render.mux(folder, video, target, job, settings, render.encoder(), cancel)
        self.assertEqual(target.read_bytes()[4:8], b"ftyp")
        (folder / "frame0000.tga").write_bytes(header + b"short")
        with self.assertRaisesRegex(ValueError, "不完整"):
            encode()

    @patch("clipworkbench.render.prerequisites", return_value="")
    def test_serial_capture_merge_preview_and_history(self, _):
        calls = []

        def capture(job, settings, tf, ffmpeg, target, cancel, status):
            calls.append(job["ranges"][0][0])
            target.write_bytes(b"x" * 2048)
            return 8.0

        def merge(files, target, *args):
            self.assertEqual(len(files), 2)
            target.write_bytes(b"".join(f.read_bytes() for f in files))

        with patch.object(render, "capture", capture), patch.object(render, "concatenate", merge):
            result = self.submit(clips=[{"id": "saved"}, self.other], merge=True)
            self.assertEqual(result.status_code, 202)
            self.wait()
        self.assertEqual(calls, [19326, 19000])
        rows = self.rows()
        self.assertEqual([r["state"] for r in rows], ["done"] * 3)
        self.assertEqual(rows[-1]["seconds"], 16.0)
        url = "/api/renders/" + rows[-1]["id"] + "/video"
        with self.client.get(url, headers={"Range": "bytes=20-29"}) as res:
            self.assertEqual(res.status_code, 206)
            self.assertEqual(len(res.data), 10)
        with create_app(self.path).test_client().get(url + "?download=1") as res:
            self.assertIn("attachment", res.headers["Content-Disposition"])
            self.assertEqual(len(res.data), 4096)
        self.assertEqual(self.client.get("/api/renders/unknown/video").status_code, 404)

    @patch("clipworkbench.render.prerequisites", return_value="")
    def test_cancel_skips_merge_and_does_not_publish_partial(self, _):
        began = threading.Event()

        def capture(job, settings, tf, ffmpeg, target, cancel, status):
            target.write_bytes(b"incomplete")
            status("正在编码", 150, 300)
            began.set()
            cancel.wait(3)
            render.check(cancel)

        with patch.object(render, "capture", capture):
            self.submit(clips=[self.clip, self.other], merge=True)
            self.assertTrue(began.wait(3))
            first, second, _ = self.rows()
            self.assertEqual((first["frames"], first["expected"]), (150, 300))
            for item in [second, first]:
                self.client.post("/api/renders/" + item["id"] + "/cancel", headers=self.headers)
            self.wait()
        self.assertEqual([r["state"] for r in self.rows()], ["cancelled", "cancelled", "failed"])
        self.assertFalse(list(self.path.parent.rglob("*.mp4")))

    def test_live_server_is_not_replaced(self):
        values = '\n'.join(f'"{k}" = "0"' for k in session.VARS)
        self.assertFalse(session.read_status("No active net channels.\n" + values)[0])
        self.assertTrue(session.read_status("NetChannel 'DEMO':\n" + values)[0])
        for channels in ("NetChannel 'CLIENT':", "NetChannel 'DEMO':\nNetChannel 'CLIENT':", ""):
            with self.assertRaisesRegex(ValueError, "对局"):
                session.read_status(channels + "\n" + values)
        with self.assertRaises(ValueError):
            session.read_status("No active net channels.\n" + values.replace('"0"', '"0;quit"'))

    def test_existing_game_is_reused_and_never_terminated(self):
        tf = self.path.parent / "tf"
        tf.mkdir()
        (tf / "cfg").mkdir()
        demo = tf / "original.dem"
        demo.write_bytes(b"test")
        with library.connect(self.path) as db:
            db.execute("UPDATE demos SET source=?,hash=? WHERE id=?",
                       (str(demo), library.file_hash(demo), self.clip["demo_id"]))
            job, = render.inputs(db, dict(clips=[self.clip]))
        settings = render.options(dict(keepWarm=True, hideHud=True, fps=30, audio=False))
        game = Mock()
        game.poll.return_value = None
        values = dict.fromkeys(session.VARS, "0")
        values.update(cl_drawhud="1", r_drawvgui="1", hud_saytext_time="7")

        def send(_game, path, commands, **kwargs):
            if "+playdemo" in commands:
                self.assertIn("+stopdemo", commands)
                script = (tf / (commands[-1] + ".vdm")).read_text()
                self.assertNotIn("quit", script)
                self.assertIn("exec " + commands[-1] + "_end.cfg", script)
            else:
                self.assertIn("+endmovie", commands)
                script = (tf / "cfg" / commands[-1]).read_text()
                self.assertIn("host_framerate 0", script)
                self.assertIn("hud_saytext_time 7", script)
                self.assertIn("cl_drawhud 1", script)
                self.assertNotIn("quit", script)
                token = commands[-1].split("_")[0]
                (tf / (token + ".log")).write_text("CW_IDLE_" + token)

        with patch.object(session, "find", return_value=game), \
                patch.object(session, "inspect", return_value=(True, values)), \
                patch.object(render, "send_game", side_effect=send) as sent, \
                patch.object(render, "pipe_frames", side_effect=render.Cancelled()), \
                patch.object(render, "hide_game_window") as hide, \
                patch.object(render.warm, "save") as save, \
                patch.object(render.subprocess, "Popen") as launch, \
                patch.object(render.shutil, "disk_usage", return_value=Mock(free=20*1024**3)):
            with self.assertRaises(render.Cancelled):
                render.capture(job, settings, tf, "ffmpeg", tf / "test.mp4", threading.Event(), Mock())
            launch.assert_not_called()
            self.assertEqual(sent.call_count, 2)
            game.terminate.assert_not_called()
            save.assert_not_called()
            hide.assert_not_called()
        self.assertEqual(list(tf.glob("cw*")), [])
        self.assertEqual(list((tf / "cfg").iterdir()), [])
        self.assertEqual(demo.read_bytes(), b"test")
