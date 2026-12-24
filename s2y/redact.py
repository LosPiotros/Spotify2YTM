"""Remove secrets from any text before it is written to a log.

Defence in depth: the app never logs tokens on purpose, but a library exception or a debug line could
contain a header, a cookie or a token response. Every log line (including tracebacks) passes through
redact(), so such values never reach app.log.
"""

from __future__ import annotations

import logging
import re

MASK = "***"

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Authorization: Bearer xyz / SAPISIDHASH 123_abc
    (re.compile(r"\b(Bearer|SAPISIDHASH|SAPISID1PHASH|SAPISID3PHASH|Basic)\s+[^\s\"',;]+", re.I), r"\1 " + MASK),
    # Google / YouTube session cookies: name=value
    (
        re.compile(
            r"\b((?:__Secure-[\w-]+|__Host-[\w-]+|SAPISID|APISID|HSID|SSID|SID|SIDCC|LOGIN_INFO|VISITOR_INFO1_LIVE|"
            r"YSC|PREF|NID)=)[^;\s\"',}]+"
        ),
        r"\1" + MASK,
    ),
    # JSON / form / header fields that carry secrets:  "access_token": "x"  refresh_token=x  cookie: x
    (
        re.compile(
            r"(\"?\b(?:access_token|refresh_token|id_token|client_secret|code_verifier|authorization|cookie|"
            r"x-goog-visitor-id|password)\b\"?\s*[:=]\s*\"?)[^\"&\s,}]+",
            re.I,
        ),
        r"\1" + MASK,
    ),
    # OAuth authorization code in a redirect URL: ?code=xyz / &code=xyz
    (re.compile(r"([?&]code=)[^&\s\"']+"), r"\1" + MASK),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


class RedactingFormatter(logging.Formatter):
    """A Formatter whose whole output (message, arguments and traceback) is passed through redact()."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))
