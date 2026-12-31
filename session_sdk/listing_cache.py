"""Listing results of large session files, kept between runs.

Counting the messages of a file means reading all of it, which takes seconds once sessions reach
gigabytes. This keeps the result (session id, cwd, timestamp, message count) until the file's size or
modification time changes. Session files are append-only, so when one has grown, reading resumes where
it stopped, provided the bytes just before that point are still the same. No conversation text is stored. ``UNISESSIONS_NO_CACHE=1`` turns it off.
Every failure here is ignored: the file is then read as if there were no cache.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from pathlib import Path

from session_sdk.models import SessionSummary
from session_sdk.paths import unisessions_cache_dir

#: Smaller files are read faster than they are looked up.
MIN_BYTES = 1 << 20
#: Raise this when a listing reader changes what it returns.
_VERSION = 2

_lock = threading.Lock()
_connections: dict[Path, sqlite3.Connection | None] = {}


def _connection() -> sqlite3.Connection | None:
    if os.environ.get("UNISESSIONS_NO_CACHE", "").strip().lower() in {"1", "true", "yes", "on"}:
        return None
    path = unisessions_cache_dir() / f"listing-v{_VERSION}.sqlite"
    if path not in _connections:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path, timeout=2, check_same_thread=False, isolation_level=None)
            db.execute("CREATE TABLE IF NOT EXISTS listing (reader TEXT, path TEXT, stamp TEXT, summary TEXT, size INTEGER, tail TEXT, PRIMARY KEY (reader, path)) WITHOUT ROWID")
            _connections[path] = db
        except (OSError, sqlite3.Error):
            _connections[path] = None
    return _connections[path]


def _tail(path: Path, size: int) -> str:
    """A hash of the last bytes before ``size``. Empty when they do not end a line, so nothing can resume there."""
    with path.open("rb") as handle:
        handle.seek(max(0, size - 65536))
        data = handle.read(min(size, 65536))
    return hashlib.sha256(data).hexdigest() if data.endswith(b"\n") else ""


def resume(reader: str, path: Path, size: int) -> tuple[int, SessionSummary | None]:
    """Where to continue counting a file that has grown to ``size``, and the summary up to there. ``(0, None)`` starts over."""
    if size < MIN_BYTES:
        return 0, None
    with _lock:
        db = _connection()
        if db is None:
            return 0, None
        try:
            row = db.execute("SELECT summary, size, tail FROM listing WHERE reader = ? AND path = ?", (reader, str(path))).fetchone()
            if row is None or not row[2] or row[1] > size or _tail(path, row[1]) != row[2]:
                return 0, None
            provider, session_id, cwd, timestamp, count = json.loads(row[0])
        except (OSError, sqlite3.Error, ValueError):
            return 0, None
    return row[1], SessionSummary(provider, session_id, cwd, timestamp, path, count)


def get(reader: str, path: Path, stamp: tuple[int, ...]) -> SessionSummary | None:
    with _lock:
        db = _connection()
        if db is None:
            return None
        try:
            row = db.execute("SELECT stamp, summary FROM listing WHERE reader = ? AND path = ?", (reader, str(path))).fetchone()
            if row is None or row[0] != repr(stamp):
                return None
            provider, session_id, cwd, timestamp, count = json.loads(row[1])
        except (sqlite3.Error, ValueError):
            return None
    return SessionSummary(provider, session_id, cwd, timestamp, path, count)


def put(reader: str, path: Path, stamp: tuple[int, ...], summary: SessionSummary) -> None:
    size = stamp[1]
    try:
        if path.stat().st_size != size:
            return  # it grew while it was read, so what was counted is not certain
        tail = _tail(path, size)
    except OSError:
        return
    value = json.dumps([summary.provider, summary.session_id, summary.cwd, summary.timestamp, summary.message_count])
    with _lock:
        db = _connection()
        if db is None:
            return
        try:
            db.execute("INSERT OR REPLACE INTO listing VALUES (?, ?, ?, ?, ?, ?)", (reader, str(path), repr(stamp), value, size, tail))
        except sqlite3.Error:
            return
