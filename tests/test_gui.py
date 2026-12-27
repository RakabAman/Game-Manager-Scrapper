import os
import tempfile
import unittest
from unittest import mock

import support
from PyQt5.QtCore import QEvent
from PyQt5.QtWidgets import QFileDialog
from core import config
from ui import image_display
from core import import_export as ie
from scrape import scraping
from scrape import workers
from ui.settings_dialog import SettingsDialog
from ui.gui_common import MainWindowCommon


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.windows = {v: support.gui_module(v).GameManager() for v in (1, 2, 3)}

    @classmethod
    def tearDownClass(cls):
        # Destroy the windows while Qt is still fully alive
        for window in cls.windows.values():
            window._dirty = False
            window.close()
            window.deleteLater()
        support.app.sendPostedEvents(None, QEvent.DeferredDelete)
        support.pump(0.2)
        cls.windows = {}

    def test_files_are_kept_in_the_main_folder(self):
        self.assertEqual(str(config.BASE_DIR), os.path.realpath(support.WORK))
        self.assertEqual(str(config.CONFIG_FILE.parent), str(config.BASE_DIR))
        self.assertEqual(config.get_icon_path(), os.path.join(config.BASE_DIR, "icon.ico"))

    def test_every_gui_uses_the_shared_code(self):
        for version, window in self.windows.items():
            with self.subTest(gui=version):
                self.assertIsInstance(window, MainWindowCommon)
                self.assertIs(type(window).delete_selected, MainWindowCommon.delete_selected)
                self.assertIs(type(window).closeEvent, MainWindowCommon.closeEvent)

    def test_save_and_reload(self):
        for version, window in self.windows.items():
            with self.subTest(gui=version):
                folder = tempfile.mkdtemp(dir=support.WORK)
                path = os.path.join(folder, "games.json")
                ie.save_to_json(path, [{**ie.empty_game(), "title": "old"}])
                self.assertTrue(window._load_database_from_path(path))
                window.games[0]["title"] = "new"
                window._dirty = True
                window._perform_auto_save()
                self.assertTrue(window._load_database_from_path(path))
                self.assertEqual(window.games[0]["title"], "new")
                self.assertTrue(window._current_save_path.endswith("games.db"))

    def test_table_actions(self):
        for version, window in self.windows.items():
            with self.subTest(gui=version):
                window.games = [ie.empty_game("a"), ie.empty_game("b")]
                window.refresh_model()
                window.table.selectRow(0)
                window.toggle_played_selected()
                window.toggle_favourite_selected()
                window.update_counters()
                window.on_search_changed("a")
                window.recompute_duplicates()
                window._save_column_state()
                window._restore_column_state()
                self.assertTrue(window._get_export_columns())

    def test_save_goes_over_the_open_database(self):
        for version, window in self.windows.items():
            with self.subTest(gui=version):
                folder = tempfile.mkdtemp(dir=support.WORK)
                first, copy = os.path.join(folder, "a.db"), os.path.join(folder, "b.db")
                ie.save_to_sqlite(first, [ie.empty_game("old")])
                window._load_database_from_path(first)
                window.games[0]["title"] = "new"
                with mock.patch.object(QFileDialog, "getSaveFileName") as ask:
                    window._save_database_combined_dialog()
                    ask.assert_not_called()
                    self.assertEqual(ie.load_from_sqlite(first)[0][0]["title"], "new")
                    ask.return_value = (copy, "")
                    window._save_database_as()
                    self.assertTrue(os.path.exists(copy))
                    self.assertEqual(window._current_save_path, copy)

    def test_auto_cache_setting_is_followed(self):
        for version, window in self.windows.items():
            for wanted in (False, True):
                with self.subTest(gui=version, auto_cache=wanted), \
                        mock.patch.object(config, "AUTO_CACHE", wanted), \
                        mock.patch.object(workers.requests, "get",
                                          return_value=mock.Mock(status_code=200, content=b"x")), \
                        mock.patch.object(workers, "_save_bytes_to_game_cache",
                                          return_value=None) as save:
                    window.games = [ie.empty_game("a")]
                    window.refresh_model()
                    manager = getattr(window, "image_display", None) \
                        or window.details_panel.image_display
                    manager.fetch_and_display_images(0, [f"https://x/{version}{wanted}.jpg"])
                    support.wait_until(lambda: manager.download_worker is None)
                    self.assertEqual(save.called, wanted)

    def test_new_igdb_keys_apply_without_restart(self):
        dialog = SettingsDialog()
        dialog.igdb_client_id.setText("new-id")
        dialog.igdb_client_secret.setText("new-secret")
        dialog.igdb_access_token.setText("new-token")
        dialog._save_settings()
        self.assertEqual((scraping.IGDB_CLIENT_ID, scraping.IGDB_CLIENT_SECRET,
                          scraping.IGDB_ACCESS_TOKEN), ("new-id", "new-secret", "new-token"))

    def test_cover_source_of_each_gui(self):
        game = {**ie.empty_game("a"), "app_id": "440", "igdb_cover_art": "//x/y.jpg"}
        for version, window in self.windows.items():
            with self.subTest(gui=version), \
                    mock.patch.object(image_display, "load_cover") as load, \
                    mock.patch.object(config, "COVER_ART_PREFERENCE", "other", create=True):
                window.games = [game]
                window.refresh_model()
                window.show_details_for_source_row(0)
                support.pump(0.3)
                sources = {c.args[3] for c in load.call_args_list}
                self.assertEqual(sources, {"igdb" if version == 3 else "steam"})


if __name__ == "__main__":
    unittest.main()
