import threading
import unittest
from unittest import mock

import support
from PyQt5 import QtWidgets
from core import config
from scrape import scraping
from scrape import scrape_helper


class Window(QtWidgets.QWidget):
    """The parts of a main window that the scrape coordinator uses."""

    def __init__(self, count):
        super().__init__()
        self.games = [{"title": f"g{i}"} for i in range(count)]
        self.model = None
        self.status = QtWidgets.QLabel()
        self.progress_bar = QtWidgets.QProgressBar()
        self.scrape_btn = QtWidgets.QPushButton()
        self.cancel_scrape_btn = QtWidgets.QPushButton()
        self._cancel_current_scrape = False

    def refresh_model(self):
        pass

    def mark_dirty(self):
        pass


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.go = threading.Event()
        self.merged = []
        support.popups.clear()

        def fake_scrape(igdb_id, title, **kwargs):
            self.go.wait(10)
            return {"title": title}

        def fake_merge(games, model, row, meta, window):
            self.merged.append((games[row]["title"], meta["title"]))

        for target, name, new in ((scraping, "scrape_igdb_then_steam", fake_scrape),
                                  (scrape_helper, "merge_and_apply_metadata", fake_merge)):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        self.go.set()
        support.wait_until(lambda: not scrape_helper._live_threads)

    def done(self, coordinator):
        support.wait_until(lambda: support.popups and not scrape_helper._live_threads)
        support.pump(0.1)
        return coordinator._scrape_stats

    def test_deleted_game_is_skipped(self):
        window = Window(3)
        coordinator = scrape_helper.ScrapeCoordinator(window)
        coordinator.scrape_all()
        del window.games[0]
        self.go.set()
        stats = self.done(coordinator)
        self.assertEqual(self.merged, [("g1", "g1"), ("g2", "g2")])
        self.assertEqual((stats["successful"], stats["failed"]), (2, 1))

    def test_cancel_then_restart_counts_only_the_new_run(self):
        window = Window(3)
        coordinator = scrape_helper.ScrapeCoordinator(window)
        coordinator.scrape_all()
        support.pump(0.1)
        coordinator.cancel()
        support.wait_until(lambda: support.popups)
        support.popups.clear()
        coordinator.scrape_all()
        self.go.set()
        stats = self.done(coordinator)
        self.assertEqual((stats["successful"], stats["failed"], len(support.popups)), (3, 0, 1))

    def test_error_is_counted_once(self):
        def broken(*args, **kwargs):
            raise ValueError("boom")

        with mock.patch.object(scraping, "scrape_igdb_then_steam", broken), \
                mock.patch("traceback.print_exc"):
            coordinator = scrape_helper.ScrapeCoordinator(Window(2))
            coordinator.scrape_all()
            stats = self.done(coordinator)
        self.assertEqual(stats["failed"], 2)


class IgdbTests(unittest.TestCase):
    def test_id_lookup_returns_the_real_game(self):
        with mock.patch.object(scraping, "_igdb_query",
                               return_value=[{"id": 440, "name": "Team Fortress 2"}]):
            result = scraping.igdb_scraper("IGDB ID lookup", auto_accept_score=0, igdb_id="440")
        self.assertIn("Team Fortress 2", str(result))

    def test_auto_accept_score_setting_is_used(self):
        with mock.patch.object(config, "AUTO_ACCEPT_SCORE", 57), \
                mock.patch.object(scraping, "_igdb_query", return_value=[{"id": 1, "name": "zzz"}]), \
                mock.patch.object(scraping, "_score_name", return_value=10):
            result = scraping.igdb_scraper("abc")
        self.assertEqual(result["auto_accept_threshold"], 57)

    def test_missing_keys_do_not_crash(self):
        with mock.patch.multiple(scraping, IGDB_ACCESS_TOKEN="", IGDB_CLIENT_ID="",
                                 IGDB_CLIENT_SECRET=""):
            self.assertIsNone(scraping._igdb_query("games", "x"))

    def test_values_come_from_config(self):
        self.addCleanup(scraping.apply_config)
        with mock.patch.object(config, "HTTP_RETRIES", 7), \
                mock.patch.object(config, "IGDB_COVER_SIZE", "t_big"):
            scraping.apply_config()
            self.assertEqual((scraping.HTTP_RETRIES, scraping.IGDB_COVER_SIZE), (7, "t_big"))

    def test_rejected_token_is_replaced(self):
        sent = []

        def fake_post(url, headers=None, **kwargs):
            if "oauth2" in url:
                return mock.Mock(status_code=200,
                                 json=lambda: {"access_token": "new", "expires_in": 3600})
            sent.append(headers["Authorization"])
            if headers["Authorization"] == "Bearer old":
                return mock.Mock(status_code=401)
            return mock.Mock(status_code=200, json=lambda: [])

        with mock.patch.multiple(scraping, IGDB_ACCESS_TOKEN="old", IGDB_CLIENT_ID="id",
                                 IGDB_CLIENT_SECRET="secret", _REJECTED_TOKENS=set(),
                                 _IGDB_TOKEN_CACHE={"access_token": None, "expires_at": 0}), \
                mock.patch.object(scraping.requests, "post", fake_post):
            self.assertEqual(scraping._igdb_query("games", "x"), [])
        self.assertEqual(sent, ["Bearer old", "Bearer new"])


if __name__ == "__main__":
    unittest.main()
