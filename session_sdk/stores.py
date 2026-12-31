from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

try:
    import orjson
    _HAS_ORJSON = True
except ImportError:
    _HAS_ORJSON = False

from session_sdk.commandcode_format import CommandCodeFormatError, migrate, parse_record
from session_sdk.json_types import JsonObject, as_list, as_object, as_str, string_value
from session_sdk import listing_cache
from session_sdk.jsonl import JsonlFile, _dumps, _loads, count_records, lines_between, open_jsonl, record_type
from session_sdk.models import NativeSession, SessionSummary
from session_sdk.paths import WindowsDefaults, codex_date_parts, codex_filename_timestamp, decode_grok_cwd_dirname, encode_commandcode_cwd, encode_factory_cwd, encode_grok_cwd_dirname, encode_omp_cwd, encode_pi_cwd, epoch_ms_to_iso, pi_filename_timestamp, sanitize_claude_cwd

import sqlite3 as _sqlite3


def _json_loads(data: str | bytes) -> object:
    return _loads(data)


def _open_readonly(database: Path) -> _sqlite3.Connection:
    """Open another tool's live database without being able to change it."""
    connection = _sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = _sqlite3.Row
    return connection


class SessionStore:
    provider_name: str

    def _cached(self, reader, path: Path):
        """Result of a per-file listing reader (`_safe_summary`, `_safe_metadata`, ...), cached
        until the file's mtime or size changes (for SQLite stores, also its -wal file). Listing
        used to re-read every session on every call: ~3 s per search across all providers."""
        memo = self.__dict__.get("_summary_memo")
        if memo is None:
            memo = self.__dict__.setdefault("_summary_memo", {})
        try:
            st = os.stat(path)
        except OSError:
            return reader(path)
        stamp: tuple[int, ...] = (st.st_mtime_ns, st.st_size)
        try:
            wal = os.stat(f"{path}-wal")
            stamp += (wal.st_mtime_ns, wal.st_size)
        except OSError:
            pass
        key = (reader.__name__, str(path))
        hit = memo.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
        saved = st.st_size >= listing_cache.MIN_BYTES
        name = f"{type(self).__name__}.{reader.__name__}"
        value = listing_cache.get(name, path, stamp) if saved else None
        if value is None:
            value = reader(path)
            if saved and isinstance(value, SessionSummary) and value.path == path:
                listing_cache.put(name, path, stamp, value)
        memo[key] = (stamp, value)
        return value

    def invalidate_paths(self) -> None:
        """Forget the cached list of session files (and the id index), so the next listing sees
        sessions created since. Cached per-file summaries stay valid."""
        if hasattr(self, "_path_cache"):
            self._path_cache = None
        if hasattr(self, "_id_index"):
            self._id_index = None

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        raise NotImplementedError

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        raise NotImplementedError

    def load_path(self, path: Path) -> NativeSession:
        raise NotImplementedError


