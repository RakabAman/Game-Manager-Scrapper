import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

import support  # noqa: F401  (must come first)
from PyQt5.QtGui import QColor, QImage

from core import config, import_export
from core.cache_utils import _game_cache_dir_for_game

COLS = [{"key": "title", "header": "Name", "width": 10},
        {"key": "app_id", "header": "Steam ID", "width": 5},
        {"key": "igdb_id", "header": "IGDB ID", "width": 5},
        {"key": "game_drive", "header": "Disk", "width": 5},
        {"key": "description", "header": "About", "width": 25},
        {"key": "resources", "header": "Resources", "width": 10},
        {"key": "savegame_location", "header": "Saves", "width": 5}]
IGDB = "https://images.igdb.com/igdb/image/upload/t_720p/abc.jpg"
STEAM = "https://cdn.example.com/steam/header.jpg"


def game(**extra):
    g = {"title": "Star Harbor", "app_id": "900101", "igdb_id": "7001", "game_drive": "D:",
         "genres": ["RPG"], "user_rating": 86, "played": True, "fav": False,
         "screenshots": ["https://example.com/1.jpg"], "trailer_webm": "",
         "description": "Rebuild a drifting space port and recruit a crew."}
    g.update(extra)
    return g


class HtmlExportTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, value in (("EXPORT_HTML_STYLE", "modern"), ("EXPORT_HTML_COVER_MODE", "link"),
                            ("EXPORT_THUMBNAILS", False)):
            self.addCleanup(setattr, config, name, getattr(config, name))
            setattr(config, name, value)

    def export(self, games, columns=COLS, lines=4):
        path = os.path.join(self.dir, "out.html")
        self.assertIsNone(import_export.export_games_to_html(
            path, games, "T", False, lines, columns))
        return Path(path).read_text(encoding="utf-8")

    def test_columns_and_order(self):
        page = self.export([game()], COLS[:1] + COLS[3:4] + COLS[1:2])
        self.assertEqual(re.findall(r'<th[^>]*data-k="(\w+)"', page),
                         ["sn", "title", "game_drive", "app_id"])
        self.assertIn(">Disk</th>", page)

    def test_example_row(self):
        page = self.export([game()])
        self.assertIn("Star Harbor ✅ ★86", page)
        self.assertIn('<tr class="pl"', page)
        self.assertIn("<b>TT:</b> <span", page)
        self.assertIn("<b>MT:</b> <span", page)
        self.assertIn('data-status="Played" aria-pressed="false"><b>1</b>', page)

    def test_escaping_and_link_schemes(self):
        page = self.export([game(title='"><img onerror=x>', description="</script><b>__ROWS__",
                                 steam_link="javascript:alert(1)", cover_url="file:///c/x.jpg")])
        self.assertEqual(page.count("</script>"), 2)  # only the page's own two
        self.assertNotIn("<img onerror", page)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("file:", page)
        self.assertIn("&lt;/script&gt;&lt;b&gt;__ROWS__", page)

    def test_local_paths_left_out_of_both_styles(self):
        g = game(screenshots=["cache/shot.jpg", "https://example.com/web.jpg"],
                 image_cache_paths=["cache/game_1/local.jpg"], trailer_webm="cache/mt.webm",
                 trailers=["C:\\videos\\t.mp4"])
        for style in ("modern", "classic"):
            config.EXPORT_HTML_STYLE = style
            page = self.export([g])
            self.assertIn("https://example.com/web.jpg", page, style)
            for local in ("cache/", "C:\\videos"):
                self.assertNotIn(local, page, style)

    def test_savegame_locations_in_both_styles(self):
        for style in ("modern", "classic"):
            config.EXPORT_HTML_STYLE = style
            for key in ("savegame_location", "savegame_locations"):
                self.assertIn("MySaves", self.export([game(**{key: ["MySaves"]})]), (style, key))

    def test_classic_keeps_full_text(self):
        config.EXPORT_HTML_STYLE = "classic"
        text = "word " * 900 + "END"
        page = self.export([game(description=text)], lines=2)
        self.assertIn("END", page)
        self.assertIn("-webkit-line-clamp: 2", page)

    def test_style_setting(self):
        self.assertIn('id="cards"', self.export([game()]))
        config.EXPORT_HTML_STYLE = "classic"
        self.assertIn("Game Collection Report", self.export([game()]))

    def test_link_mode_prefers_igdb(self):
        page = self.export([game(cover_url=STEAM, igdb_cover_art=IGDB)])
        self.assertIn('data-cover="https://images.igdb.com/igdb/image/upload/t_cover_big/abc.jpg"', page)
        self.assertNotIn(STEAM, page)
        self.assertIn(f'data-cover="{STEAM}"', self.export([game(cover_url=STEAM)]))

    def test_embed_mode(self):
        config.EXPORT_HTML_COVER_MODE = "embed"
        g = game(app_id="555001", cover_url=STEAM, igdb_cover_art=IGDB)
        folder = _game_cache_dir_for_game(g, create=True)
        self.addCleanup(shutil.rmtree, folder, True)
        image = QImage(900, 1200, QImage.Format_RGB32)
        image.fill(QColor("red"))
        # Only Steam is cached: the IGDB link still wins
        self.assertTrue(image.save(str(folder / "steam_coverart.jpg")))
        self.assertIn("t_cover_big/abc.jpg", self.export([g]))
        self.assertTrue(image.save(str(folder / "igdb_coverart.jpg")))
        page = self.export([g])
        data = re.search(r'data-cover="data:image/jpeg;base64,([^"]+)"', page).group(1)
        import base64
        small = QImage.fromData(base64.b64decode(data))
        self.assertEqual((small.width(), small.height()), (200, 266))

    def test_classic_thumbnails_follow_cover_setting(self):
        config.EXPORT_HTML_STYLE = "classic"
        config.EXPORT_THUMBNAILS = True
        g = game(app_id="555002", cover_url=STEAM, igdb_cover_art=IGDB)
        folder = _game_cache_dir_for_game(g, create=True)
        self.addCleanup(shutil.rmtree, folder, True)
        image = QImage(900, 1200, QImage.Format_RGB32)
        image.fill(QColor("red"))
        self.assertTrue(image.save(str(folder / "igdb_coverart.jpg")))
        page = self.export([g])
        self.assertIn("t_cover_big/abc.jpg", page)
        self.assertNotIn("data:image/jpeg", page)
        config.EXPORT_HTML_COVER_MODE = "embed"
        self.assertIn('src="data:image/jpeg;base64,', self.export([g]))

    def test_version_and_rating_stay_in_title(self):
        extra = [{"key": "patch_version", "header": "Ver", "width": 4},
                 {"key": "user_rating", "header": "Rating", "width": 3}]
        for style, rating in (("modern", "★86"), ("classic", "★86.0")):
            config.EXPORT_HTML_STYLE = style
            page = self.export([game(patch_version="v1.2")], COLS[:1] + extra)
            self.assertIn("Star Harbor (v1.2) ✅ " + rating, page)
            self.assertNotIn(">Ver</th>", page)
            self.assertNotIn(">Rating</th>", page)

    def test_title_always_exported(self):
        window = support.gui_module(1).GameManager
        ini = Path(self.dir) / "c.ini"
        ini.write_text("[ExportColumns]\nselected = app_id\n", encoding="utf-8")
        self.addCleanup(setattr, config, "CONFIG_FILE", config.CONFIG_FILE)
        config.CONFIG_FILE = ini
        self.assertEqual([c["key"] for c in window._get_export_columns(None)], ["title", "app_id"])


if __name__ == "__main__":
    unittest.main()
