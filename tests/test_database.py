import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import support
from core import import_export as ie


def game(title):
    return {**ie.empty_game(), "title": title}


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir=support.WORK)
        self.db = os.path.join(self.folder, "games.db")
        self.js = os.path.join(self.folder, "games.json")

    def title(self, result):
        games, err = result
        self.assertIsNone(err)
        return games[0]["title"]

    def test_sqlite_save_writes_only_sqlite(self):
        self.assertIsNone(ie.save_to_sqlite(self.db, [{**game("A"), "favourite": True}]))
        self.assertFalse(os.path.exists(self.js))
        games, err = ie.load_from_sqlite(self.db)
        self.assertIsNone(err)
        self.assertEqual((games[0]["title"], games[0]["favourite"]), ("A", True))

    def test_json_save_writes_only_json(self):
        self.assertIsNone(ie.save_to_json(self.js, [game("A")]))
        self.assertFalse(os.path.exists(self.db))
        self.assertEqual(self.title(ie.load_from_json(self.js)), "A")

    def test_damaged_database_falls_back_to_snapshot(self):
        ie.save_to_sqlite(self.db, [game("first")])
        ie.save_to_sqlite(self.db, [game("second")])
        with open(self.db, "wb") as f:
            f.write(b"not a database" * 100)
        self.assertEqual(self.title(ie.load_from_sqlite(self.db)), "first")
        self.assertIsNone(ie.save_to_sqlite(self.db, [game("third")]))
        self.assertEqual(self.title(ie.load_from_sqlite(self.db)), "third")

    def test_damaged_database_is_not_left_open(self):
        # Windows cannot rename a damaged file while a connection to it is open
        with open(self.db, "wb") as f:
            f.write(b"not a database" * 100)
        opened, connect = [], sqlite3.connect

        def tracked(*args, **kwargs):
            opened.append(connect(*args, **kwargs))
            return opened[-1]

        with mock.patch.object(ie.sqlite3, "connect", tracked):
            ie.load_from_sqlite(self.db)
            self.assertIsNone(ie.save_to_sqlite(self.db, [game("new")]))
        self.assertTrue(opened)
        for connection in opened:
            with self.assertRaises(sqlite3.ProgrammingError):   # closed
                connection.cursor()

    def test_configured_json_moves_to_sqlite(self):
        ie.save_to_json(self.js, [game("old")])
        self.assertEqual(ie.startup_database(self.js), (self.js, self.db))
        ie.save_to_sqlite(self.db, [game("new")])
        os.utime(self.js, (1, 1))
        self.assertEqual(ie.startup_database(self.js), (self.db, self.db))

    def test_json_opened_by_hand_is_read(self):
        ie.save_to_sqlite(self.db, [game("from db")])
        with open(self.js, "w", encoding="utf-8") as f:
            json.dump([game("from json")], f)
        os.utime(self.js, (1, 1))
        self.assertEqual(self.title(ie.load_from_json(self.js)), "from json")


if __name__ == "__main__":
    unittest.main()