class CodexStore(SessionStore):
    provider_name = "codex"

    def __init__(self, codex_home: Path, session_dir: Path | None = None) -> None:
        self._codex_home = codex_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._codex_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [summary for path in paths if (summary := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="cx-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Codex session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.name:
                return path
        return None

    def destination_path(self, session_id: str, timestamp: str) -> Path:
        year, month, day = codex_date_parts(timestamp)
        filename = f"rollout-{codex_filename_timestamp(timestamp)}-{session_id}.jsonl"
        return self._active_session_root() / year / month / day / filename

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        roots = self._session_roots()
        paths: list[Path] = []
        for root in roots:
            if root.exists():
                plain = list(root.rglob("*.jsonl"))
                known = set(plain)
                paths.extend(plain)
                # Codex compresses older sessions. While it works, both files can exist.
                paths.extend(path for path in root.rglob("*.jsonl.zst") if path.with_suffix("") not in known)
        paths.sort()
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            sid = self._id_from_filename(path)
            if sid:
                index[sid] = path
        self._id_index = index
        return index

    def _session_roots(self) -> list[Path]:
        if self._session_dir is not None:
            return [self._session_dir]
        return [self._codex_home / "sessions", self._codex_home / "archived_sessions"]

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._codex_home / "sessions")

    def _load_file(self, path: Path) -> NativeSession:
        records = self._normalize_records(JsonlFile(path).read())
        meta = self._first_payload(records, "session_meta")
        session_id = string_value(meta, "id") or self._id_from_filename(path)
        cwd = string_value(meta, "cwd") or ""
        timestamp = string_value(meta, "timestamp") or self._timestamp_from_file(path)
        return NativeSession("codex", session_id, cwd, timestamp, path, records)

    def _safe_load_file(self, path: Path) -> NativeSession | None:
        try:
            return self._load_file(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Codex session {path}: {exc}", file=sys.stderr)
            return None

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            meta = self._read_head_meta(path)
            session_id = string_value(meta, "id") or self._id_from_filename(path)
            cwd = string_value(meta, "cwd") or ""
            timestamp = string_value(meta, "timestamp") or self._timestamp_from_file(path)
            return SessionSummary("codex", session_id, cwd, timestamp, path, -1)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Codex session {path}: {exc}", file=sys.stderr)
            return None

    @staticmethod
    def _read_head_meta(path: Path) -> JsonObject:
        with open_jsonl(path) as handle:
            for line_number, line in enumerate(handle, start=1):
                if line_number > 200:
                    break
                stripped = line.strip()
                if not stripped:
                    continue
                value = _json_loads(stripped)
                if not isinstance(value, dict):
                    raise ValueError(f"{path}:{line_number} is not a JSON object")
                record = as_object(value)
                if record is None:
                    continue
                if record.get("type") == "session_meta":
                    payload = as_object(record.get("payload"))
                    if payload is not None:
                        return payload
                # Old format: first record has id/timestamp directly, no type field
                if line_number == 1 and "type" not in record and "id" in record:
                    return record
        return {}

    @staticmethod
    def _first_payload(records: list[JsonObject], record_type: str) -> JsonObject:
        for record in records:
            if record.get("type") == record_type:
                payload = as_object(record.get("payload"))
                if payload is not None:
                    return payload
        return {}

    @staticmethod
    def _normalize_records(records: list[JsonObject]) -> list[JsonObject]:
        """Normalize old flat Codex format to the new wrapped format."""
        if not records:
            return records
        first = records[0]
        # New format: first record has type == "session_meta"
        if first.get("type") == "session_meta":
            return records
        # Old format: first record has id/timestamp directly, no type field
        if "type" not in first and "id" in first:
            normalized: list[JsonObject] = [
                {
                    "type": "session_meta",
                    "timestamp": first.get("timestamp", ""),
                    "payload": {
                        "id": first.get("id", ""),
                        "timestamp": first.get("timestamp", ""),
                        "cwd": first.get("cwd", ""),
                    },
                }
            ]
            for record in records[1:]:
                # Skip state records
                if "record_type" in record:
                    continue
                # Already wrapped (unlikely in old format, but safe)
                if record.get("type") == "response_item":
                    normalized.append(record)
                    continue
                # Flat message: {"type":"message","role":"...","content":[...]}
                if record.get("type") == "message":
                    normalized.append({
                        "type": "response_item",
                        "timestamp": record.get("timestamp", first.get("timestamp", "")),
                        "payload": record,
                    })
                    continue
                # Unknown record type -- pass through as-is
                normalized.append(record)
            return normalized
        return records

    # rollout-<local time>-<thread id>[_<rollout id>].jsonl[.zst]. The second id is there after a revert.
    _ROLLOUT_RE = re.compile(r"rollout-(.+?)-([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})(?:_[0-9a-fA-F-]{36})?")

    @staticmethod
    def _stem(path: Path) -> str:
        return path.name.removesuffix(".zst").removesuffix(".jsonl")

    @classmethod
    def _id_from_filename(cls, path: Path) -> str:
        stem = cls._stem(path)
        match = cls._ROLLOUT_RE.fullmatch(stem)
        if match:
            return match.group(2)
        candidate = stem[-36:]
        return candidate if len(stem) >= 36 and candidate.count("-") == 4 else stem

    @classmethod
    def _timestamp_from_file(cls, path: Path) -> str:
        match = cls._ROLLOUT_RE.fullmatch(cls._stem(path))
        return match.group(1) if match else str(path.stat().st_mtime_ns)

    @staticmethod
    def _message_count(records: list[JsonObject]) -> int:
        total = 0
        for record in records:
            payload = as_object(record.get("payload"))
            if payload is not None and payload.get("type") == "message":
                total += 1
        return total


class PiStore(SessionStore):
    provider_name = "pi"

    def __init__(self, pi_agent_home: Path, session_dir: Path | None = None) -> None:
        self._pi_agent_home = pi_agent_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._pi_agent_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="pi-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_metadata, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="pi-meta") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_metadata, p), paths))
        return [s for s in results if s is not None]

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Pi session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.name:
                return path
        # A renamed or copied file has another id in its header than in its name. Listings show the header's.
        return next((summary.path for summary in self.list_metadata() if summary.session_id == session_id), None)

    def destination_path(self, session_id: str, timestamp: str, cwd: str) -> Path:
        filename = f"{pi_filename_timestamp(timestamp)}_{session_id}.jsonl"
        return self._active_session_root() / encode_pi_cwd(cwd) / filename

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(path for path in root.rglob("*.jsonl") if "tasks" not in path.relative_to(root).parts)
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            stem = path.stem
            if "_" in stem:
                sid = stem.rsplit("_", 1)[-1]
                if sid:
                    index[sid] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._pi_agent_home / "sessions")

    def _load_file(self, path: Path) -> NativeSession:
        records = JsonlFile(path).read()
        header = records[0] if records else {}
        session_id = string_value(header, "id") or path.stem.rsplit("_", 1)[-1]
        cwd = string_value(header, "cwd") or ""
        timestamp = string_value(header, "timestamp") or ""
        return NativeSession("pi", session_id, cwd, timestamp, path, records)

    def _safe_load_file(self, path: Path) -> NativeSession | None:
        try:
            return self._load_file(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Pi session {path}: {exc}", file=sys.stderr)
            return None

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            metadata = self._safe_metadata(path)
            if metadata is None:
                return None
            end = path.stat().st_size
            start, before = listing_cache.resume("PiStore._safe_summary", path, end)
            message_count = (before.message_count if before else 0) + count_records(path, "message", start, end)
            return SessionSummary("pi", metadata.session_id, metadata.cwd, metadata.timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Pi session {path}: {exc}", file=sys.stderr)
            return None

    def _safe_metadata(self, path: Path) -> SessionSummary | None:
        try:
            with path.open("rb") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    value = _json_loads(stripped)
                    if not isinstance(value, dict) or value.get("type") != "session":
                        return None
                    session_id = string_value(value, "id") or path.stem.rsplit("_", 1)[-1]
                    cwd = string_value(value, "cwd") or ""
                    timestamp = string_value(value, "timestamp") or ""
                    return SessionSummary("pi", session_id, cwd, timestamp, path, -1)
            return None
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Pi session {path}: {exc}", file=sys.stderr)
            return None

    @staticmethod
    def _message_count(records: list[JsonObject]) -> int:
        return sum(1 for record in records if record.get("type") == "message")


OMP_TITLE_SLOT_BYTES = 256


def omp_title_slot(title: str, updated_at: str, source: str | None = "auto") -> JsonObject:
    """OMP's first line: a ``title`` record padded with spaces to exactly 256 bytes including its
    newline, so omp can rewrite the title in place. Same layout and key order as
    ``serializeTitleSlot`` in omp's session-title-slot.ts; a title too long for the slot is cut
    at the last code point that fits."""

    def slot(text: str, pad: str) -> JsonObject:
        record: JsonObject = {"type": "title", "v": 1, "title": text}
        if source:
            record["source"] = source
        record["updatedAt"] = updated_at
        record["pad"] = pad
        return record

    def line_bytes(record: JsonObject) -> int:
        return len(_dumps(record)) + 1

    low, high, kept = 0, len(title), ""
    while low <= high:
        middle = (low + high) // 2
        if line_bytes(slot(title[:middle], "")) <= OMP_TITLE_SLOT_BYTES:
            kept = title[:middle]
            low = middle + 1
        else:
            high = middle - 1
    padding = OMP_TITLE_SLOT_BYTES - line_bytes(slot(kept, ""))
    if padding < 0:
        raise ValueError("OMP title slot metadata does not fit in the fixed-width slot")
    return slot(kept, " " * padding)


class OmpStore(SessionStore):
    """Filesystem store for OMP (oh-my-pi) sessions.

    OMP keeps one JSONL file per session at ``sessions/<bucket>/<timestamp>_<id>.jsonl``, where
    the bucket encodes the session cwd (see ``encode_omp_cwd``). Line one is a fixed-width
    ``title`` slot that omp rewrites in place, line two the ``session`` header, and every later
    line an entry linked to its parent by ``parentId``. Files in deeper folders hold subagent
    transcripts and are not sessions of their own, so listing skips them, as omp does.
    """

    provider_name = "omp"

    def __init__(self, omp_agent_home: Path, session_dir: Path | None = None) -> None:
        self._omp_agent_home = omp_agent_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._omp_agent_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="omp-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_metadata, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="omp-meta") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_metadata, p), paths))
        return [s for s in results if s is not None]

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"OMP session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        # A unique prefix of the id also loads the session, as Pi's --session does. An ambiguous
        # prefix matches nothing rather than an arbitrary session.
        matches = [path for sid, path in index.items() if sid.startswith(session_id)]
        return matches[0] if len(matches) == 1 else None

    def destination_path(self, session_id: str, timestamp: str, cwd: str) -> Path:
        filename = f"{pi_filename_timestamp(timestamp)}_{session_id}.jsonl"
        return self._active_session_root() / encode_omp_cwd(cwd) / filename

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        if records and records[0].get("type") == "title" and len(_dumps(records[0])) + 1 != OMP_TITLE_SLOT_BYTES:
            raise ValueError(f"OMP title slot must be exactly {OMP_TITLE_SLOT_BYTES} bytes; build it with omp_title_slot()")
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(path for path in root.glob("*/*.jsonl") if path.is_file())
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            stem = path.stem
            if "_" in stem:
                sid = stem.rsplit("_", 1)[-1]
                if sid:
                    index[sid] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._omp_agent_home / "sessions")

    def _load_file(self, path: Path) -> NativeSession:
        records = self._logical_records(JsonlFile(path).read())
        header = records[0] if records and records[0].get("type") == "session" else {}
        session_id = string_value(header, "id") or path.stem.rsplit("_", 1)[-1]
        cwd = string_value(header, "cwd") or ""
        timestamp = string_value(header, "timestamp") or ""
        return NativeSession("omp", session_id, cwd, timestamp, path, records)

    @staticmethod
    def _logical_records(records: list[JsonObject]) -> list[JsonObject]:
        """Drop the title slot and fold its title into the header, as omp's loader does. The slot
        is the current title: omp rewrites it in place and leaves the header line as written."""
        if not records or records[0].get("type") != "title":
            return records
        slot, rest = records[0], records[1:]
        title = slot.get("title")
        if rest and rest[0].get("type") == "session" and isinstance(title, str) and title:
            header = dict(rest[0])
            header["title"] = title
            source = slot.get("source")
            if source in ("auto", "user"):
                header["titleSource"] = source
            rest = [header, *rest[1:]]
        return rest

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            metadata = self._safe_metadata(path)
            if metadata is None:
                return None
            message_count = count_records(path, "message")
            return SessionSummary("omp", metadata.session_id, metadata.cwd, metadata.timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable OMP session {path}: {exc}", file=sys.stderr)
            return None

    def _safe_metadata(self, path: Path) -> SessionSummary | None:
        """Summary from the header alone (``message_count`` -1). The header is the first line,
        or the second when the file starts with a title slot."""
        try:
            with path.open("rb") as handle:
                seen = 0
                for line in handle:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    value = _json_loads(stripped)
                    seen += 1
                    if seen == 1 and isinstance(value, dict) and value.get("type") == "title":
                        continue
                    if not isinstance(value, dict) or value.get("type") != "session":
                        return None
                    session_id = string_value(value, "id") or path.stem.rsplit("_", 1)[-1]
                    cwd = string_value(value, "cwd") or ""
                    timestamp = string_value(value, "timestamp") or ""
                    return SessionSummary("omp", session_id, cwd, timestamp, path, -1)
            return None
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable OMP session {path}: {exc}", file=sys.stderr)
            return None


class CommandCodeStore(SessionStore):
    """Filesystem store for Command Code sessions.

    A session is ``projects/<encoded cwd>/<session-id>.jsonl``. The folder is the cwd lowercased, with
    each run of other characters as ``-``. Sidecar files (``.meta.json``, ``.checkpoints.jsonl``,
    ``.prompts.jsonl``) sit beside each session and are not sessions. Every file version the CLI reads
    is accepted; ``commandcode_format.migrate`` turns each into version 3 records in memory. A version 1 or
    2 file has no cwd of its own, so it takes the cwd of a version 3 file in the same folder.
    """

    provider_name = "commandcode"
    _SIDECAR_SUFFIXES = (".checkpoints.jsonl", ".prompts.jsonl")

    def __init__(self, commandcode_home: Path, session_dir: Path | None = None) -> None:
        self._commandcode_home = commandcode_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None
        self._folder_cwds: dict[Path, str] = {}

    @property
    def root(self) -> Path:
        return self._commandcode_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="commandcode-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_metadata, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="commandcode-meta") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_metadata, p), paths))
        return [s for s in results if s is not None]

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Command Code session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        # A unique prefix of the id also loads the session, as `command-code --session` does.
        matches = [path for sid, path in index.items() if sid.startswith(session_id)]
        return matches[0] if len(matches) == 1 else None

    def destination_path(self, session_id: str, timestamp: str, cwd: str) -> Path:
        return self._active_session_root() / encode_commandcode_cwd(cwd) / f"{session_id}.jsonl"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(
            path
            for path in root.glob("*/*.jsonl")
            if path.is_file() and not path.name.endswith(self._SIDECAR_SUFFIXES)
        )
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is None:
            self._id_index = {path.stem: path for path in self._session_paths()}
        return self._id_index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._commandcode_home / "projects")

    def _folder_cwd(self, folder: Path) -> str:
        """The cwd of a version 3 file in this folder, which names the cwd of the folder's older files."""
        if folder not in self._folder_cwds:
            cwd = ""
            for path in sorted(folder.glob("*.jsonl")):
                if path.name.endswith(self._SIDECAR_SUFFIXES):
                    continue
                header = self._first_record(path)
                if header is not None and header.get("type") == "session" and header.get("version") == 3:
                    cwd = string_value(header, "cwd") or ""
                    break
            self._folder_cwds[folder] = cwd
        return self._folder_cwds[folder]

    @staticmethod
    def _first_record(path: Path) -> JsonObject | None:
        with path.open("rb") as handle:
            for raw in handle:
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    return parse_record(line)
        return None

    @staticmethod
    def _model_of(path: Path) -> str | None:
        meta = path.with_name(f"{path.stem}.meta.json")
        if not meta.is_file():
            return None
        try:
            value = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return string_value(value, "model") if isinstance(value, dict) else None

    @staticmethod
    def _fallback_timestamp(path: Path) -> str:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _load_file(self, path: Path) -> NativeSession:
        # Not splitlines(): a JSON string may hold U+2028 and other characters it splits on.
        lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        session_id = path.stem
        cwd = self._folder_cwd(path.parent)
        fallback = self._fallback_timestamp(path)
        migrated = migrate(lines, session_id=session_id, cwd=cwd, fallback_timestamp=fallback, model=self._model_of(path))
        if migrated.corrupted:
            print(f"warning: skipped {migrated.corrupted} unreadable line(s) in {path}", file=sys.stderr)
        header = migrated.records[0]
        return NativeSession(
            "commandcode",
            string_value(header, "id") or session_id,
            string_value(header, "cwd") or cwd,
            string_value(header, "timestamp") or fallback,
            path,
            migrated.records,
        )

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            session = self._load_file(path)
        except (OSError, ValueError, CommandCodeFormatError) as exc:
            print(f"warning: skipped unreadable Command Code session {path}: {exc}", file=sys.stderr)
            return None
        message_count = sum(1 for record in session.records if record.get("type") == "message")
        return SessionSummary("commandcode", session.session_id, session.cwd, session.timestamp, path, message_count)

    def _safe_metadata(self, path: Path) -> SessionSummary | None:
        """Summary from the first line alone (``message_count`` -1). A version 1 or 2 file has no header,
        so its cwd comes from its folder and its timestamp from the file's modification time."""
        try:
            header = self._first_record(path)
        except (OSError, ValueError) as exc:
            print(f"warning: skipped unreadable Command Code session {path}: {exc}", file=sys.stderr)
            return None
        if header is not None and header.get("type") == "session" and header.get("version") == 3:
            return SessionSummary(
                "commandcode",
                string_value(header, "id") or path.stem,
                string_value(header, "cwd") or "",
                string_value(header, "timestamp") or "",
                path,
                -1,
            )
        return SessionSummary("commandcode", path.stem, self._folder_cwd(path.parent), self._fallback_timestamp(path), path, -1)


class ClaudeStore(SessionStore):
    provider_name = "claude"

    def __init__(self, claude_home: Path, session_dir: Path | None = None) -> None:
        self._claude_home = claude_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._claude_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="cc-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Claude session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.name:
                return path
        return None

    def destination_path(self, session_id: str, cwd: str) -> Path:
        return self._active_session_root() / sanitize_claude_cwd(cwd) / f"{session_id}.jsonl"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(p for p in root.rglob("*.jsonl") if "/subagents/" not in str(p).replace("\\", "/") and "/tool-results/" not in str(p).replace("\\", "/"))
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            stem = path.stem
            if len(stem) == 36 and stem.count("-") == 4:
                index[stem] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._claude_home / "projects")

    def _load_file(self, path: Path) -> NativeSession:
        records = JsonlFile(path).read()
        session_id = path.stem
        cwd = ""
        timestamp = ""
        for record in records:
            if record.get("type") in ("user", "assistant", "system", "attachment"):
                session_id = string_value(record, "sessionId") or session_id
                cwd = string_value(record, "cwd") or cwd
                timestamp = string_value(record, "timestamp") or timestamp
                break
        return NativeSession("claude", session_id, cwd, timestamp, path, records)

    @staticmethod
    def _line_object(line: bytes) -> JsonObject:
        try:
            return as_object(_json_loads(line)) or {}
        except ValueError:
            return {}

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            end = path.stat().st_size
            start, before = listing_cache.resume("ClaudeStore._safe_summary", path, end)
            session_id = before.session_id if before else path.stem
            cwd = before.cwd if before else ""
            timestamp = before.timestamp if before else ""
            message_count = before.message_count if before else 0
            last = b""
            for line in lines_between(path, start, end):
                if line.isspace():
                    continue
                rtype = record_type(line)
                if rtype not in ("user", "assistant", "system"):
                    continue
                if rtype != "system":
                    message_count += 1
                    last = line
                if not cwd or not timestamp:
                    value = self._line_object(line)
                    cwd = cwd or string_value(value, "cwd") or ""
                    timestamp = timestamp or string_value(value, "timestamp") or ""
            if last:
                session_id = string_value(self._line_object(last), "sessionId") or session_id
            return SessionSummary("claude", session_id, cwd, timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Claude session {path}: {exc}", file=sys.stderr)
            return None


class DevinStore(SessionStore):
    """Devin CLI and Devin Desktop sessions, which share ``cli/sessions.db``.

    ``message_nodes`` holds a forest of messages per session. ``sessions.main_chain_id`` is the leaf
    of the branch Devin resumes. After a compaction the branch restarts from a summary node, whose
    ``summarized_from`` metadata names the last message it replaced. Older versions wrote ATIF JSON
    files to ``cli/transcripts/``; those are read when the database has no messages for a session.
    A database session has the virtual path ``sessions.db/<session id>``.
    """

    provider_name = "devin"

    def __init__(self, devin_home: Path, session_dir: Path | None = None) -> None:
        self._devin_home = devin_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._devin_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        result: list[SessionSummary] = []
        seen: set[str] = set()
        for row in self._db_rows().values():
            sid = str(row["id"])
            count = int(str(row["message_count"]))
            path = self._db_path() / sid
            if not count:
                path = self._transcript_path(sid)
                count = self._count_transcript_messages(path) if path.exists() else -1
            seen.add(sid)
            result.append(SessionSummary("devin", sid, str(row["working_directory"]), epoch_ms_to_iso(int(str(row["created_at"])) * 1000), path, count))
        for path in self._session_paths():
            summary = self._cached(self._safe_summary, path)
            if summary is not None and summary.session_id not in seen:
                result.append(summary)
        result.sort(key=lambda s: s.timestamp, reverse=True)
        return result

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        row = self._db_row(session_id)
        if row is not None and row["message_count"]:
            return self._load_db_session(session_id)
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Devin session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        if path.parent.name == self._DB_NAME:
            return self._load_db_session(path.name)
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.stem:
                return path
        return None

    def destination_path(self, session_id: str) -> Path:
        return self._active_session_root() / f"{session_id}.json"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        if path.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file: {path}")
        if not records:
            raise ValueError("Devin export requires a JSON payload")
        path.parent.mkdir(parents=True, exist_ok=True)
        if _HAS_ORJSON:
            path.write_bytes(orjson.dumps(records[0], option=orjson.OPT_INDENT_2))
        else:
            path.write_text(json.dumps(records[0], indent=2), encoding="utf-8")

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._transcript_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(root.glob("*.json"))
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            index[path.stem] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._devin_home / "cli" / "transcripts")

    def _transcript_root(self) -> Path:
        return self._session_dir or (self._devin_home / "cli" / "transcripts")

    def _transcript_path(self, session_id: str) -> Path:
        return self._transcript_root() / f"{session_id}.json"

    _DB_NAME = "sessions.db"

    def _db_path(self) -> Path:
        return self._devin_home / "cli" / self._DB_NAME

    def _db_rows(self) -> dict[str, dict[str, object]]:
        """Session rows by id. Empty when the caller chose a transcript directory of its own."""
        db_path = self._db_path()
        if self._session_dir is not None or not db_path.is_file():
            return {}
        rows: dict[str, dict[str, object]] = self._cached(self._read_db_rows, db_path)
        return rows

    @staticmethod
    def _read_db_rows(db_path: Path) -> dict[str, dict[str, object]]:
        try:
            with closing(_open_readonly(db_path)) as connection:
                rows = {
                    str(row["id"]): {**dict(row), "message_count": 0}
                    for row in connection.execute(
                        "SELECT id, working_directory, model, created_at, last_activity_at, title FROM sessions ORDER BY last_activity_at DESC"
                    )
                }
                if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'message_nodes'").fetchone():
                    # Devin copies messages between branches under the same message_id.
                    for sid, count in connection.execute(
                        "SELECT session_id, COUNT(DISTINCT json_extract(chat_message, '$.message_id')) FROM message_nodes "
                        "WHERE json_extract(chat_message, '$.role') IN ('user', 'assistant') GROUP BY session_id"
                    ):
                        if str(sid) in rows:
                            rows[str(sid)]["message_count"] = int(count)
                return rows
        except _sqlite3.Error as exc:
            print(f"warning: skipped unreadable Devin database {db_path}: {exc}", file=sys.stderr)
            return {}

    def _load_db_session(self, session_id: str) -> NativeSession:
        with closing(_open_readonly(self._db_path())) as connection:
            session = connection.execute(
                "SELECT working_directory, model, created_at, main_chain_id, title FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if session is None:
                raise FileNotFoundError(f"Devin session not found: {session_id}")
            nodes = {
                int(row["node_id"]): row
                for row in connection.execute(
                    "SELECT node_id, parent_node_id, chat_message, metadata FROM message_nodes WHERE session_id = ?", (session_id,)
                )
            }
        head = session["main_chain_id"]
        if head not in nodes:
            head = max(nodes, default=None)
        steps: list[JsonObject] = []
        for message, is_summary in self._db_messages(nodes, head):
            step = self._db_step(message, is_summary)
            step["step_id"] = len(steps) + 1
            steps.append(step)
        cwd = str(session["working_directory"] or "")
        transcript: JsonObject = {
            "schema_version": "ATIF-v1.7",
            "session_id": session_id,
            "agent": {"name": "devin", "model_name": str(session["model"] or ""), "extra": {"cwd": cwd, "title": session["title"]}},
            "steps": steps,
        }
        timestamp = epoch_ms_to_iso(int(session["created_at"]) * 1000)
        return NativeSession("devin", session_id, cwd, timestamp, self._db_path() / session_id, [transcript])

    @staticmethod
    def _db_messages(nodes: dict[int, _sqlite3.Row], head: int | None) -> list[tuple[JsonObject, bool]]:
        """``(message, is_summary)`` from the start of the session to ``head``, through compactions."""
        chain: list[tuple[JsonObject, bool]] = []
        visited: set[int] = set()
        current = head
        while current is not None and current in nodes and current not in visited:
            visited.add(current)
            row = nodes[current]
            source = _json_object(row["metadata"] or "{}").get("summarized_from")
            is_summary = isinstance(source, int) and source in nodes
            chain.append((_json_object(row["chat_message"]), is_summary))
            # The nodes above a summary are only the re-sent system prompt.
            current = source if is_summary else row["parent_node_id"]
        chain.reverse()
        messages: list[tuple[JsonObject, bool]] = []
        seen: set[str] = set()
        for message, is_summary in chain:
            message_id = string_value(message, "message_id")
            if message_id and message_id in seen:
                continue
            seen.add(message_id or "")
            messages.append((message, is_summary))
        return messages

    @staticmethod
    def _db_step(message: JsonObject, is_summary: bool) -> JsonObject:
        """One ``chat_message`` as an ATIF step, the shape of the older transcript files."""
        role = string_value(message, "role")
        metadata = as_object(message.get("metadata")) or {}
        step: JsonObject = {"timestamp": string_value(metadata, "created_at") or "", "message": message.get("content") or ""}
        if is_summary:
            return {**step, "source": "user", "extra": {"compaction": True}}
        if role == "tool":
            extensions = as_object(metadata.get("extensions")) or {}
            result: JsonObject = {
                "source_call_id": string_value(message, "tool_call_id") or "",
                "content": message.get("content") or "",
                "is_error": "chisel/tool_failure" in extensions,
            }
            return {**step, "source": "tool", "message": "", "observation": {"results": [result]}}
        if role == "assistant":
            calls: list[JsonObject] = []
            for item in as_list(message.get("tool_calls")) or []:
                call = as_object(item) or {}
                arguments = call.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = _json_loads(arguments.encode("utf-8"))
                    except ValueError:
                        arguments = {"input": arguments}
                calls.append({"tool_call_id": call.get("id"), "function_name": call.get("name"), "arguments": as_object(arguments) or {}})
            thinking = as_object(message.get("thinking")) or {}
            return {
                **step,
                "source": "agent",
                "reasoning_content": string_value(thinking, "thinking") or "",
                "tool_calls": calls,
                "extra": {"generation_model": string_value(metadata, "generation_model") or ""},
            }
        # Devin adds rules, editor state and similar context as system messages, and as user
        # messages that are not marked as typed by the user.
        contextual = role != "user" or metadata.get("is_user_input") is not True
        return {**step, "source": "system" if role == "system" else "user", "extra": {"is_contextual": contextual}}

    def _db_row(self, session_id: str) -> dict[str, object] | None:
        return self._db_rows().get(session_id)

    def _load_file(self, path: Path) -> NativeSession:
        data = _json_loads(path.read_bytes())
        transcript = as_object(data)
        if transcript is None:
            raise ValueError(f"{path} is not a JSON object")
        session_id = string_value(transcript, "session_id") or path.stem
        agent = as_object(transcript.get("agent")) or {}
        extra = as_object(agent.get("extra")) or {}
        cwd = string_value(extra, "cwd") or ""
        steps = as_list(transcript.get("steps")) or []
        first_ts = ""
        if steps:
            first_step = as_object(steps[0])
            if first_step is not None:
                first_ts = string_value(first_step, "timestamp") or ""
        if not cwd or not first_ts:
            db_row = self._db_row(session_id)
            if db_row:
                if not cwd:
                    cwd = str(db_row.get("working_directory", ""))
                if not first_ts:
                    created = db_row.get("created_at")
                    if isinstance(created, int):
                        first_ts = epoch_ms_to_iso(created * 1000)
        return NativeSession("devin", session_id, cwd, first_ts, path, [transcript])

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            data = _json_loads(path.read_bytes())
            transcript = as_object(data)
            if transcript is None:
                return None
            session_id = string_value(transcript, "session_id") or path.stem
            agent = as_object(transcript.get("agent")) or {}
            extra = as_object(agent.get("extra")) or {}
            cwd = string_value(extra, "cwd") or ""
            steps = as_list(transcript.get("steps")) or []
            first_ts = ""
            if steps:
                first_step = as_object(steps[0])
                if first_step is not None:
                    first_ts = string_value(first_step, "timestamp") or ""
            if not cwd or not first_ts:
                db_row = self._db_row(session_id)
                if db_row:
                    if not cwd:
                        cwd = str(db_row.get("working_directory", ""))
                    if not first_ts:
                        created = db_row.get("created_at")
                        if isinstance(created, int):
                            first_ts = epoch_ms_to_iso(created * 1000)
            message_count = self._count_transcript_messages_from_obj(transcript)
            return SessionSummary("devin", session_id, cwd, first_ts, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Devin transcript {path}: {exc}", file=sys.stderr)
            return None

    @staticmethod
    def _count_transcript_messages(path: Path) -> int:
        try:
            data = _json_loads(path.read_bytes())
            transcript = as_object(data)
            if transcript is None:
                return 0
            return DevinStore._count_transcript_messages_from_obj(transcript)
        except (OSError, ValueError, json.JSONDecodeError):
            return 0

    @staticmethod
    def _count_transcript_messages_from_obj(transcript: JsonObject) -> int:
        steps = as_list(transcript.get("steps")) or []
        return sum(
            1 for step in steps
            if isinstance(step, dict) and step.get("source") in ("user", "agent")
        )


class FactoryStore(SessionStore):
    provider_name = "factory"

    def __init__(self, factory_home: Path, session_dir: Path | None = None) -> None:
        self._factory_home = factory_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._factory_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="factory-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Factory session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.stem:
                return path
        return None

    def destination_path(self, session_id: str, cwd: str) -> Path:
        return self._active_session_root() / encode_factory_cwd(cwd) / f"{session_id}.jsonl"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        JsonlFile(path).write(records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(p for p in root.rglob("*.jsonl"))
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            stem = path.stem
            if len(stem) == 36 and stem.count("-") == 4:
                index[stem] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._factory_home / "sessions")

    def _load_file(self, path: Path) -> NativeSession:
        records = JsonlFile(path).read()
        session_id = path.stem
        cwd = ""
        timestamp = ""
        for record in records:
            if record.get("type") == "session_start":
                session_id = string_value(record, "id") or session_id
                cwd = string_value(record, "cwd") or cwd
                timestamp = string_value(record, "timestamp") or ""
                break
        if not timestamp:
            for record in records:
                if record.get("type") == "message":
                    timestamp = string_value(record, "timestamp") or ""
                    break
        return NativeSession("factory", session_id, cwd, timestamp, path, records)

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            session_id = path.stem
            cwd = ""
            timestamp = ""
            message_count = 0
            with open_jsonl(path) as handle:
                for line in handle:
                    if line.isspace():
                        continue
                    rtype = record_type(line)
                    if rtype == "message":
                        message_count += 1
                    if rtype == "session_start" or (rtype == "message" and not timestamp):
                        try:
                            value = as_object(_json_loads(line)) or {}
                        except ValueError:
                            continue
                        timestamp = string_value(value, "timestamp") or timestamp
                        if rtype == "session_start":
                            session_id = string_value(value, "id") or session_id
                            cwd = string_value(value, "cwd") or cwd
            return SessionSummary("factory", session_id, cwd, timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Factory session {path}: {exc}", file=sys.stderr)
            return None


class WindsurfStore(SessionStore):
    provider_name = "windsurf"

    _ENCRYPTION_KEY = b"safeCodeiumworldKeYsecretBalloon"
    _NONCE_SIZE = 12

    def __init__(self, windsurf_home: Path, session_dir: Path | None = None) -> None:
        self._windsurf_home = windsurf_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._windsurf_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="ws-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        return [s for s in results if s is not None]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"Windsurf session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.stem:
                return path
        return None

    def destination_path(self, session_id: str) -> Path:
        return self._active_session_root() / f"{session_id}.pb"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        if path.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file: {path}")
        if not records:
            raise ValueError("Windsurf export requires a protobuf payload")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = records[0]
        if isinstance(payload, bytes):
            path.write_bytes(payload)
        else:
            raise ValueError("Windsurf write requires bytes payload in records[0]")

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(root.glob("*.pb"))
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        from session_sdk.windsurf_pb import parse_trajectory
        for path in self._session_paths():
            # Index by cascade_id (filename stem)
            index[path.stem] = path
            # Also index by trajectory_id (inside protobuf)
            try:
                plaintext = self._decrypt(path)
                traj = parse_trajectory(plaintext)
                traj_id = str(traj.get("trajectory_id") or "")
                if traj_id:
                    index[traj_id] = path
            except Exception:
                pass
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._windsurf_home / "cascade")

    def _decrypt(self, path: Path) -> bytes:
        """Decrypt a .pb file and return plaintext protobuf bytes."""
        data = path.read_bytes()
        if len(data) < self._NONCE_SIZE + 16:
            raise ValueError(f"{path} too small ({len(data)} bytes)")
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError as exc:
            raise ImportError("cryptography package required for Windsurf session decryption") from exc
        nonce = data[:self._NONCE_SIZE]
        ciphertext = data[self._NONCE_SIZE:]
        return AESGCM(self._ENCRYPTION_KEY).decrypt(nonce, ciphertext, None)

    def _load_file(self, path: Path) -> NativeSession:
        from session_sdk.windsurf_pb import parse_trajectory
        plaintext = self._decrypt(path)
        traj = parse_trajectory(plaintext)
        session_id = str(traj.get("trajectory_id") or path.stem)
        cascade_id = str(traj.get("cascade_id") or "")
        steps = traj.get("steps") or []
        cwd = self._workspace_to_cwd(traj.get("workspace_uri")) or self._extract_cwd(steps)
        timestamp = self._extract_timestamp(steps) or ""
        return NativeSession("windsurf", session_id, cwd, timestamp, path, [{"_plaintext": plaintext, "_cascade_id": cascade_id}])

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            from session_sdk.windsurf_pb import parse_trajectory, parse_step, VARIANT_USER_INPUT, VARIANT_PLANNER_RESPONSE
            plaintext = self._decrypt(path)
            traj = parse_trajectory(plaintext)
            session_id = str(traj.get("trajectory_id") or path.stem)
            steps = traj.get("steps") or []
            cwd = self._workspace_to_cwd(traj.get("workspace_uri")) or self._extract_cwd(steps)
            timestamp = self._extract_timestamp(steps) or ""
            message_count = sum(
                1 for step_buf in steps
                if isinstance(step_buf, (bytes, bytearray))
                and parse_step(step_buf)["variant_field"] in (VARIANT_USER_INPUT, VARIANT_PLANNER_RESPONSE)
            )
            return SessionSummary("windsurf", session_id, cwd, timestamp, path, message_count)
        except (OSError, ValueError, ImportError) as exc:
            print(f"warning: skipped unreadable Windsurf session {path}: {exc}", file=sys.stderr)
            return None

    @staticmethod
    def _workspace_to_cwd(uri: str | None) -> str:
        """Convert a Windsurf workspace_uri (file:// URI) to a filesystem path.

        Windsurf stores workspace scope as a file:// URI, e.g.
        ``file:///c:/Users/win/Desktop/myproject``.  This converts it to a
        native Windows path ``C:\\Users\\win\\Desktop\\myproject``.

        Some workspace URIs point to a specific file rather than a directory
        (e.g. ``file:///c:/Users/win/Desktop/myproject/script.py``).  In that
        case we return the parent directory.
        """
        if not uri:
            return ""
        from urllib.parse import urlparse, unquote
        import os.path
        parsed = urlparse(uri)
        if parsed.scheme != "file":
            return ""
        path = unquote(parsed.path)
        # On Windows, path looks like /c:/Users/win/Desktop/myproject
        if len(path) >= 2 and path[0] == "/" and path[2] == ":":
            path = path[1:]  # strip leading / before drive letter
        # Convert forward slashes to OS-native separators
        path = path.replace("/", "\\")
        # Normalize drive letter to uppercase (file:// URIs use lowercase)
        if len(path) >= 2 and path[1] == ":" and path[0].isalpha():
            path = path[0].upper() + path[1:]
        # If the URI points to a file (has an extension), use the parent dir
        if os.path.splitext(path)[1]:
            path = os.path.dirname(path)
        return path

    @staticmethod
    def _extract_cwd(steps: list[object]) -> str:
        """Extract cwd from user_input steps that mention a real file path.

        This is a fallback used when the trajectory's TrajectoryScope
        (field 7, workspace_uri) is not available.  It collects all cwd
        candidates from PS prompts and cd commands across all user_input
        steps, then returns the most frequently occurring one.
        """
        from session_sdk.windsurf_pb import parse_step, iter_fields, VARIANT_USER_INPUT
        import re
        from collections import Counter
        candidates: list[str] = []
        for step_buf in steps:
            if not isinstance(step_buf, (bytes, bytearray)):
                continue
            step = parse_step(step_buf)
            vf = step["variant_field"]
            vdata = step["variant_data"]
            if vf == VARIANT_USER_INPUT and vdata:
                text = ""
                for sfno, swt, _off, sval in iter_fields(vdata):
                    if sfno == 2 and swt == 2 and isinstance(sval, (bytes, bytearray)):
                        text = sval.decode("utf-8", errors="replace")
                        break
                # Skip context injection / system prompt text
                if text.startswith("You are a tool-calling assistant"):
                    continue
                m = re.search(r'(?:PS )?([A-Za-z]:\\[^\s>]+)>', text)
                if m:
                    candidates.append(m.group(1))
                    continue
                m = re.search(r'cd\s+[\'"]?([^\s\'"]+)', text)
                if m and m.group(1) != "<directory>":
                    candidates.append(m.group(1))
        if not candidates:
            return ""
        # Return the most common cwd (where the bulk of work happened)
        return Counter(candidates).most_common(1)[0][0]

    @staticmethod
    def _extract_timestamp(steps: list[object]) -> str:
        """Extract ISO timestamp from the first step metadata."""
        from session_sdk.windsurf_pb import parse_step_timestamp
        from session_sdk.paths import epoch_ms_to_iso
        for step_buf in steps:
            if not isinstance(step_buf, (bytes, bytearray)):
                continue
            ts_seconds = parse_step_timestamp(step_buf)
            if ts_seconds is not None:
                return epoch_ms_to_iso(ts_seconds * 1000)
        return ""


class GrokStore(SessionStore):
    """Filesystem store for Grok Build sessions.

    Grok Build (the ``grok`` CLI) stores each session under
    ``{grok_home}/sessions/{url_encoded_cwd}/{session_id}/`` with
    ``summary.json`` holding metadata (info.id, info.cwd, timestamps,
    model id, message counts) and ``updates.jsonl`` holding the
    authoritative ACP session update stream: one envelope per line with
    ``{timestamp, method: "session/update", params: {sessionId, update}}``.
    """

    provider_name = "grok"

    def __init__(self, grok_home: Path, session_dir: Path | None = None) -> None:
        self._grok_home = grok_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._grok_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            summaries = [s for path in paths if (s := self._cached(self._safe_summary, path)) is not None]
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="grok-list") as executor:
                results = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
            summaries = [s for s in results if s is not None]
        return summaries + self._db_summaries()

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        if self._db_session_exists(session_id):
            return self._load_db_session(session_id)
        raise FileNotFoundError(f"Grok session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        if path.parent.name == self._DB_NAME:
            return self._load_db_session(path.name)
        return self._load_file(path)

    # Superagent grok-cli (npm grok-dev) keeps sessions in grok.db next to the Grok Build folders.
    # Its messages are AI SDK ModelMessage JSON, one row per message, in order.
    _DB_NAME = "grok.db"

    @property
    def _grok_db(self) -> Path:
        # grok-cli always uses ~/.grok. Only Grok Build honours GROK_HOME.
        moved = os.environ.get("GROK_HOME")
        home = Path.home() / ".grok" if moved and Path(moved) == self._grok_home else self._grok_home
        return home / self._DB_NAME

    def _db_connection(self) -> _sqlite3.Connection:
        uri = self._grok_db.resolve().as_uri() + "?mode=ro"
        connection = _sqlite3.connect(uri, uri=True)
        connection.row_factory = _sqlite3.Row
        return connection

    def _db_summaries(self) -> list[SessionSummary]:
        if not self._grok_db.is_file():
            return []
        connection = self._db_connection()
        try:
            rows = connection.execute(
                """
                SELECT s.id, s.cwd_at_start, s.created_at,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role IN ('user', 'assistant')) AS count
                FROM sessions s
                ORDER BY s.created_at
                """
            ).fetchall()
        finally:
            connection.close()
        return [
            SessionSummary(
                provider=self.provider_name,
                session_id=str(row["id"]),
                cwd=str(row["cwd_at_start"] or ""),
                timestamp=str(row["created_at"] or ""),
                path=self._grok_db / str(row["id"]),
                message_count=int(row["count"]),
            )
            for row in rows
        ]

    def _db_session_exists(self, session_id: str) -> bool:
        if not self._grok_db.is_file():
            return False
        connection = self._db_connection()
        try:
            return connection.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None
        finally:
            connection.close()

    def _load_db_session(self, session_id: str) -> NativeSession:
        connection = self._db_connection()
        try:
            session = connection.execute(
                "SELECT id, cwd_at_start, created_at FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if session is None:
                raise FileNotFoundError(f"Grok session not found: {session_id}")
            rows = connection.execute(
                "SELECT role, message_json, created_at FROM messages WHERE session_id = ? ORDER BY seq ASC", (session_id,)
            ).fetchall()
        finally:
            connection.close()
        records: list[JsonObject] = []
        for row in rows:
            message = _json_object(row["message_json"])
            records.append({**message, "created_at": str(row["created_at"] or "")})
        return NativeSession(
            provider=self.provider_name,
            session_id=str(session["id"]),
            cwd=str(session["cwd_at_start"] or ""),
            timestamp=str(session["created_at"] or ""),
            path=self._grok_db / str(session["id"]),
            records=records,
        )

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.name:
                return path
        return None

    def destination_path(self, session_id: str, cwd: str) -> Path:
        """A grok-cli session is a row in ``grok.db``. Its path is the virtual ``grok.db/<session id>``."""
        return self._grok_db / session_id

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        """Insert one session into ``grok.db``, the store grok-cli reads. ``records`` come from
        ``GrokRecordBuilder``. An existing session is replaced only when ``overwrite`` is set."""
        if path.parent.name != self._DB_NAME:
            raise ValueError(f"Grok sessions are written to {self._DB_NAME}, not {path}")
        _write_grok_session(path.parent, path.name, records, overwrite=overwrite)

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        dirs: list[Path] = []
        for group in sorted(p for p in root.iterdir() if p.is_dir()):
            if (group / "updates.jsonl").is_file() or (group / "summary.json").is_file():
                # Empty-cwd export: the session dir collapsed into the group
                # dir (no encoded-cwd group nesting).
                dirs.append(group)
                continue
            for session_dir in sorted(p for p in group.iterdir() if p.is_dir()):
                if (session_dir / "updates.jsonl").is_file() or (session_dir / "summary.json").is_file():
                    dirs.append(session_dir)
        self._path_cache = dirs
        return dirs

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            name = path.name
            if name and name not in index:
                index[name] = path
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._grok_home / "sessions")

    def _load_file(self, path: Path) -> NativeSession:
        summary = _read_grok_summary(path)
        session_id = str(summary.get("id") or path.name)
        cwd = str(summary.get("cwd") or decode_grok_cwd_dirname(path.parent.name, path.parent) or "")
        timestamp = _summary_timestamp_to_iso(summary) or ""
        records = JsonlFile(path / "updates.jsonl").read() if (path / "updates.jsonl").is_file() else []
        return NativeSession("grok", session_id, cwd, timestamp, path, records)

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            summary = _read_grok_summary(path)
            session_id = str(summary.get("id") or path.name)
            cwd = str(summary.get("cwd") or decode_grok_cwd_dirname(path.parent.name, path.parent) or "")
            timestamp = _summary_timestamp_to_iso(summary) or ""
            num_messages = summary.get("num_messages")
            message_count = int(num_messages) if isinstance(num_messages, int) else -1
            return SessionSummary("grok", session_id, cwd, timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable Grok session {path}: {exc}", file=sys.stderr)
            return None


def _json_dumps_pretty(value: object) -> str:
    if _HAS_ORJSON:
        return orjson.dumps(value, option=orjson.OPT_INDENT_2).decode("utf-8")
    return json.dumps(value, indent=2)


def _read_grok_summary(session_dir: Path) -> dict[str, object]:
    """Read and flatten a Grok summary.json into {id, cwd, title, ...}."""
    summary_path = session_dir / "summary.json"
    if not summary_path.is_file():
        return {}
    raw = _json_loads(summary_path.read_bytes())
    if not isinstance(raw, dict):
        return {}
    info = as_object(raw.get("info")) or {}
    created = raw.get("created_at")
    updated = raw.get("updated_at")
    return {
        "id": string_value(info, "id"),
        "cwd": string_value(info, "cwd"),
        "title": string_value(raw, "generated_title") or string_value(raw, "session_summary"),
        "created_at": created,
        "updated_at": updated,
        "num_messages": raw.get("num_messages"),
        "num_chat_messages": raw.get("num_chat_messages"),
        "current_model_id": string_value(raw, "current_model_id"),
        "parent_session_id": string_value(raw, "parent_session_id"),
        "agent_name": string_value(raw, "agent_name"),
    }


def _summary_timestamp_to_iso(summary: dict[str, object]) -> str:
    value = summary.get("created_at") or summary.get("updated_at")
    if isinstance(value, str) and value:
        return value
    if isinstance(value, (int, float)):
        return epoch_ms_to_iso(int(value) * 1000 if value < 10**12 else int(value))
    return ""


def _derive_grok_summary(envelopes: list[JsonObject], session_dir: Path) -> dict[str, object]:
    """Derive a minimal summary.json when the builder did not supply one."""
    session_id = session_dir.name
    cwd = decode_grok_cwd_dirname(session_dir.parent.name, session_dir.parent)
    title = ""
    model_id = ""
    count = 0
    for record in envelopes:
        if not isinstance(record, dict):
            continue
        params = as_object(record.get("params")) or {}
        sid = string_value(params, "sessionId")
        if sid:
            session_id = sid
        update = as_object(params.get("update")) or {}
        utype = string_value(update, "sessionUpdate")
        if utype in ("user_message_chunk", "agent_message_chunk", "agent_thought_chunk"):
            count += 1
        elif utype == "session_info_update":
            title = string_value(update, "title") or title
        meta = as_object(record.get("_meta")) or {}
        if not model_id:
            model_id = string_value(meta, "modelId") or string_value(meta, "model_id")
    return {
        "id": session_id,
        "cwd": cwd,
        "title": title,
        "created_at": "",
        "updated_at": "",
        "num_messages": count,
        "num_chat_messages": count,
        "current_model_id": model_id,
        "parent_session_id": "",
        "agent_name": "",
    }


class FreebuffStore(SessionStore):
    """Filesystem store for Freebuff Desktop sessions.

    Freebuff Desktop (freebuff.com, by CodebuffAI) stores each project
    under ``{home}/projects/<slug>-<project-id>/`` with a ``project.json``
    header and a SQLite database (``desktop-v2.db``) holding:

    - ``threads``: session headers (id, project_path = cwd, title, status,
      model, created_at/updated_at epoch-ms, fork_source_thread_id, ...)
    - ``messages``: one row per message (seq autoincrement, thread_id,
      role, parts_json array, ts epoch-ms)

    Message ``parts_json`` entries are kind-tagged:
    ``text`` (chat text), ``reasoning`` (thinking), ``tool``
    (tool invocation), ``changes`` (file diffs), ``ad`` (sponsored).  Only
    ``text`` parts carry the conversation; the rest are skipped by the
    text-history extractor.
    """

    provider_name = "freebuff"
    _DB_NAME = "desktop-v2.db"

    def __init__(self, freebuff_home: Path, session_dir: Path | None = None) -> None:
        self._freebuff_home = freebuff_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._freebuff_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            return [s for path in paths for s in self._cached(self._summaries_from_db, path)]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="fb-list") as executor:
            results = list(executor.map(lambda p: self._cached(self._summaries_from_db, p), paths))
        return [s for batch in results for s in batch]

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path, session_id)
        raise FileNotFoundError(f"Freebuff session not found: {session_id}")

    def load_path(self, path: Path) -> NativeSession:
        """Load ``<database>/<thread id>``, or the first thread of a bare database path."""
        if path.parent.name == self._DB_NAME:
            return self._load_file(path.parent, path.name)
        return self._load_file(path, None)

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        return None

    def destination_path(self, session_id: str, cwd: str) -> Path:
        """Deterministic destination: {projects}/<slug(cwd)>-<project-id>/desktop-v2.db.

        Freebuff Desktop resolves a project's thread database through the
        project root's ``.freebuff/project-id`` file: when present, the app
        reads ``projects/<slug>-<project-id>/desktop-v2.db`` and anything
        written anywhere else is invisible to it.  Fall back to a
        session-id suffix when the project root does not declare an id.
        """
        from session_sdk.paths import opencode_slug

        base = re.split(r"[\\/]", cwd.rstrip("\\/"))[-1] if cwd else ""
        return self._active_session_root() / f"{opencode_slug(base)}-{self._project_id(cwd or session_id)}" / self._DB_NAME

    @staticmethod
    def _project_id(root: str) -> str:
        """The project's id from its ``.freebuff/project-id`` file. Without one, an id made from the path,
        so planning the same project twice gives the same folder. ``write`` then creates the file."""
        import hashlib
        import uuid

        try:
            text = (Path(root) / ".freebuff" / "project-id").read_text(encoding="utf-8").strip()
            if text:
                return text
        except (OSError, ValueError):
            pass
        return str(uuid.UUID(bytes=hashlib.sha256(root.encode("utf-8", "replace")).digest()[:16], version=4))

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        """Write a Freebuff project DB from records.

        ``records`` is a list of message dicts (``{"seq", "role", "parts",
        "ts"}``); a leading ``{"_thread": {...}}`` record carries thread
        metadata (id, project_path, title, model, created_at, updated_at).
        """
        db_path = Path(path)
        if db_path.exists() and not overwrite:
            raise FileExistsError(f"destination exists: {db_path}")
        db_path.parent.mkdir(parents=True, exist_ok=True)

        thread: dict[str, object] = {
            "id": db_path.parent.name.rsplit("-", 1)[-1],
            "project_path": "",
            "title": "Imported session",
            "status": "open",
            "model": "",
            "created_at": 0,
            "updated_at": 0,
        }
        messages: list[JsonObject] = []
        for record in records:
            if isinstance(record, dict) and "_thread" in record:
                thread.update(as_object(record.get("_thread")) or {})
            elif isinstance(record, dict) and "role" in record:
                messages.append(record)

        conn = _freebuff_connect(db_path, create=True)
        try:
            conn.executescript(_FREEBUFF_SCHEMA)
            # When merging into an existing project db (e.g. the app's own
            # database), continue the global message sequence to avoid
            # PRIMARY KEY collisions with rows the app already wrote.
            thread_id = str(thread.get("id") or db_path.parent.name)
            # Re-writes are idempotent per thread: drop this thread's old
            # message rows before inserting fresh ones.
            try:
                conn.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
            except Exception:
                pass
            # Continue the global message sequence so rows from other
            # threads (the app's own writes) keep their ids.
            seq_offset = 0
            try:
                seq_offset = int(conn.execute("SELECT COALESCE(MAX(seq), 0) FROM messages").fetchone()[0])
            except Exception:
                seq_offset = 0
            project_path = str(thread.get("project_path") or "")
            # Preserve the app's original project row (id, root_path,
            # created_at) so imports do not move the project birthday.
            try:
                existing_project = conn.execute(
                    "SELECT created_at FROM projects WHERE id = ?", (project_path,)
                ).fetchone()
            except Exception:
                existing_project = None
            if existing_project and not thread.get("_preserve_created_at") is False:
                thread["created_at"] = existing_project[0]
                if not thread.get("_created_at_set") is False:
                    thread["_project_created_at"] = existing_project[0]
            conn.execute(
                "INSERT OR REPLACE INTO projects (id, root_path, default_branch, created_at) VALUES (?,?,?,?)",
                (project_path, project_path, "main", int(existing_project[0] if existing_project else (thread.get("created_at") or 0))),
            )
            # Keep the original thread creation time when the thread already
            # exists in the database (re-import preserves provenance).
            try:
                existing_thread = conn.execute(
                    "SELECT created_at FROM threads WHERE id = ?", (thread_id,)
                ).fetchone()
            except Exception:
                existing_thread = None
            if existing_thread:
                thread["created_at"] = existing_thread[0]
            conn.execute(
                "INSERT OR REPLACE INTO threads (id, project_id, project_path, title, status, model, created_at, updated_at, last_prompt_at, last_turn_finished_at, last_turn_outcome, attention_revision, attention_acknowledged_revision, attention_reason, attention_at, turn_alive_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    thread_id,
                    project_path,
                    project_path,
                    str(thread.get("title") or "Imported session"),
                    str(thread.get("status") or "open"),
                    str(thread.get("model") or ""),
                    int(thread.get("created_at") or 0),
                    int(thread.get("updated_at") or 0),
                    thread.get("last_prompt_at"),
                    thread.get("last_turn_finished_at"),
                    thread.get("last_turn_outcome") or "completed",
                    int(thread.get("attention_revision") or 1),
                    int(thread.get("attention_acknowledged_revision") or 1),
                    thread.get("attention_reason") or "finished",
                    thread.get("attention_at"),
                    thread.get("turn_alive_at"),
                ),
            )
            for index, message in enumerate(messages, start=1):
                conn.execute(
                    "INSERT INTO messages (seq, thread_id, role, parts_json, attachments_json, metrics_json, ts) VALUES (?,?,?,?,?,?,?)",
                    (
                        seq_offset + index,
                        thread_id,
                        str(message.get("role") or "user"),
                        _json_dumps_default(message.get("parts") or [{"kind": "text", "text": ""}]),
                        "[]",
                        "{}",
                        int(message.get("ts") or 0),
                    ),
                )
            conn.commit()
        finally:
            conn.close()

        # Freebuff finds a project's database through the .freebuff/project-id file in the project folder:
        # the database folder's name must end in that id, and project.json must name it too.
        project_path = str(thread.get("project_path") or "")
        project_id = self._project_id(project_path or str(thread_id))
        marker = Path(project_path) / ".freebuff" / "project-id"
        if project_path and Path(project_path).is_dir() and not marker.exists() and db_path.parent.name.endswith(project_id):
            marker.parent.mkdir(exist_ok=True)
            marker.write_text(project_id, encoding="utf-8")
        (db_path.parent / "project.json").write_text(
            _json_dumps_pretty({
                "version": 1,
                "projectId": project_id,
                "projectPath": project_path,
                "database": self._DB_NAME,
            }),
            encoding="utf-8",
        )

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths: list[Path] = []
        for project_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            db = project_dir / self._DB_NAME
            if db.is_file() and db.stat().st_size > 0:
                paths.append(db)
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for db_path in self._session_paths():
            try:
                conn = _freebuff_connect(db_path)
                try:
                    for row in conn.execute("SELECT id FROM threads"):
                        index[str(row[0])] = db_path
                finally:
                    conn.close()
            except Exception:
                continue
        self._id_index = index
        return index

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._freebuff_home / "projects")

    def _summaries_from_db(self, db_path: Path) -> list[SessionSummary]:
        summaries: list[SessionSummary] = []
        try:
            conn = _freebuff_connect(db_path)
            try:
                rows = conn.execute(
                    "SELECT t.id, t.project_path, t.created_at, t.updated_at, "
                    "(SELECT COUNT(*) FROM messages m WHERE m.thread_id = t.id) AS n "
                    "FROM threads t"
                ).fetchall()
            finally:
                conn.close()
        except (_sqlite3.Error, OSError) as exc:
            print(f"warning: skipped unreadable Freebuff session db {db_path}: {exc}", file=sys.stderr)
            return summaries
        for row in rows:
            ts_value = row[2] if row[2] else row[3] or 0
            timestamp = epoch_ms_to_iso(int(ts_value)) if isinstance(ts_value, (int, float)) else ""
            summaries.append(SessionSummary(
                "freebuff",
                str(row[0]),
                str(row[1] or ""),
                timestamp,
                db_path / str(row[0]),
                int(row[4] or 0),
            ))
        return summaries

    def _load_file(self, db_path: Path, session_id: str | None) -> NativeSession:
        try:
            conn = _freebuff_connect(db_path)
        except _sqlite3.Error as exc:
            raise FileNotFoundError(f"Freebuff database unreadable: {db_path}: {exc}") from exc
        try:
            if session_id is None:
                row = conn.execute("SELECT id FROM threads LIMIT 1").fetchone()
                session_id = str(row[0]) if row else db_path.parent.name
            thread = conn.execute(
                "SELECT id, project_path, title, status, model, created_at, updated_at, fork_source_thread_id "
                "FROM threads WHERE id = ?",
                (session_id,),
            ).fetchone()
            if thread is None:
                raise FileNotFoundError(f"Freebuff thread not found: {session_id}")
            messages: list[JsonObject] = []
            for msg in conn.execute(
                "SELECT seq, role, parts_json, ts FROM messages WHERE thread_id = ? ORDER BY seq",
                (session_id,),
            ):
                parts = _json_loads(msg[2]) if msg[2] else []
                messages.append({
                    "seq": msg[0],
                    "role": msg[1],
                    "parts": parts if isinstance(parts, list) else [],
                    "ts": msg[3],
                })
        finally:
            conn.close()
        ts_value = thread[5] if thread[5] else thread[6] or 0
        timestamp = epoch_ms_to_iso(int(ts_value)) if isinstance(ts_value, (int, float)) else ""
        records: list[JsonObject] = [{
            "_thread": {
                "id": thread[0],
                "project_path": thread[1] or "",
                "title": thread[2] or "",
                "status": thread[3] or "",
                "model": thread[4] or "",
                "created_at": thread[5],
                "updated_at": thread[6],
                "fork_source_thread_id": thread[7],
            }
        }]
        records.extend(messages)
        return NativeSession("freebuff", session_id, str(thread[1] or ""), timestamp, db_path, records)


