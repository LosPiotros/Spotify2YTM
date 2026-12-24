"""Every _("...") / tr("...") in the app must be translated into every language, with the same {placeholders}."""

import ast
import string
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from s2y import i18n  # noqa: E402
from s2y.locales import CATALOG  # noqa: E402

SKIP = {"gui.py", "locales.py"}  # gui.py = classic advanced view, Polish only


def used_keys() -> dict[str, str]:
    keys = {}
    for p in (ROOT / "s2y").rglob("*.py"):
        if p.name in SKIP:
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("_", "tr")
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                keys[node.args[0].value] = p.name
    return keys


def fields(s: str) -> set[str]:
    return {f for _, f, _, _ in string.Formatter().parse(s) if f}


class Translations(unittest.TestCase):
    def test_all_used_strings_translated(self):
        missing = {k: f for k, f in used_keys().items() if k not in CATALOG}
        self.assertEqual(missing, {}, "untranslated strings")

    def test_complete_and_placeholders_match(self):
        for key, row in CATALOG.items():
            self.assertEqual(len(row), len(i18n.LANG_ORDER), key)
            for lang, text in zip(i18n.LANG_ORDER, row, strict=True):
                self.assertTrue(text.strip(), f"{lang}: {key}")
                self.assertEqual(fields(text), fields(key), f"{lang}: {key}")

    def test_switch_and_plurals(self):
        try:
            i18n.set_language("en")
            self.assertEqual(i18n._("Połącz konta"), "Connect accounts")
            self.assertEqual(i18n.tr("Połączono jako {name}", name="X"), "Connected as X")
            self.assertEqual(i18n.songs(1), "1 song")
            self.assertEqual(i18n.songs(5), "5 songs")
            i18n.set_language("pl")
            self.assertEqual(
                [i18n.songs(n) for n in (1, 2, 5, 12, 22, 25)],
                ["1 utwór", "2 utwory", "5 utworów", "12 utworów", "22 utwory", "25 utworów"],
            )
            i18n.set_language("uk")
            self.assertEqual([i18n.songs(n) for n in (1, 3, 5, 21)], ["1 пісня", "3 пісні", "5 пісень", "21 пісня"])
        finally:
            i18n.set_language("pl")


if __name__ == "__main__":
    unittest.main()
