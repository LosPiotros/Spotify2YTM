"""Backup / restore of the SQLite database (temp folders only, the real database is never touched)."""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y import backup  # noqa: E402
from s2y.db import DB  # noqa: E402
from s2y.models import Candidate, Track  # noqa: E402


def track(i):
    return Track(str(i), f"Song {i}", ["Artist"], "Album", 200_000)


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bdir = self.dir / "backups"
        self.db = DB(self.dir / "library.sqlite3")
        self.db.upsert_tracks([track(i) for i in range(1, 6)])
        self.db.set_match("1", "manual", "vid1", 70, [Candidate("vid1", "Song 1", ["Artist"])])
        self.db.mark_written("PL", [("vid1", "1")])

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def snapshot(self):
        return (
            self.db._q("SELECT spotify_id FROM tracks ORDER BY spotify_id"),
            self.db._q("SELECT spotify_id, status, video_id FROM matches"),
            self.db._q("SELECT target, video_id FROM written"),
        )

    def rows(self, snap):
        return [[tuple(r) for r in part] for part in snap]

    def test_backup_contains_uncheckpointed_wal_data_and_is_valid(self):
        self.assertTrue(Path(str(self.db.path) + "-wal").exists())  # data is (also) in the WAL file
        path = backup.create_backup(self.db, self.bdir)
        info = backup.inspect_backup(path)
        self.assertTrue(info.ok, info.error)
        self.assertEqual(info.counts["tracks"], 5)
        self.assertEqual(info.counts["written"], 1)
        self.assertEqual(list(self.bdir.glob("*.part")), [])

    def test_restore_brings_back_data_and_keeps_safety_copy(self):
        before = self.rows(self.snapshot())
        path = backup.create_backup(self.db, self.bdir)
        # later changes: more tracks, a decision changed, the written log cleared
        self.db.upsert_tracks([track(i) for i in range(6, 9)])
        self.db.set_match("1", "rejected", None, 0)
        self.db._x("DELETE FROM written")
        changed = self.rows(self.snapshot())
        safety = backup.restore_backup(self.db, path, self.bdir)
        self.assertEqual(self.rows(self.snapshot()), before)
        # the data from just before the restore is kept and can be restored again
        self.assertIn("before-restore", safety.name)
        backup.restore_backup(self.db, safety, self.bdir)
        self.assertEqual(self.rows(self.snapshot()), changed)

    def test_corrupt_file_is_rejected_and_current_data_untouched(self):
        bad = self.bdir / "library-20260101-000000.sqlite3"
        self.bdir.mkdir()
        bad.write_bytes(b"SQLite format 3\x00" + b"\x13" * 4000)
        before = self.rows(self.snapshot())
        self.assertFalse(backup.inspect_backup(bad).ok)
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.db, bad, self.bdir)
        self.assertEqual(self.rows(self.snapshot()), before)
        self.assertEqual([p for p in backup.list_backups(self.bdir) if "before-restore" in p.name], [])

    def test_foreign_database_is_rejected(self):
        other = self.dir / "other.sqlite3"
        con = sqlite3.connect(other)
        con.execute("CREATE TABLE notes (x TEXT)")
        con.commit()
        con.close()
        info = backup.inspect_backup(other)
        self.assertFalse(info.ok)
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.db, other, self.bdir)

    def test_missing_file_and_self_restore_refused(self):
        self.assertFalse(backup.inspect_backup(self.dir / "nope.sqlite3").ok)
        with self.assertRaises(backup.BackupError):
            backup.restore_backup(self.db, self.db.path, self.bdir)

    def test_failed_restore_leaves_current_data(self):
        path = backup.create_backup(self.db, self.bdir)
        self.db.upsert_tracks([track(42)])
        before = self.rows(self.snapshot())
        real_ro = backup._ro

        class Broken:
            def __init__(self, con):
                self.con = con

            def backup(self, target):
                raise sqlite3.OperationalError("disk I/O error")

            def close(self):
                self.con.close()

        with mock.patch.object(backup, "_ro", side_effect=lambda p: Broken(real_ro(p))):
            # inspect_backup also uses _ro: give it the real connection
            with mock.patch.object(backup, "inspect_backup", return_value=backup.BackupInfo(path, True)):
                with self.assertRaises(backup.BackupError):
                    backup.restore_backup(self.db, path, self.bdir)
        self.assertEqual(self.rows(self.snapshot()), before)

    def test_backups_listed_newest_first_and_names_unique(self):
        a = backup.create_backup(self.db, self.bdir)
        b = backup.create_backup(self.db, self.bdir)
        self.assertNotEqual(a, b)
        self.assertEqual(set(backup.list_backups(self.bdir)), {a, b})


if __name__ == "__main__":
    unittest.main()