_FREEBUFF_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id             TEXT PRIMARY KEY,
    root_path      TEXT NOT NULL,
    default_branch TEXT NOT NULL DEFAULT 'main',
    created_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS threads (
    id             TEXT PRIMARY KEY,
    project_id     TEXT NOT NULL,
    project_path   TEXT NOT NULL,
    title          TEXT NOT NULL DEFAULT 'New thread',
    status         TEXT NOT NULL DEFAULT 'open',
    harness_id     TEXT,
    model          TEXT,
    reasoning_effort TEXT,
    agent_mode     TEXT NOT NULL DEFAULT 'build',
    execution_mode TEXT NOT NULL DEFAULT 'local',
    branch         TEXT,
    worktree_path  TEXT,
    fork_source_thread_id TEXT,
    last_prompt_at INTEGER,
    last_turn_finished_at INTEGER,
    last_turn_outcome TEXT,
    attention_revision INTEGER NOT NULL DEFAULT 0,
    attention_acknowledged_revision INTEGER NOT NULL DEFAULT 0,
    attention_reason TEXT,
    attention_at INTEGER,
    turn_alive_at INTEGER,
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id        TEXT NOT NULL,
    request_id       TEXT,
    input_id         TEXT,
    role             TEXT NOT NULL,
    parts_json       TEXT NOT NULL DEFAULT '[]',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    metrics_json     TEXT NOT NULL DEFAULT '{}',
    ts               INTEGER NOT NULL
);
"""


def _freebuff_connect(db_path: Path, *, create: bool = False) -> _sqlite3.Connection:
    """Open a Freebuff SQLite db safely (read-only when possible).

    Freebuff Desktop may hold the database open with a WAL journal.  A
    read-only connection reads the WAL without locking; if that fails
    (e.g. exclusive locks), fall back to the SQLite Online Backup API to
    snapshot into a temp file and open the snapshot.
    """
    if create:
        return _sqlite3.connect(str(db_path), timeout=10)
    try:
        conn = _sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=5)
        conn.execute("PRAGMA query_only=ON")
        return conn
    except _sqlite3.Error:
        import tempfile
        src = _sqlite3.connect(str(db_path), timeout=10)
        try:
            tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
            tmp_name = tmp.name
            tmp.close()
            dst = _sqlite3.connect(tmp_name)
            try:
                src.backup(dst)
            finally:
                dst.close()
        finally:
            src.close()
        return _sqlite3.connect(tmp_name, timeout=10)


def _json_dumps_default(value: object) -> str:
    if _HAS_ORJSON:
        return orjson.dumps(value).decode("utf-8")
    return json.dumps(value)


class AntigravityStore(SessionStore):
    """Filesystem store for Google Antigravity conversations.

    Antigravity (the Gemini-powered coding agent) keeps three mirrored stores under
    ``{antigravity_home}``:

    - ``conversations/<uuid>.db``: the authoritative per-session SQLite file with a
      ``steps`` table of protobuf ``step_payload`` blobs. Older sessions use ``.pb``
      files instead.
    - ``conversation_summaries.db``: a global SQLite index (title, workspace_uris,
      step_count, last_modified_time) over every conversation.
    - ``brain/<uuid>/.system_generated/logs/transcript.jsonl``: a human-readable
      JSONL mirror of each step, with ``step_index``, ``source``, ``type``, ``status``,
      ``created_at``, ``content``, ``thinking``. This is the primary source we read
      because its text is plain while ``step_payload`` is a Gemini-internal protobuf.
      ``transcript_full.jsonl`` next to it has the values that this file cuts short.

    The CLI keeps the same layout in ``{antigravity_home}-cli``, which is read too.

    Listing is driven by ``conversation_summaries.db`` so sessions show up in the
    order Antigravity itself displays. ``load()`` reads the JSONL transcript when
    present. ``write()`` is experimental: it writes a new JSONL transcript plus a
    summary row, but does not synthesize the authoritative protobuf ``.db`` -
    Antigravity may list the imported session but cannot yet resume it in its UI.
    """

    provider_name = "antigravity"
    _SUMMARIES_DB = "conversation_summaries.db"

    def __init__(self, antigravity_home: Path, session_dir: Path | None = None) -> None:
        self._home = antigravity_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._home

    @property
    def _summaries_db(self) -> Path:
        return self._home / self._SUMMARIES_DB

    @property
    def _brain_root(self) -> Path:
        return self._home / "brain"

    @property
    def _homes(self) -> list[Path]:
        """The IDE's data directory, then those of the CLI and other builds next to it."""
        siblings = [self._home.with_name(f"{self._home.name}-{suffix}") for suffix in ("cli", "ide")]
        return [self._home, *(home for home in siblings if home.is_dir())]

    def _transcript_path(self, session_id: str) -> Path:
        base = self._session_dir or self._brain_root
        return self._transcript_in(base, session_id)

    @staticmethod
    def _transcript_in(brain: Path, session_id: str) -> Path:
        return brain / session_id / ".system_generated" / "logs" / "transcript.jsonl"

    def _find_path(self, session_id: str) -> Path | None:
        roots = [self._session_dir] if self._session_dir is not None else [home / "brain" for home in self._homes]
        for root in roots:
            path = self._transcript_in(root, session_id)
            if path.is_file():
                return path
        return None

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        """Conversations that have a transcript. The index also names older conversations that exist
        only as encrypted ``.pb`` files, which cannot be read, so those are left out."""
        summaries: list[SessionSummary] = []
        for home in self._homes:
            database = home / self._SUMMARIES_DB
            if database.is_file():
                summaries.extend(self._cached(self._summaries_from_db, database))
        summaries = [summary for summary in summaries if summary.path.is_file()]
        summaries.sort(key=lambda summary: summary.timestamp, reverse=True)
        return summaries

    def list_metadata(self, *, workers: int = 1) -> list[SessionSummary]:
        return self.list(workers=workers)

    def load(self, session_id: str) -> NativeSession:
        path = self._find_path(session_id)
        if path is None:
            raise FileNotFoundError(f"Antigravity transcript not found for {session_id}: {self._transcript_path(session_id)}")
        return self._load_file(path)

    def load_path(self, path: Path) -> NativeSession:
        return self._load_file(path)

    def destination_path(self, session_id: str, cwd: str) -> Path:
        return self._transcript_path(session_id)

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        """Write a transcript.jsonl and an index row in ``conversation_summaries.db``.

        ``records`` are plain Antigravity transcript rows (produced by
        ``AntigravityRecordBuilder``) with an optional leading ``{"_summary": {...}}``
        row carrying title / cwd / timestamp / step_count. The authoritative
        ``conversations/<id>.db`` is not synthesized; Antigravity's UI will list the
        imported session but resuming it is best-effort.
        """
        destination = Path(path)
        if destination.exists() and not overwrite:
            raise FileExistsError(f"Antigravity transcript already exists: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        summary: dict[str, object] = {}
        transcript_rows: list[JsonObject] = []
        for record in records:
            if isinstance(record, dict) and "_summary" in record:
                summary = as_object(record.get("_summary")) or {}
            elif isinstance(record, dict):
                transcript_rows.append(record)

        # Antigravity keeps both files. transcript.jsonl has long values cut, and ours are not cut.
        for target in (destination, destination.with_name("transcript_full.jsonl")):
            JsonlFile(target).write(transcript_rows, overwrite=True)

        self._upsert_summary(summary)

    def _upsert_summary(self, summary: dict[str, object]) -> None:
        session_id = str(summary.get("conversation_id") or "")
        if not session_id:
            return
        self._summaries_db.parent.mkdir(parents=True, exist_ok=True)
        connection = _sqlite3.connect(str(self._summaries_db))
        try:
            connection.executescript(_ANTIGRAVITY_SUMMARY_SCHEMA)
            connection.execute(
                "INSERT OR REPLACE INTO conversation_summaries "
                "(conversation_id, title, preview, step_count, last_modified_time, "
                "workspace_uris, status, source, project_id, agent_name, "
                "parent_conversation_id, nesting_depth, battle_id, winning_conversation_id, "
                "not_fully_idle, killed, last_user_input_time, last_user_input_step_index, "
                "app_data_dir, raw_summary, group_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    str(summary.get("title") or ""),
                    str(summary.get("preview") or summary.get("title") or ""),
                    int(summary.get("step_count") or 0),
                    str(summary.get("last_modified_time") or ""),
                    str(summary.get("workspace_uris") or "[]"),
                    str(summary.get("status") or "CASCADE_RUN_STATUS_IDLE"),
                    str(summary.get("source") or ""),
                    str(summary.get("project_id") or ""),
                    str(summary.get("agent_name") or ""),
                    str(summary.get("parent_conversation_id") or ""),
                    int(summary.get("nesting_depth") or 0),
                    str(summary.get("battle_id") or ""),
                    str(summary.get("winning_conversation_id") or ""),
                    bool(summary.get("not_fully_idle") or False),
                    bool(summary.get("killed") or False),
                    str(summary.get("last_user_input_time") or summary.get("last_modified_time") or ""),
                    int(summary.get("last_user_input_step_index") or -1),
                    str(summary.get("app_data_dir") or ""),
                    summary.get("raw_summary"),
                    str(summary.get("group_id") or ""),
                ),
            )
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _iso(value: object) -> str:
        """The index has ``2026-12-30 10:00:00.1234567+02:00``. Every other provider has UTC with a ``T`` and ``Z``."""
        text = str(value or "")
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return text
        return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    def _summaries_from_db(self, db_path: Path) -> list[SessionSummary]:
        from session_sdk.paths import decode_antigravity_workspace_uris

        try:
            uri = db_path.resolve().as_uri() + "?mode=ro"
            connection = _sqlite3.connect(uri, uri=True)
        except (_sqlite3.OperationalError, OSError) as exc:
            print(f"warning: cannot open Antigravity summaries db {db_path}: {exc}", file=sys.stderr)
            return []
        try:
            connection.row_factory = _sqlite3.Row
            try:
                rows = connection.execute(
                    "SELECT conversation_id, title, workspace_uris, step_count, "
                    "last_modified_time FROM conversation_summaries "
                    "ORDER BY last_modified_time DESC"
                ).fetchall()
            except _sqlite3.OperationalError:
                return []
        finally:
            connection.close()
        results: list[SessionSummary] = []
        for row in rows:
            session_id = str(row["conversation_id"] or "")
            if not session_id:
                continue
            cwd = decode_antigravity_workspace_uris(str(row["workspace_uris"] or ""))
            timestamp = self._iso(row["last_modified_time"])
            count = int(row["step_count"] or 0)
            results.append(
                SessionSummary(
                    provider=self.provider_name,
                    session_id=session_id,
                    cwd=cwd,
                    timestamp=timestamp,
                    path=self._transcript_in(self._session_dir or db_path.parent / "brain", session_id),
                    message_count=count,
                )
            )
        return results

    def _load_file(self, path: Path) -> NativeSession:
        from session_sdk.paths import decode_antigravity_workspace_uris

        session_id = path.parent.parent.parent.name  # brain/<id>/.system_generated/logs/transcript.jsonl
        # transcript.jsonl cuts long messages, arguments and outputs. The full copy is newer, so older sessions lack it.
        full = path.with_name("transcript_full.jsonl")
        records = JsonlFile(full if full.is_file() else path).read()
        home = self._home if self._session_dir is not None else path.parents[4]
        meta = self._summary_for(session_id, home / self._SUMMARIES_DB)
        if meta is not None:
            cwd = decode_antigravity_workspace_uris(str(meta.get("workspace_uris") or ""))
            timestamp = self._iso(meta.get("last_modified_time"))
        else:
            cwd = ""
            timestamp = ""
            # Fall back to the first record's created_at as timestamp.
            for record in records:
                if isinstance(record, dict) and record.get("created_at"):
                    timestamp = str(record["created_at"])
                    break
        return NativeSession(self.provider_name, session_id, cwd, timestamp, path, records)

    @staticmethod
    def _summary_for(session_id: str, database: Path) -> dict[str, object] | None:
        if not database.is_file():
            return None
        try:
            uri = database.resolve().as_uri() + "?mode=ro"
            connection = _sqlite3.connect(uri, uri=True)
        except (_sqlite3.OperationalError, OSError):
            return None
        try:
            connection.row_factory = _sqlite3.Row
            row = connection.execute(
                "SELECT conversation_id, title, workspace_uris, step_count, "
                "last_modified_time, agent_name, source FROM conversation_summaries "
                "WHERE conversation_id=?",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return {key: row[key] for key in row.keys()}


_ANTIGRAVITY_SUMMARY_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id text PRIMARY KEY,
    title text NOT NULL DEFAULT '',
    preview text NOT NULL DEFAULT '',
    step_count integer NOT NULL DEFAULT 0,
    last_modified_time datetime NOT NULL,
    workspace_uris text NOT NULL,
    status text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT '',
    project_id text NOT NULL DEFAULT '',
    agent_name text NOT NULL DEFAULT '',
    parent_conversation_id text NOT NULL DEFAULT '',
    nesting_depth integer NOT NULL DEFAULT 0,
    battle_id text NOT NULL DEFAULT '',
    winning_conversation_id text NOT NULL DEFAULT '',
    not_fully_idle numeric NOT NULL DEFAULT 0,
    killed numeric NOT NULL DEFAULT 0,
    last_user_input_time datetime NOT NULL,
    last_user_input_step_index integer NOT NULL DEFAULT -1,
    app_data_dir text NOT NULL DEFAULT '',
    raw_summary blob,
    group_id text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_conversation_summaries_last_modified_time
    ON conversation_summaries(last_modified_time);
"""


class PiDcpStore:
    def __init__(self, pi_dcp_home: Path) -> None:
        self._pi_dcp_home = pi_dcp_home

    def destination_path(self, session_id: str) -> Path:
        return self._pi_dcp_home / "sessions" / f"{session_id}.json"

    def write_default(self, session_id: str, path: Path, *, overwrite: bool = False) -> None:
        if path.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file: {path}")
        path.parent.mkdir(parents=True, exist_ok=True)
        payload: JsonObject = {
            "version": 1,
            "sessionId": session_id,
            "savedAt": 0,
            "nextCompressionId": 1,
            "turnIndex": 0,
            "compressions": [],
            "dedupedCallIds": [],
            "purgedErrorCallIds": [],
            "appliedCompressionTargets": [],
            "erroredAt": [],
            "stats": {
                "dedupPruned": 0,
                "errorInputsPurged": 0,
                "compressionsApplied": 0,
                "tokensSaved": 0,
            },
        }
        if _HAS_ORJSON:
            path.write_bytes(orjson.dumps(payload, option=orjson.OPT_INDENT_2))
        else:
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _json_object_file_ok(path: Path) -> bool:
    """Whether a file parses as a JSON object (an OpenCode export payload)."""
    try:
        return isinstance(_json_loads(path.read_bytes()), dict)
    except (OSError, ValueError, json.JSONDecodeError):
        return False


def _location_directory(info: JsonObject) -> str:
    """The cwd from the v2.5+ export shape, where it moved under ``info.location``."""
    location = info.get("location")
    if isinstance(location, dict):
        directory = location.get("directory")
        if isinstance(directory, str):
            return directory
    return ""


class OpenCodeStore(SessionStore):
    """OpenCode sessions, from its SQLite database and from export files in ``session-export/``.

    OpenCode 1.x keeps ``session``, ``message`` and ``part`` tables. 2.x keeps ``session_v2``,
    ``session_message`` and ``session_part``. Both are read as the export shape of that version.
    The database is ``opencode.db``, or ``opencode-<channel>.db`` for other release channels; the CLI
    and the desktop app share it. A database session has the virtual path ``<database>/<session id>``.
    """

    provider_name = "opencode"

    def __init__(self, data_home: Path, session_dir: Path | None = None) -> None:
        self._data_home = data_home
        self._session_dir = session_dir
        self._path_cache: list[Path] | None = None
        self._id_index: dict[str, Path] | None = None

    @property
    def root(self) -> Path:
        return self._data_home

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        summaries: list[SessionSummary] = []
        for database in self._databases():
            summaries.extend(self._cached(self._db_summaries, database))
        paths = self._session_paths()
        if workers <= 1 or len(paths) <= 1:
            files = [self._cached(self._safe_summary, path) for path in paths]
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(workers, len(paths)), thread_name_prefix="oc-list") as executor:
                files = list(executor.map(lambda p: self._cached(self._safe_summary, p), paths))
        summaries.extend(s for s in files if s is not None)
        # The same session can be in two databases, or in a database and an export of it.
        unique: dict[str, SessionSummary] = {}
        for summary in summaries:
            unique.setdefault(summary.session_id, summary)
        return list(unique.values())

    def load(self, session_id: str) -> NativeSession:
        for database in self._databases():
            session = self._load_db_session(database, session_id)
            if session is not None:
                return session
        path = self._find_path(session_id)
        if path is not None:
            return self._load_file(path)
        # The session may be in a database we did not find. Ask the official CLI for its export.
        path = self._export_via_cli(session_id)
        if path is not None:
            return self._load_file(path)
        raise FileNotFoundError(f"OpenCode session export not found: {session_id}")

    def _export_via_cli(self, session_id: str) -> Path | None:
        """Run ``opencode session export <id>`` and cache the JSON in the session dir.

        Returns None when the command is unavailable or does not know the session
        (older builds, or an id that does not exist). The output is written atomically,
        so a failed export never leaves a partial file behind.
        """
        if getattr(self, "_cli_export_failed", False):
            return None
        target = self._active_session_root() / f"{session_id}.json"
        if target.exists():
            return target
        import shutil
        import subprocess
        import tempfile

        opencode = shutil.which("opencode")
        if opencode is None:
            self._cli_export_failed = True
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, staging_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        staging = Path(staging_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                completed = subprocess.run(
                    [opencode, "session", "export", session_id],
                    stdout=handle,
                    stderr=subprocess.DEVNULL,
                )
            if completed.returncode != 0 or not _json_object_file_ok(staging):
                staging.unlink(missing_ok=True)
                self._cli_export_failed = True
                return None
            os.replace(staging, target)
            # Invalidate caches so the new file is picked up immediately.
            self._path_cache = None
            self._id_index = None
            return target
        except (OSError, ValueError):
            staging.unlink(missing_ok=True)
            self._cli_export_failed = True
            return None

    def load_path(self, path: Path) -> NativeSession:
        if path.parent.suffix == ".db":
            session = self._load_db_session(path.parent, path.name)
            if session is None:
                raise FileNotFoundError(f"OpenCode session not found: {path}")
            return session
        return self._load_file(path)

    def _databases(self) -> list[Path]:
        """OpenCode's databases. None when the caller chose an export directory of its own."""
        if self._session_dir is not None:
            return []
        override = os.environ.get("OPENCODE_DB")
        if override and override != ":memory:" and self._data_home == WindowsDefaults().opencode_data_home:
            database = self._data_home / override
            return [database] if database.is_file() else []
        return sorted(self._data_home.glob("opencode*.db"))

    # (session table, message table, part table), newest layout first. A migrated database can hold both.
    _DB_LAYOUTS = (("session_v2", "session_message", "session_part"), ("session", "message", "part"))

    @classmethod
    def _db_layouts(cls, connection: _sqlite3.Connection) -> list[tuple[str, str, str]]:
        tables = {str(row[0]) for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return [layout for layout in cls._DB_LAYOUTS if layout[0] in tables and layout[1] in tables]

    def _db_summaries(self, database: Path) -> list[SessionSummary]:
        found: dict[str, SessionSummary] = {}
        try:
            with closing(_open_readonly(database)) as connection:
                for session_table, message_table, _ in self._db_layouts(connection):
                    kind = "m.type" if message_table == "session_message" else "json_extract(m.data, '$.role')"
                    for row in connection.execute(
                        f"SELECT s.id, s.directory, s.time_created, (SELECT COUNT(*) FROM {message_table} m "
                        f"WHERE m.session_id = s.id AND {kind} IN ('user', 'assistant')) AS count "
                        f"FROM {session_table} s ORDER BY s.time_created DESC"
                    ):
                        sid = str(row["id"])
                        if sid not in found:
                            found[sid] = SessionSummary("opencode", sid, str(row["directory"] or ""), epoch_ms_to_iso(int(row["time_created"])), database / sid, int(row["count"]))
        except _sqlite3.Error as exc:
            print(f"warning: skipped unreadable OpenCode database {database}: {exc}", file=sys.stderr)
        return list(found.values())

    def _load_db_session(self, database: Path, session_id: str) -> NativeSession | None:
        try:
            with closing(_open_readonly(database)) as connection:
                for session_table, message_table, part_table in self._db_layouts(connection):
                    row = connection.execute(f"SELECT * FROM {session_table} WHERE id = ?", (session_id,)).fetchone()
                    if row is None:
                        continue
                    read = self._db_messages_v2 if message_table == "session_message" else self._db_messages_v1
                    cwd = str(row["directory"] or "")
                    export: JsonObject = {
                        "info": {
                            "id": session_id,
                            "directory": cwd,
                            "title": row["title"],
                            "version": row["version"],
                            "time": {"created": row["time_created"], "updated": row["time_updated"]},
                        },
                        "messages": read(connection, message_table, part_table, session_id),
                    }
                    return NativeSession("opencode", session_id, cwd, epoch_ms_to_iso(int(row["time_created"])), database / session_id, [export])
        except _sqlite3.Error as exc:
            print(f"warning: could not read OpenCode database {database}: {exc}", file=sys.stderr)
        return None

    @staticmethod
    def _db_messages_v1(connection: _sqlite3.Connection, message_table: str, part_table: str, session_id: str) -> list[JsonObject]:
        parts: dict[str, list[JsonObject]] = {}
        for row in connection.execute(f"SELECT id, message_id, data FROM {part_table} WHERE session_id = ? ORDER BY message_id, id", (session_id,)):
            parts.setdefault(str(row["message_id"]), []).append({**_json_object(row["data"]), "id": str(row["id"])})
        return [
            {"info": {**_json_object(row["data"]), "id": str(row["id"]), "sessionID": session_id}, "parts": parts.get(str(row["id"]), [])}
            for row in connection.execute(f"SELECT id, data FROM {message_table} WHERE session_id = ? ORDER BY time_created, id", (session_id,))
        ]

    @staticmethod
    def _db_messages_v2(connection: _sqlite3.Connection, message_table: str, part_table: str, session_id: str) -> list[JsonObject]:
        parts: dict[str, list[JsonObject]] = {}
        # session_part came later than session_message. Before it, content was stored in the message.
        if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (part_table,)).fetchone():
            for row in connection.execute(
                f"SELECT message_id, type, data FROM {part_table} WHERE session_id = ? ORDER BY message_id, ordinal", (session_id,)
            ):
                parts.setdefault(str(row["message_id"]), []).append({**_json_object(row["data"]), "type": str(row["type"])})
        messages: list[JsonObject] = []
        for row in connection.execute(f"SELECT id, type, data FROM {message_table} WHERE session_id = ? ORDER BY seq", (session_id,)):
            message: JsonObject = {**_json_object(row["data"]), "id": str(row["id"]), "type": str(row["type"])}
            stored = parts.get(str(row["id"]))
            if stored:
                message["content"] = [*stored, *(as_list(message.get("content")) or [])]
            messages.append(message)
        return messages

    def _find_path(self, session_id: str) -> Path | None:
        index = self._id_index_cache()
        if session_id in index:
            return index[session_id]
        for path in self._session_paths():
            if session_id in path.name:
                return path
        return None

    def destination_path(self, session_id: str) -> Path:
        return self._active_session_root() / f"{session_id}.json"

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        if path.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file: {path}")
        if not records:
            raise ValueError("OpenCode export requires a JSON payload")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(records[0], indent=2), encoding="utf-8")

    def _session_paths(self) -> list[Path]:
        if self._path_cache is not None:
            return self._path_cache
        root = self._active_session_root()
        if not root.exists():
            self._path_cache = []
            return []
        paths = sorted(root.rglob("*.json"))
        self._path_cache = paths
        return paths

    def _id_index_cache(self) -> dict[str, Path]:
        if self._id_index is not None:
            return self._id_index
        index: dict[str, Path] = {}
        for path in self._session_paths():
            index[path.stem] = path
        self._id_index = index
        return index

    def _load_file(self, path: Path) -> NativeSession:
        value = _json_loads(path.read_bytes())
        export = as_object(value)
        if export is None:
            raise ValueError(f"{path} is not a JSON object")
        info = as_object(export.get("info")) or {}
        session_id = string_value(info, "id") or path.stem
        cwd = string_value(info, "directory") or _location_directory(info)
        time = as_object(info.get("time")) or {}
        created = time.get("created")
        timestamp = epoch_ms_to_iso(created) if isinstance(created, int) else ""
        return NativeSession("opencode", session_id, cwd, timestamp, path, [export])

    def _safe_load_file(self, path: Path) -> NativeSession | None:
        try:
            return self._load_file(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable OpenCode session export {path}: {exc}", file=sys.stderr)
            return None

    def _safe_summary(self, path: Path) -> SessionSummary | None:
        try:
            value = _json_loads(path.read_bytes())
            export = as_object(value)
            if export is None:
                return None
            info = as_object(export.get("info")) or {}
            session_id = string_value(info, "id") or path.stem
            cwd = string_value(info, "directory") or _location_directory(info)
            time = as_object(info.get("time")) or {}
            created = time.get("created")
            timestamp = epoch_ms_to_iso(created) if isinstance(created, int) else ""
            messages = export.get("messages")
            message_count = len(messages) if isinstance(messages, list) else 0
            return SessionSummary("opencode", session_id, cwd, timestamp, path, message_count)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"warning: skipped unreadable OpenCode session export {path}: {exc}", file=sys.stderr)
            return None

    def _active_session_root(self) -> Path:
        return self._session_dir or (self._data_home / "session-export")

    @staticmethod
    def _message_count(records: list[JsonObject]) -> int:
        if not records:
            return 0
        export = records[0]
        messages = export.get("messages")
        if isinstance(messages, list):
            return len(messages)
        return 0


