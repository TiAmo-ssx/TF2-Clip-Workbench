"""Optional Chrome integration check. Uses a temporary library and stops before TF2 launches."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from clipworkbench import library, render
from clipworkbench.web import create_app


class BatchSearchBrowser(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "batch.sqlite3"
        app = create_app(path)
        self.queue = app.extensions["renders"]
        for name, user, count in [("a", 4, 10), ("b", 7, 2), ("long", 8, 104)]:
            with library.connect(path) as db:
                library.store_demo(db, name, name + ".dem", dict(
                    format=3, intervalPerTick=.015, header=dict(ticks=30000, nick="Recorder"),
                    users={str(user): dict(name="Player", steamId="[U:1:42]" if user != 8 else "[U:1:43]")},
                    deaths=[dict(killer=user, victim=2, tick=1000 + 200*i, weapon="knife") for i in range(count)],
                ))
        # Use the real request validation, grouping and queue. Keep the worker idle.
        self.enterContext(patch.object(self.queue, "worker"))
        self.ready = self.enterContext(patch.object(render, "prerequisites", return_value=""))
        server = make_server("127.0.0.1", 0, app, threaded=True)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}/"
        pw = self.enterContext(sync_playwright())
        browser = pw.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.set_default_timeout(5000)

    def test_cross_page_edits_retry_and_grouping(self):
        p = self.page
        p.goto(self.base + "?demo=&player=s:42")
        expect(p.locator("#result-count")).to_have_text("12")
        expect(p.locator("#render-results")).to_be_disabled()
        first = p.locator(".result-pick input").first
        first.check()
        p.fill("#in-tick", "810")
        p.locator("#in-tick").press("Tab")
        p.locator(".result").nth(1).click()
        p.locator(".result-pick input").nth(1).check()
        self.assertTrue(p.locator("#result-page-all").evaluate("el => el.indeterminate"))
        p.click("#next")
        p.check("#result-page-all")
        expect(p.locator(".batch-count")).to_have_text("已选 5")
        with p.expect_response("**/api/search?*"):
            p.select_option("#sort", "kills")
        expect(first).to_be_checked()
        p.locator(".result").first.click()
        expect(p.locator("#in-tick")).to_have_value("810")
        p.click("#render-results")
        expect(p.locator("#render-selection input:checked")).to_have_count(5)
        p.locator("#render-selection input").nth(2).uncheck()
        expect(p.locator("#render-estimate")).to_contain_text("已选 4 段 · 去重后 2 段")
        p.check("#render-merge")
        self.ready.return_value = "请重试"
        p.click("#render-submit")
        expect(p.locator("#render-error")).to_have_text("请重试")
        self.assertFalse(self.queue.jobs)
        self.ready.return_value = ""
        p.click("#render-submit")
        expect(p.locator("#render-list .movie-row")).to_have_count(3)
        first_job, second_job, merged = self.queue.waiting
        self.assertEqual(first_job[1]["ranges"], [(810, 1400)])
        self.assertEqual(second_job[1]["ranges"], [(667, 1400)])
        self.assertEqual([job[1]["player"]["user"] for job in [first_job, second_job]], [4, 7])
        self.assertEqual(merged[0]["sources"], [first_job[0]["id"], second_job[0]["id"]])
        self.assertFalse(p.request.get(self.base + "api/clips").json()["clips"])
        p.click("#search-tab")
        expect(p.locator(".batch-count")).to_have_text("已选 1")
        p.click("#next")
        expect(first).to_be_checked()
        p.select_option("#highlight", "any")
        expect(p.locator("#result-count")).to_have_text("0")
        p.select_option("#highlight", "")
        expect(p.locator("#render-results")).to_be_disabled()

    def test_saved_cut_and_new_edits_are_independent(self):
        p = self.page
        p.goto(self.base + "?demo=1&player=u:4")
        expect(p.locator("#in-tick")).to_have_value("667")
        p.fill("#in-tick", "790")
        with p.expect_response("**/api/clips"):
            p.click("#save-clip")
        p.reload()
        expect(p.locator("#in-tick")).to_have_value("790")
        p.locator(".result-pick input").first.check()
        p.locator(".result").nth(1).click()
        p.locator(".result-pick input").nth(1).check()
        p.fill("#in-tick", "1200")
        p.fill("#out-tick", "1201")
        p.locator("#out-tick").press("Tab")
        p.click("#render-results")
        expect(p.locator("#render-submit")).to_be_disabled()
        expect(p.locator("#render-estimate")).to_contain_text("0.25")
        p.keyboard.press("Escape")
        p.fill("#out-tick", "1300")
        p.locator("#out-tick").press("Tab")
        p.click("#render-results")
        p.select_option("#movie-view", "original")
        p.click("#render-submit")
        expect(p.locator("#render-list .movie-row")).to_have_count(1)
        job = self.queue.waiting[0][1]
        self.assertEqual(job["ranges"], [(790, 1300)])
        self.assertIsNone(job["player"])
        p.click("#clips-tab")
        p.click("#render-batch")
        expect(p.locator("#render-selection input:checked")).to_have_count(1)
        expect(p.locator("#render-selection")).to_contain_text("00:11.850")

    def test_limit_cancel_and_mobile(self):
        p = self.page
        p.set_viewport_size({"width": 375, "height": 800})
        p.goto(self.base + "?demo=3&player=u:8")
        p.get_by_text("选满 100 段", exact=True).click()
        expect(p.locator(".batch-count")).to_have_text("已选 100")
        p.click("#render-results")
        expect(p.locator("#render-selection input:checked")).to_have_count(100)
        p.keyboard.press("Escape")
        expect(p.locator(".batch-count")).to_have_text("已选 100")
        p.click("#render-results")
        p.click("#render-submit")
        expect(p.locator("#render-list .movie-row")).to_have_count(1)
        p.click("#search-tab")
        p.get_by_text("选剩余 4 段", exact=True).click()
        expect(p.locator(".batch-count")).to_have_text("已选 4")
        p.click("#render-results")
        expect(p.locator("#render-selection input:checked")).to_have_count(4)
        expect(p.locator("#render-selection label").first).to_contain_text("05:10.005")
        p.keyboard.press("Escape")
        p.locator(".result-batch").get_by_text("清空", exact=True).click()
        expect(p.locator("#render-results")).to_be_disabled()
        self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertEqual(len(self.queue.jobs), 1)

    def test_storage_switch_and_output_change_from_render(self):
        p = self.page
        root = self.queue.root.parents[1]
        p.goto(self.base + "?demo=1&player=u:4")
        p.click(".header-tools [data-storage]")
        expect(p.locator("#data-path")).to_have_value(str(root))
        library_path = root / "我的素材"
        p.fill("#data-path", str(library_path))
        expect(p.locator("#video-path")).to_have_value(str(library_path / "renders/batch"))
        with p.expect_navigation():
            p.click("#storage-save")
        p.click("#renders-tab")
        expect(p.locator("#render-location")).to_contain_text(str(library_path))
        p.goto(self.base + "?demo=1&player=u:4")
        p.locator(".result-pick input").first.check()
        p.click("#render-results")
        p.click("#render-dialog [data-storage]")
        expect(p.locator("#storage-library")).to_be_hidden()
        p.fill("#video-path", str(root / "最终成片"))
        p.click("#storage-save")
        expect(p.locator("#movie-output")).to_contain_text("最终成片")
        expect(p.locator("#render-selection input:checked")).to_have_count(1)
        p.click("#render-submit")
        expect(p.locator("#render-list .movie-row")).to_have_count(1)
        self.assertEqual(self.queue.root, root / "最终成片")

    def test_language_switch_preserves_edits_selection_and_notes(self):
        p = self.page
        errors = []
        p.on("pageerror", lambda error: errors.append(str(error)))
        p.goto(self.base + "?demo=1&player=u:4")
        expect(p.locator("#result-count")).to_have_text("10")
        p.locator(".result-pick input").first.check()
        p.fill("#in-tick", "810")
        p.locator("#in-tick").press("Tab")

        def switch(code):
            with p.expect_navigation(wait_until="networkidle"):
                p.select_option("#language", code)
            expect(p.locator("html")).to_have_attribute("lang", code)

        for code, name in [("en", "Knife"), ("ko", "칼"), ("ja", "ナイフ"), ("zh-CN", "刀")]:
            switch(code)
            expect(p.locator("#in-tick")).to_have_value("810")
            expect(p.locator(".result-pick input").first).to_be_checked()
            expect(p.locator(".wiki-weapon").first).to_contain_text(name)
            p.click("#render-results")
            expect(p.locator("#render-selection input:checked")).to_have_count(1)
            p.keyboard.press("Escape")
            p.set_viewport_size({"width": 375, "height": 800})
            self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            p.set_viewport_size({"width": 1280, "height": 800})

        p.click("#fine-filters summary")
        p.fill("#weapon-text", "칼")
        with p.expect_response("**/api/search?*"):
            p.click("#submit-search")
        expect(p.locator("#weapon")).to_have_value("weapon:Knife")
        switch("en")
        expect(p.locator("#weapon-text")).to_have_value("Knife")
        p.click("#save-clip")
        expect(p.locator("#clip-count")).to_have_text("1")
        p.click("#clips-tab")
        p.fill("#saved-list textarea", "未保存 · 편집 · 日本語")
        switch("ko")
        expect(p.locator("#saved-list textarea")).to_have_value("未保存 · 편집 · 日本語")
        p.click("#demos-tab")
        p.fill("#demo-search", "long.dem")
        switch("ja")
        expect(p.locator("#demo-search")).to_have_value("long.dem")
        expect(p.locator(".demo-name")).to_have_count(1)
        p.click("#renders-tab")
        switch("en")
        expect(p.locator("#renders-page")).to_be_visible()
        self.assertEqual(errors, [])
