"""Secrets must never reach the log file: redaction of messages and tracebacks, plus log rotation."""

import logging
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s2y.config import setup_logging  # noqa: E402
from s2y.redact import MASK, redact  # noqa: E402

SECRETS = {
    "Authorization: Bearer BQDx9-abc.DEF_123": "BQDx9-abc.DEF_123",
    "authorization: SAPISIDHASH 1735000000_0123456789abcdef": "1735000000_0123456789abcdef",
    "cookie: SAPISID=AbCdEf/xyz; __Secure-3PAPISID=QwErTy-123; HSID=h1": "AbCdEf/xyz",
    "__Secure-3PSID=g.a000-secret-value": "g.a000-secret-value",
    '{"access_token": "ya29.A0AfH6", "refresh_token": "1//0g-refresh", "expires_in": 3600}': "ya29.A0AfH6",
    "refresh_token=AQD-long-refresh&grant_type=refresh_token": "AQD-long-refresh",
    "http://127.0.0.1:8888/callback?code=AQB-auth-code&state=xyz": "AQB-auth-code",
    "client_secret=GOCSPX-abc123": "GOCSPX-abc123",  # gitleaks:allow (fake value for the masking test)
}


class RedactTest(unittest.TestCase):
    def test_known_secret_shapes_are_masked(self):
        for text, secret in SECRETS.items():
            out = redact(text)
            self.assertNotIn(secret, out, text)
            self.assertIn(MASK, out, text)

    def test_all_cookie_values_masked(self):
        out = redact("cookie: SAPISID=one; __Secure-3PAPISID=two; HSID=three")
        for v in ("one", "two", "three"):
            self.assertNotIn(f"={v}", out)

    def test_normal_messages_unchanged(self):
        for text in (
            "Spotify API 401: token expired",
            "YTM call add_playlist_items failed (Read timed out), retry in 2s",
            "[1/3] Playlist: 12 songs, status code 404",
            "Search failed (songs) 'Kabe Każdy Dzień' attempt 1",
        ):
            self.assertEqual(redact(text), text)


class LogFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "app.log"
        self.root = logging.getLogger()
        self.saved = (self.root.handlers[:], self.root.level)
        setup_logging(path=self.path)

    def tearDown(self):
        for h in self.root.handlers:
            h.close()
        self.root.handlers, level = self.saved[0], self.saved[1]
        self.root.setLevel(level)
        self.tmp.cleanup()

    def test_secret_in_message_args_and_traceback_never_written(self):
        log = logging.getLogger("s2y.test")
        log.info("headers %s", {"authorization": "SAPISIDHASH 999_secret", "cookie": "SAPISID=leak1"})
        try:
            raise RuntimeError('token endpoint said {"access_token": "ya29.leak2"}')
        except RuntimeError:
            log.exception("Transfer failed")
        text = self.path.read_text(encoding="utf-8")
        for leak in ("999_secret", "leak1", "ya29.leak2"):
            self.assertNotIn(leak, text)
        self.assertIn("Transfer failed", text)
        self.assertIn("RuntimeError", text)

    def test_log_is_rotated(self):
        handler = self.root.handlers[0]
        self.assertEqual(handler.maxBytes, 1_000_000)
        self.assertEqual(handler.backupCount, 3)

    def test_locked_log_file_does_not_break_logging(self):
        """Another process holding app.log open makes the rename fail on Windows: logging must go on."""
        from unittest import mock

        handler = self.root.handlers[0]
        handler.maxBytes = 50
        log = logging.getLogger("s2y.test")
        with (
            mock.patch("os.rename", side_effect=PermissionError(32, "in use")),
            mock.patch.object(handler, "handleError", side_effect=AssertionError("logging error")),
        ):
            for i in range(20):
                log.warning("line %d with some text", i)
        handler.flush()
        self.assertIn("line 19", self.path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