# Model defaults for each T3 provider driver. The instance id of a built-in driver is the driver
# name (T3 Code packages/contracts/src/providerInstance.ts, defaultInstanceIdForDriver), and the
# model is DEFAULT_MODEL_BY_PROVIDER (packages/contracts/src/model.ts). Keep in sync with T3.
T3_PROVIDER_DRIVERS: dict[str, str] = {
    "codex": "gpt-6.3-astra",
    "claudeAgent": "claude-opus-5-6",
    "opencode": "openai/gpt-5",
    "pi": "default",
    "grok": "grok-build",
}

# Marks legacy databases created by unisessions, in the SQLite header. T3 ignores it.
_T3_UNISESSIONS_APPLICATION_ID = 0x554E4953
_T3_LEGACY_TEMPLATE = Path(__file__).resolve().parent / "data" / "t3_state_v1.sql"


class T3WriteError(RuntimeError):
    """A T3 write was refused: the target is unsafe or not a unisessions database."""


def _live_userdata() -> Path:
    """The live T3 data directory. Writes must never target it."""
    env = os.environ.get("T3CODE_HOME")
    base = Path(env).expanduser() if env else Path.home() / ".t3"
    return base / "userdata"


def _record_object(record: JsonObject, key: str) -> JsonObject:
    return _as_object(record.get(key), key)


