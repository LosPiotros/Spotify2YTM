"""Offline tests of the Firefox session import, on a synthetic cookies.sqlite in a temp folder.

The real browser profile is never touched: APPDATA points to a temporary directory.
"""

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y.youtube import browser_session as bs  # noqa: E402


def make_profile(appdata: Path, browser_rel: str, profile: str, rows: list[tuple]) -> Path:
    d = appdata / browser_rel / "Profiles" / profile
    d.mkdir(parents=True)
    db = d / "cookies.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE moz_cookies (name TEXT, value TEXT, host TEXT, originAttributes TEXT, lastAccessed INT)")
    con.executemany("INSERT INTO moz_cookies VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db


class BrowserSessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.appdata = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, {"APPDATA": str(self.appdata)})
        p.start()
        self.addCleanup(p.stop)

    def test_reads_only_youtube_and_default_container(self):
        make_profile(
            self.appdata,
            "Mozilla/Firefox",
            "abc.default",
            [
                ("SAPISID", "yt-sapisid", ".youtube.com", "", 100),
                ("SID", "yt-sid", ".youtube.com", "", 90),
                ("SAPISID", "container-value", ".youtube.com", "^userContextId=2", 500),
                ("bank", "secret", ".mybank.example", "", 999),
            ],
        )
        found = bs.find_firefox_sessions()
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].browser, "Firefox")
        self.assertEqual(found[0].cookies, {"SAPISID": "yt-sapisid", "SID": "yt-sid"})
        self.assertNotIn("secret", found[0].cookies.values())

    def test_most_recently_used_profile_first_and_logged_out_skipped(self):
        make_profile(self.appdata, "Mozilla/Firefox", "old", [("SAPISID", "a", ".youtube.com", "", 10)])
        make_profile(self.appdata, "librewolf", "new", [("__Secure-3PAPISID", "b", ".youtube.com", "", 50)])
        make_profile(self.appdata, "Mozilla/Firefox", "loggedout", [("PREF", "x", ".youtube.com", "", 99)])
        found = bs.find_firefox_sessions()
        self.assertEqual([(s.browser, s.profile) for s in found], [("LibreWolf", "new"), ("Firefox", "old")])

    def test_temp_copy_is_removed(self):
        db = make_profile(self.appdata, "Mozilla/Firefox", "p", [("SAPISID", "a", ".youtube.com", "", 1)])
        before = set(Path(tempfile.gettempdir()).glob("s2y-*"))
        bs._read(db)
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("s2y-*")), before)

    def test_corrupt_profile_is_ignored(self):
        d = self.appdata / "Mozilla/Firefox/Profiles/broken"
        d.mkdir(parents=True)
        (d / "cookies.sqlite").write_bytes(b"not a database")
        self.assertEqual(bs.find_firefox_sessions(), [])

    def test_headers_need_login_cookie(self):
        with self.assertRaises(bs.NoSession):
            bs.headers_from_cookies({"PREF": "x"})
        h = bs.headers_from_cookies({"SAPISID": "abc", "SID": "s"})
        self.assertEqual(h["x-goog-authuser"], "0")
        self.assertIn("SAPISID=abc", h["cookie"])
        self.assertTrue(h["authorization"].startswith("SAPISIDHASH "))


if __name__ == "__main__":
    unittest.main()
