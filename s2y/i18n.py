"""Tiny gettext-style translation layer.

The Polish text is the key: _("Połącz konta") returns the text in the current language.
Translations live in s2y/locales.py (tuple order = LANG_ORDER). A unit test checks that
every _("...") used in the code has all translations.
"""

from __future__ import annotations

LANGS = {
    "pl": "Polski",
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
    "uk": "Українська",
}
LANG_ORDER = ("en", "de", "es", "fr", "uk")  # order of tuples in locales.CATALOG
_current = "pl"


def detect_system_language() -> str:
    try:
        import ctypes

        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x15: "pl", 0x09: "en", 0x07: "de", 0x0A: "es", 0x0C: "fr", 0x22: "uk"}.get(primary, "en")
    except Exception:
        return "en"


def set_language(code: str | None) -> str:
    global _current
    _current = code if code in LANGS else detect_system_language()
    return _current


def current() -> str:
    return _current


def _(text: str) -> str:
    if _current == "pl":
        return text
    from .locales import CATALOG

    row = CATALOG.get(text)
    if not row:
        return text
    return row[LANG_ORDER.index(_current)] or text


def tr(text: str, **kw) -> str:
    """Translate then format: tr("Połączono jako {name}", name=x)."""
    return _(text).format(**kw)


_FORMS = {
    "pl": ("utwór", "utwory", "utworów"),
    "uk": ("пісня", "пісні", "пісень"),
    "en": ("song", "songs"),
    "de": ("Titel", "Titel"),
    "es": ("canción", "canciones"),
    "fr": ("titre", "titres"),
}


def songs(n: int) -> str:
    """Correct plural for 'song' in the current language: 1 utwór / 2 utwory / 5 utworów."""
    forms = _FORMS[_current]
    if len(forms) == 2:
        one = n == 1 or (_current == "fr" and n == 0)
        return f"{n} {forms[0] if one else forms[1]}"
    if _current == "uk":
        if n % 10 == 1 and n % 100 != 11:
            return f"{n} {forms[0]}"
    elif n == 1:
        return f"{n} {forms[0]}"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} {forms[1]}"
    return f"{n} {forms[2]}"
