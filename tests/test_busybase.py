"""База занята дольше, чем ждём: сбой записи отменяется, а не висит открытым до перезапуска.

Открытая запись не даёт SQLite очищать журнал: 01.01.2027 он вырос до 12 ГБ и занял весь диск сервера.
Запуск: python3 -m unittest discover -s tests
"""
import logging
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import partners, people, sender, widget  # noqa: E402
from dashboard.store import Store  # noqa: E402

NOW = "2027-01-02 12:00:00"


class BusyBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "t.db")
        store = Store(self.path)
        self.addCleanup(store.db.close)
        self.other = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.other.close)

    def check(self, db, act):
        """Пока база занята, запись не выходит; потом — выходит, и журнал очищается."""
        self.addCleanup(db.close)
        db.execute("PRAGMA busy_timeout=20")
        self.other.execute("BEGIN IMMEDIATE")
        self.other.execute("INSERT INTO meta(key,value) VALUES('busy','1')")
        with self.assertRaises(sqlite3.OperationalError):
            act()
        self.other.execute("COMMIT")
        self.assertFalse(db.in_transaction)
        act()
        self.assertEqual(0, self.other.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0])

    def test_partners(self):
        box = partners.Partners(self.path)
        self.check(box._db, lambda: box.add("Партнёр"))

    def test_people(self):
        box = people.People(self.path)
        self.check(box._db, lambda: box.save({1: ("nick", "Имя")}, [1]))

    def test_widget(self):
        box = widget.Widgets(self.path, lambda text: text)
        self.check(box._db, box.new_code)

    def test_sender_undoes_a_failed_pass(self):
        box = sender.Sender(self.path, {}, lambda: NOW)
        self.addCleanup(box.db.close)

        def broken():
            box.stop_event.set()
            box.db.execute("INSERT INTO meta(key,value) VALUES('half','1')")
            raise sqlite3.OperationalError("database is locked")

        box.tick = broken
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        box._run()
        self.assertFalse(box.db.in_transaction)
        self.assertIsNone(self.other.execute("SELECT 1 FROM meta WHERE key='half'").fetchone())


if __name__ == "__main__":
    unittest.main()