def _as_object(value: object, label: str) -> JsonObject:
    if not isinstance(value, dict):
        raise T3WriteError(f"T3 record field '{label}' must be an object")
    return value


def _record_list(record: JsonObject, key: str) -> list[object]:
    value = record.get(key)
    if not isinstance(value, list):
        raise T3WriteError(f"T3 record field '{key}' must be a list")
    return value


def _record_text(record: JsonObject, key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str):
        raise T3WriteError(f"T3 record field '{key}' must be text")
    return value


@dataclass(frozen=True, slots=True)
class _T3Thread:
    thread_id: str
    database: Path
    cwd: str
    created_at: str
    instance_id: str
    model: str
    message_count: int
    v2: bool


class T3Store(SessionStore):
    """Read-only store for T3 Code (t3.codes) threads.

    T3 keeps its data under ``<T3 home>/userdata``. Two SQLite databases can exist:

    - ``statev2.sqlite`` (current): threads and messages are projected into
      ``orchestration_v2_projection_threads`` and ``orchestration_v2_projection_messages``.
      The full object of each row is in ``payload_json``.
    - ``state.sqlite`` (legacy V1): plain ``projection_threads`` and
      ``projection_thread_messages`` tables.

    A thread comes from ``statev2.sqlite`` when that database has it, otherwise from
    ``state.sqlite``. Both databases are opened read-only. T3 keeps the live database
    open while the app runs, so this store never writes to it.

    Each thread gets the virtual path ``<database>/<thread id>``. The file itself holds
    many threads, and the search index keys sessions by path.
    """

    provider_name = "t3"
    _V2_DB = "statev2.sqlite"
    _V1_DB = "state.sqlite"

    def __init__(self, t3_home: Path) -> None:
        self._userdata = Path(t3_home) / "userdata"

    @property
    def root(self) -> Path:
        return self._userdata

    def list(self, *, workers: int = 1) -> list[SessionSummary]:
        return [
            SessionSummary(
                provider=self.provider_name,
                session_id=thread.thread_id,
                cwd=thread.cwd,
                timestamp=thread.created_at,
                path=self._virtual_path(thread),
                message_count=thread.message_count,
            )
            for thread in self._catalog().values()
        ]

    def load(self, session_id: str) -> NativeSession:
        thread = self._catalog().get(session_id)
        if thread is None:
            raise FileNotFoundError(f"T3 thread not found: {session_id}")
        return self._load_thread(thread)

    def load_path(self, path: Path) -> NativeSession:
        database, thread_id = Path(path).parent, Path(path).name
        for thread in self._threads_in(database):
            if thread.thread_id == thread_id:
                return self._load_thread(thread)
        raise FileNotFoundError(f"T3 thread not found: {path}")

    def _databases(self) -> list[Path]:
        """Databases in preference order: the current V2 file, then the legacy V1 file."""
        return [path for path in (self._userdata / self._V2_DB, self._userdata / self._V1_DB) if path.is_file()]

    def _catalog(self) -> dict[str, _T3Thread]:
        catalog: dict[str, _T3Thread] = {}
        for database in self._databases():
            for thread in self._threads_in(database):
                catalog.setdefault(thread.thread_id, thread)
        return catalog

    @staticmethod
    def _virtual_path(thread: _T3Thread) -> Path:
        return thread.database / thread.thread_id

    @staticmethod
    def _connect(database: Path) -> _sqlite3.Connection:
        # mode=ro: the database is never written, even by accident.
        uri = database.resolve().as_uri() + "?mode=ro"
        connection = _sqlite3.connect(uri, uri=True)
        connection.row_factory = _sqlite3.Row
        return connection

    @staticmethod
    def _has_table(connection: _sqlite3.Connection, name: str) -> bool:
        return connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None

    def _threads_in(self, database: Path) -> list[_T3Thread]:
        connection = self._connect(database)
        try:
            if self._has_table(connection, "orchestration_v2_projection_threads"):
                return self._v2_threads(connection, database)
            return self._v1_threads(connection, database)
        finally:
            connection.close()

    def _v2_threads(self, connection: _sqlite3.Connection, database: Path) -> list[_T3Thread]:
        roots = self._workspace_roots(connection)
        counts = {
            str(row["thread_id"]): int(row["count"])
            for row in connection.execute(
                "SELECT thread_id, COUNT(*) AS count FROM orchestration_v2_projection_messages WHERE role IN ('user', 'assistant') GROUP BY thread_id"
            )
        }
        threads: list[_T3Thread] = []
        for row in connection.execute("SELECT thread_id, project_id, created_at, payload_json FROM orchestration_v2_projection_threads WHERE deleted_at IS NULL"):
            payload = _json_object(row["payload_json"])
            selection = _json_object_value(payload, "modelSelection")
            worktree = payload.get("worktreePath")
            cwd = worktree if isinstance(worktree, str) and worktree else roots.get(str(row["project_id"]), "")
            threads.append(
                _T3Thread(
                    thread_id=str(row["thread_id"]),
                    database=database,
                    cwd=cwd,
                    created_at=str(payload.get("createdAt") or row["created_at"]),
                    instance_id=_string_field(selection, "instanceId"),
                    model=_string_field(selection, "model"),
                    message_count=counts.get(str(row["thread_id"]), 0),
                    v2=True,
                )
            )
        return threads

    def _v1_threads(self, connection: _sqlite3.Connection, database: Path) -> list[_T3Thread]:
        roots = self._workspace_roots(connection)
        counts = {
            str(row["thread_id"]): int(row["count"])
            for row in connection.execute(
                "SELECT thread_id, COUNT(*) AS count FROM projection_thread_messages WHERE role IN ('user', 'assistant') GROUP BY thread_id"
            )
        }
        threads: list[_T3Thread] = []
        for row in connection.execute("SELECT * FROM projection_threads WHERE deleted_at IS NULL"):
            keys = row.keys()
            selection = _json_object(row["model_selection_json"]) if "model_selection_json" in keys else {}
            worktree = row["worktree_path"]
            cwd = worktree if isinstance(worktree, str) and worktree else roots.get(str(row["project_id"]), "")
            threads.append(
                _T3Thread(
                    thread_id=str(row["thread_id"]),
                    database=database,
                    cwd=cwd,
                    created_at=str(row["created_at"]),
                    instance_id=_string_field(selection, "instanceId") or _string_field(selection, "provider"),
                    model=_string_field(selection, "model") or str(row["model"] or ""),
                    message_count=counts.get(str(row["thread_id"]), 0),
                    v2=False,
                )
            )
        return threads

    def _workspace_roots(self, connection: _sqlite3.Connection) -> dict[str, str]:
        if not self._has_table(connection, "projection_projects"):
            return {}
        return {str(row["project_id"]): str(row["workspace_root"]) for row in connection.execute("SELECT project_id, workspace_root FROM projection_projects")}

    def _load_thread(self, thread: _T3Thread) -> NativeSession:
        connection = self._connect(thread.database)
        try:
            records = self._v2_records(connection, thread) if thread.v2 else self._v1_records(connection, thread)
        finally:
            connection.close()
        return NativeSession(
            provider=self.provider_name,
            session_id=thread.thread_id,
            cwd=thread.cwd,
            timestamp=thread.created_at,
            path=self._virtual_path(thread),
            records=records,
        )

    @classmethod
    def _v2_records(cls, connection: _sqlite3.Connection, thread: _T3Thread) -> list[JsonObject]:
        rows = connection.execute(
            "SELECT payload_json FROM orchestration_v2_projection_messages WHERE thread_id = ? ORDER BY created_at ASC, message_id ASC",
            (thread.thread_id,),
        )
        records: list[JsonObject] = []
        for row in rows:
            payload = _json_object(row["payload_json"])
            records.append(_t3_record(payload.get("role"), payload.get("text"), payload.get("createdAt"), thread))
        if cls._has_table(connection, "orchestration_v2_projection_turn_items"):
            items = connection.execute(
                "SELECT payload_json FROM orchestration_v2_projection_turn_items WHERE thread_id = ? ORDER BY ordinal ASC, turn_item_id ASC",
                (thread.thread_id,),
            )
            records.extend(record for row in items if (record := _t3_item_record(_json_object(row["payload_json"]), thread)) is not None)
            # Messages and items are separate tables. Items come first on a tie, since a turn's work precedes its answer.
            records.sort(key=lambda record: (str(record["created_at"]), record["role"] != "user", record["role"] == "assistant"))
        return records

    @staticmethod
    def _v1_records(connection: _sqlite3.Connection, thread: _T3Thread) -> list[JsonObject]:
        rows = connection.execute(
            "SELECT role, text, created_at FROM projection_thread_messages WHERE thread_id = ? AND role IN ('user', 'assistant') ORDER BY created_at ASC, message_id ASC",
            (thread.thread_id,),
        )
        return [_t3_record(row["role"], row["text"], row["created_at"], thread) for row in rows]

    @property
    def legacy_database(self) -> Path:
        """``state.sqlite``. Writes go here. T3 imports it when it creates ``statev2.sqlite``."""
        return self._userdata / self._V1_DB

    def thread_exists(self, database: Path, thread_id: str) -> bool:
        return self.thread_message_count(database, thread_id) is not None

    def thread_message_count(self, database: Path, thread_id: str) -> int | None:
        """Messages stored for a legacy thread, or None when the database or thread is missing."""
        if not database.is_file():
            return None
        connection = self._connect(database)
        try:
            if not self._has_table(connection, "projection_threads"):
                return None
            found = connection.execute("SELECT 1 FROM projection_threads WHERE thread_id = ?", (thread_id,)).fetchone()
            if found is None:
                return None
            row = connection.execute("SELECT COUNT(*) AS count FROM projection_thread_messages WHERE thread_id = ?", (thread_id,)).fetchone()
            return int(row["count"])
        finally:
            connection.close()

    def write(self, path: Path, records: list[JsonObject], *, overwrite: bool = False) -> None:
        """EXPERIMENTAL. Write thread bundles (see ``T3RecordBuilder``) into a legacy V1 database.

        T3 only imports legacy threads when it creates ``statev2.sqlite``, so the target home
        must not have one yet. A new database is built in a staging file and moved into place,
        so a failed write never leaves a partial ``state.sqlite``. An existing database must
        have been created by unisessions (checked through ``application_id``).
        """
        self._check_write_target(path)
        if path.exists():
            self._append(path, records, overwrite=overwrite)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        staging = path.with_name(f"{path.name}.unisessions-tmp")
        staging.unlink(missing_ok=True)
        try:
            connection = _sqlite3.connect(staging)
            try:
                connection.executescript(_T3_LEGACY_TEMPLATE.read_text(encoding="utf-8"))
                connection.execute(f"PRAGMA application_id = {_T3_UNISESSIONS_APPLICATION_ID}")
                with connection:
                    for record in records:
                        self._write_thread(connection, record, overwrite=False)
            finally:
                connection.close()
            os.replace(staging, path)
        except BaseException:
            staging.unlink(missing_ok=True)
            raise

    def _append(self, path: Path, records: list[JsonObject], *, overwrite: bool) -> None:
        connection = _sqlite3.connect(path)
        try:
            marker = int(connection.execute("PRAGMA application_id").fetchone()[0])
            if marker != _T3_UNISESSIONS_APPLICATION_ID:
                raise T3WriteError(f"{path} was not created by unisessions. Refusing to modify it.")
            with connection:
                for record in records:
                    self._write_thread(connection, record, overwrite=overwrite)
        finally:
            connection.close()

    def _write_thread(self, connection: _sqlite3.Connection, record: JsonObject, *, overwrite: bool) -> None:
        thread = _record_object(record, "thread")
        project = _record_object(record, "project")
        messages = _record_list(record, "messages")
        thread_id = _record_text(thread, "thread_id")
        if self.thread_exists_in(connection, thread_id):
            if not overwrite:
                raise FileExistsError(f"T3 thread already exists in the target database: {thread_id}")
            connection.execute("DELETE FROM projection_thread_messages WHERE thread_id = ?", (thread_id,))
            connection.execute("DELETE FROM projection_threads WHERE thread_id = ?", (thread_id,))
        connection.execute(
            "INSERT OR IGNORE INTO projection_projects (project_id, title, workspace_root, scripts_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                _record_text(project, "project_id"),
                _record_text(project, "title"),
                _record_text(project, "workspace_root"),
                "[]",
                _record_text(project, "created_at"),
                _record_text(project, "updated_at"),
            ),
        )
        connection.execute(
            """
            INSERT INTO projection_threads (
                thread_id, project_id, title, branch, worktree_path, created_at, updated_at,
                runtime_mode, interaction_mode, model_selection_json
            ) VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)
            """,
            (
                thread_id,
                _record_text(thread, "project_id"),
                _record_text(thread, "title"),
                _record_text(thread, "created_at"),
                _record_text(thread, "updated_at"),
                _record_text(thread, "runtime_mode"),
                _record_text(thread, "interaction_mode"),
                _record_text(thread, "model_selection_json"),
            ),
        )
        rows = [
            (
                _record_text(message, "message_id"),
                thread_id,
                _record_text(message, "role"),
                _record_text(message, "text"),
                _record_text(message, "created_at"),
                _record_text(message, "created_at"),
            )
            for message in (_as_object(item, "message") for item in messages)
        ]
        connection.executemany(
            """
            INSERT INTO projection_thread_messages (
                message_id, thread_id, turn_id, role, text, is_streaming, created_at, updated_at, attachments_json, context_json
            ) VALUES (?, ?, NULL, ?, ?, 0, ?, ?, '[]', NULL)
            """,
            rows,
        )

    @staticmethod
    def thread_exists_in(connection: _sqlite3.Connection, thread_id: str) -> bool:
        return connection.execute("SELECT 1 FROM projection_threads WHERE thread_id = ?", (thread_id,)).fetchone() is not None

    def _check_write_target(self, path: Path) -> None:
        if path.name != self._V1_DB:
            raise T3WriteError(f"T3 writes go to {self._V1_DB}, not {path.name}.")
        userdata = path.parent
        if (userdata / self._V2_DB).exists():
            raise T3WriteError(
                f"{userdata} already has {self._V2_DB}. T3 imports legacy threads only when it creates that file, "
                "so write to a new, empty T3 home."
            )
        if userdata.resolve() == _live_userdata().resolve():
            raise T3WriteError(
                f"{userdata} is the live T3 Code data directory. Writes must target a new, empty T3 home (--t3-home)."
            )


