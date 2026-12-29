"""Mask secrets in shell commands before they reach the audit log or UI.

The audit surface is meant to show *what* the agent ran, without leaking
API keys, bearer tokens or passwords embedded in the command line.  Redaction
is best-effort and deliberately conservative: it never executes or parses the
command, only masks well-known secret shapes.
"""

from __future__ import annotations

import re
from typing import Tuple

MASK = "***"

_ENV_SUFFIXES = (
    "TOKEN", "SECRET", "PASSWORD", "PASSWD", "APIKEY", "API_KEY",
    "ACCESS_KEY", "PRIVATE_KEY",
)
_ENV_NAMES = {
    "TOKEN", "SECRET", "PASSWORD", "PASSWD", "APIKEY", "API_KEY",
    "ACCESS_KEY", "PRIVATE_KEY", "AUTH", "AUTHORIZATION", "COOKIE",
    "CREDENTIAL", "CREDENTIALS", "SESSION_KEY", "DB_URL", "DATABASE_URL",
    "DB_PASSWORD", "MYSQL_PWD", "PGPASSWORD", "AWS_SECRET_ACCESS_KEY",
    "AWS_ACCESS_KEY_ID", "GITHUB_TOKEN", "OPENAI_API_KEY", "BEARER",
}


def _env_sub(match: re.Match) -> str:
    name = match.group(1).upper()
    if name in _ENV_NAMES or name.endswith(_ENV_SUFFIXES):
        return "%s=%s" % (match.group(1), MASK)
    return match.group(0)


def _db_password_flag(match: re.Match) -> str:
    return "%s%s%s" % (match.group(1), match.group(2), MASK)


_RULES: Tuple[Tuple[re.Pattern, object], ...] = (
    # Authorization headers (curl -H, wget --header, etc.)
    (re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:bearer|basic|token|digest)?\s*[^\s\"',]+"),
     r"\1" + MASK),
    # Long options carrying credentials, either --opt=value or --opt value.
    (re.compile(r"(?i)(--(?:password|passwd|pass|token|secret|api[-_]?key|access[-_]?key|private[-_]?key|auth|client[-_]?secret)(?:=|\s+))(\"[^\"]*\"|'[^']*'|\S+)"),
     r"\1" + MASK),
    # Sensitive environment assignments only (PATH=... etc. stay readable).
    (re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(\"[^\"]*\"|'[^']*'|\S+)"),
     _env_sub),
    # Common token prefixes (GitHub, OpenAI-style, AWS, Slack, JWT).
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9_-]{12,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,})\b"),
     MASK),
    # URL credentials: scheme://user:password@host
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+:)[^@\s/]+(@)"),
     r"\1" + MASK + r"\2"),
    # Database CLI -pSECRET (attached) and -p SECRET (separate).
    (re.compile(r"(?i)\b(mysql|mysqldump|mariadb|psql|mongo|mongodump)\b([^\n]*?\s-p)([^\s\-][^\s]*)"),
     _db_password_flag),
    (re.compile(r"(?i)\b(mysql|mysqldump|mariadb|psql|mongo|mongodump)\b([^\n]*?\s-p\s+)(\S+)"),
     r"\1\2" + MASK),
)


def redact_command(text: str, max_chars: int = 0) -> str:
    """Collapse whitespace, mask known secrets and optionally truncate."""
    cleaned = " ".join(str(text or "").split())
    for pattern, replacement in _RULES:
        cleaned = pattern.sub(replacement, cleaned)
    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "…"
    return cleaned