def _json_object(value: object) -> JsonObject:
    """Parse a JSON object column. NULL, bad JSON, and non-object values become an empty dict."""
    if not isinstance(value, (str, bytes)):
        return {}
    try:
        parsed = _json_loads(value)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_object_value(payload: JsonObject, key: str) -> JsonObject:
    value = payload.get(key)
    return value if isinstance(value, dict) else {}


def _string_field(payload: JsonObject, key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _t3_record(role: object, text: object, created_at: object, thread: _T3Thread) -> JsonObject:
    return {
        "role": role if isinstance(role, str) else "",
        "text": text if isinstance(text, str) else "",
        "created_at": created_at if isinstance(created_at, str) else thread.created_at,
        "instance_id": thread.instance_id,
        "model": thread.model,
    }


def _t3_item_record(item: JsonObject, thread: _T3Thread) -> JsonObject | None:
    """A reasoning or tool item of a turn (T3 Code packages/contracts/src/orchestrationV2.ts,
    turnItemSchema). Other items, such as approvals and checkpoints, return None."""
    kind = item.get("type")
    at = item.get("startedAt") or item.get("completedAt") or item.get("updatedAt")
    if kind == "reasoning":
        return _t3_record("reasoning", item.get("text"), at, thread)
    output = item.get("output")
    arguments: JsonObject
    if kind == "command_execution":
        name, arguments = "bash", {"command": item.get("input") or ""}
    elif kind == "dynamic_tool":
        name = item.get("toolName") or "tool"
        value = item.get("input")
        arguments = value if isinstance(value, dict) else {"input": value}
    elif kind == "file_change":
        name = "edit"
        keys = {"fileName": "path", "operation": "operation", "oldStr": "old_string", "newStr": "new_string", "diffStr": "diff", "changes": "changes"}
        arguments = {target: item[key] for key, target in keys.items() if item.get(key) is not None}
    elif kind in ("file_search", "web_search"):
        name = str(kind)
        arguments = {key: item[key] for key in ("pattern", "patterns") if item.get(key) is not None}
        output = item.get("results")
    else:
        return None
    if output is not None and not isinstance(output, str):
        output = json.dumps(output, ensure_ascii=False)
    exit_code = item.get("exitCode")
    failed = item.get("status") == "failed" or item.get("outputIndicatesFailure") is True or (isinstance(exit_code, int) and exit_code != 0)
    return {**_t3_record("tool", "", at, thread), "call_id": item.get("id"), "name": name, "arguments": arguments, "output": output, "is_error": failed}


# grok-cli schema (superagent-ai/grok-cli src/storage/migrations.ts, user_version 3).
_GROK_CLI_SCHEMA = Path(__file__).resolve().parent / "data" / "grok_cli.sql"
_GROK_CLI_USER_VERSION = 3


def destination_exists(path: Path) -> bool:
    """Whether a conversion destination already holds its session. Grok sessions are rows, so their
    virtual ``grok.db/<id>`` path never exists as a file. Everything else is a plain path check."""
    if path.parent.name == GrokStore._DB_NAME:
        return grok_db_has_session(path.parent, path.name)
    return path.exists()


def grok_db_has_session(database: Path, session_id: str) -> bool:
    if not database.is_file():
        return False
    connection = _sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return connection.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None
    finally:
        connection.close()


def grok_db_message_count(database: Path, session_id: str) -> int:
    """Rows in ``messages`` for one session, or -1 when the database or the session is missing."""
    if not database.is_file():
        return -1
    connection = _sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = connection.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()
        return int(row[0]) if row is not None else -1
    finally:
        connection.close()


def _write_grok_session(database: Path, session_id: str, records: list[JsonObject], *, overwrite: bool) -> None:
    if not records or "_session" not in records[0]:
        raise ValueError("grok session records must start with a _session header")
    header = as_object(records[0].get("_session")) or {}
    created_default = string_value(header, "created_at") or _grok_now()
    database.parent.mkdir(parents=True, exist_ok=True)
    connection = _sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(_GROK_CLI_SCHEMA.read_text(encoding="utf-8"))
        if connection.execute("PRAGMA user_version").fetchone()[0] == 0:
            connection.execute(f"PRAGMA user_version = {_GROK_CLI_USER_VERSION}")
        with connection:
            if connection.execute("SELECT 1 FROM sessions WHERE id = ?", (session_id,)).fetchone() is not None:
                if not overwrite:
                    raise FileExistsError(f"grok session already exists: {session_id}")
                connection.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            cwd = string_value(header, "cwd") or ""
            workspace_id = _ensure_grok_workspace(connection, cwd)
            connection.execute(
                """
                INSERT INTO sessions (
                    id, workspace_id, title, recap_text, recap_model, recap_updated_at, model, mode, cwd_at_start, cwd_last, status, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, NULL, NULL, ?, 'agent', ?, ?, 'active', ?, ?)
                """,
                (
                    session_id,
                    workspace_id,
                    string_value(header, "title") or "Imported session",
                    string_value(header, "model") or "grok-4.6",
                    cwd,
                    cwd,
                    created_default,
                    created_default,
                ),
            )
            last_created = created_default
            for seq, record in enumerate(records[1:], start=1):
                role = string_value(record, "role") or ""
                created = string_value(record, "created_at") or created_default
                last_created = created
                message = {key: value for key, value in record.items() if key != "created_at"}
                connection.execute(
                    "INSERT INTO messages (session_id, seq, role, message_json, created_at) VALUES (?, ?, ?, ?, ?)",
                    (session_id, seq, role, json.dumps(message, ensure_ascii=False), created),
                )
                content = as_list(record.get("content")) or []
                if role == "assistant":
                    for part in content:
                        call = as_object(part) or {}
                        if call.get("type") != "tool-call":
                            continue
                        connection.execute(
                            """
                            INSERT OR IGNORE INTO tool_calls (
                                session_id, message_seq, tool_call_id, tool_name, args_json, status, started_at, completed_at
                            ) VALUES (?, ?, ?, ?, ?, 'completed', ?, ?)
                            """,
                            (
                                session_id,
                                seq,
                                string_value(call, "toolCallId") or "",
                                string_value(call, "toolName") or "",
                                json.dumps(call.get("input") or {}, ensure_ascii=False),
                                created,
                                created,
                            ),
                        )
                if role == "tool":
                    for part in content:
                        result = as_object(part) or {}
                        if result.get("type") != "tool-result":
                            continue
                        call_id = string_value(result, "toolCallId") or ""
                        row = connection.execute(
                            "SELECT id FROM tool_calls WHERE session_id = ? AND tool_call_id = ?", (session_id, call_id)
                        ).fetchone()
                        if row is None:
                            connection.execute(
                                """
                                INSERT INTO tool_calls (
                                    session_id, message_seq, tool_call_id, tool_name, args_json, status, started_at, completed_at
                                ) VALUES (?, ?, ?, ?, '{}', 'completed', ?, ?)
                                """,
                                (session_id, seq, call_id, string_value(result, "toolName") or "", created, created),
                            )
                            row = connection.execute(
                                "SELECT id FROM tool_calls WHERE session_id = ? AND tool_call_id = ?", (session_id, call_id)
                            ).fetchone()
                        output = as_object(result.get("output")) or {}
                        value = as_object(output.get("value"))
                        extracted = value if value is not None else output
                        success = extracted.get("success") is not False
                        connection.execute(
                            "INSERT INTO tool_results (tool_call_row_id, output_kind, output_json, success, created_at) VALUES (?, ?, ?, ?, ?)",
                            (
                                row[0],
                                string_value(output, "type") or "json",
                                json.dumps(extracted, ensure_ascii=False),
                                1 if success else 0,
                                created,
                            ),
                        )
            connection.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (last_created, session_id))
    finally:
        connection.close()


def _ensure_grok_workspace(connection: _sqlite3.Connection, cwd: str) -> str:
    """The workspace row grok-cli uses: scope is the git root (or the directory), id is a SHA-1 prefix of the scope."""
    canonical = os.path.realpath(cwd or str(Path.home()))
    git_root = _grok_git_root(canonical)
    scope = git_root or canonical
    display = os.path.basename(scope.rstrip("\\/")) or "workspace"
    connection.execute(
        """
        INSERT INTO workspaces (id, scope_key, canonical_path, git_root, display_name, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(scope_key) DO UPDATE SET
            canonical_path = excluded.canonical_path,
            git_root = excluded.git_root,
            display_name = excluded.display_name,
            last_seen_at = excluded.last_seen_at
        """,
        (hashlib.sha1(scope.encode("utf-8")).hexdigest()[:16], scope, canonical, git_root, display, _grok_now()),
    )
    row = connection.execute("SELECT id FROM workspaces WHERE scope_key = ?", (scope,)).fetchone()
    return str(row[0])


def _grok_git_root(path: str) -> str | None:
    current = Path(path)
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return str(candidate)
    return None


def _grok_now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
