from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import IO, Iterator, cast

from session_sdk.json_types import JsonObject

try:
    import orjson

    _HAS_ORJSON = True
except ImportError:
    _HAS_ORJSON = False


def _loads(data: bytes | str) -> object:
    if _HAS_ORJSON:
        try:
            return orjson.loads(data)
        except orjson.JSONDecodeError:
            # orjson refuses a lone UTF-16 surrogate escape (half an emoji, which
            # some agents write when they cut text mid-character). One such line
            # used to make a whole session unreadable. The standard parser takes it.
            pass
    # Decode here: json.loads guesses UTF-16 or UTF-32 for bytes with NULs, which a crash can leave behind.
    text = data.decode("utf-8", "replace") if isinstance(data, bytes) else data
    return _without_lone_surrogates(json.loads(text))


def _without_lone_surrogates(value: object) -> object:
    """Replace unpaired surrogates with U+FFFD so the text encodes as UTF-8
    again (SQLite, orjson.dumps, and file writes all refuse them)."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
            return value
        except UnicodeEncodeError:
            return value.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    if isinstance(value, dict):
        return {_without_lone_surrogates(k): _without_lone_surrogates(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_lone_surrogates(item) for item in value]
    return value


def _dumps(obj: JsonObject) -> bytes:
    if _HAS_ORJSON:
        return orjson.dumps(obj)
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def open_jsonl(path: Path) -> IO[bytes]:
    """Open a session file for reading lines. A ``.zst`` file (Codex compresses older sessions) is
    decompressed on the fly."""
    if path.suffix != ".zst":
        return path.open("rb", buffering=1 << 20)
    import io

    import zstandard

    raw = path.open("rb")
    reader = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True, closefd=True)
    return cast("IO[bytes]", io.BufferedReader(cast("io.RawIOBase", reader), buffer_size=1 << 20))


_TYPE_KEY = b'"type":"'


def record_type(line: bytes) -> str | None:
    """The top-level ``type`` of one JSON line, without parsing the line when its place is certain.

    Quotes inside JSON strings are escaped, so ``"type":"`` in the raw bytes is always a real key. It
    is a top-level key when only one ``{`` comes before it, or when only the closing ``}`` comes after
    it. Any other line is parsed. Listing reads gigabytes, and parsing is most of that time.
    """
    first = line.find(_TYPE_KEY)
    if first > 0:
        start = None
        if first == 1 or line.count(b"{", 0, first) == 1:
            start = first + len(_TYPE_KEY)
        else:
            last = line.rfind(_TYPE_KEY)
            if line.find(b"{", last) < 0 and line.count(b"}", last) == 1:
                start = last + len(_TYPE_KEY)
        if start is not None:
            end = line.find(b'"', start)
            if end == -1:
                return None
            if line.find(b"\\", start, end) == -1:
                return line[start:end].decode("utf-8", "replace")
    elif b'"type"' not in line:
        return None
    try:
        value = _loads(line)
    except ValueError:
        return None
    kind = value.get("type") if isinstance(value, dict) else None
    return kind if isinstance(kind, str) else None


def lines_between(path: Path, start: int, end: int | None) -> Iterator[bytes]:
    """The lines from byte ``start`` up to ``end``, or to EOF. Offsets count decompressed bytes."""
    with open_jsonl(path) as handle:
        if handle.seekable():
            handle.seek(start)
        else:
            # A streaming zstd reader can only move forward.
            remaining = start
            while remaining > 0:
                chunk = handle.read(min(remaining, 1 << 20))
                if not chunk:
                    return
                remaining -= len(chunk)
        for line in handle:
            start += len(line)
            if end is not None and start > end:
                return
            yield line


def count_records(path: Path, kind: str, start: int = 0, end: int | None = None) -> int:
    """How many lines of a JSONL file are records with this top-level ``type``."""
    canonical = b'{"type":"' + kind.encode("utf-8") + b'"'
    count = 0
    for line in lines_between(path, start, end):
        if line.startswith(b'{"type":"'):
            count += line.startswith(canonical)
        elif not line.isspace() and record_type(line.strip()) == kind:
            count += 1
    return count


class JsonlFile:
    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def read(self) -> list[JsonObject]:
        records: list[JsonObject] = []
        with open_jsonl(self._path) as handle:
            for line_number, line in enumerate(handle, start=1):
                stripped = line.strip(b"\x00 \t\r\n")  # a crash can leave NULs before a good record
                if not stripped:
                    continue
                try:
                    value = _loads(stripped)
                except (ValueError, json.JSONDecodeError) as exc:
                    # Skip corrupted lines (e.g. backslash-prefixed lines from Codex bugs)
                    print(f"warning: skipped unparseable line {self._path}:{line_number}: {exc}", file=sys.stderr)
                    continue
                if not isinstance(value, dict):
                    print(f"warning: skipped line that is not a JSON object {self._path}:{line_number}", file=sys.stderr)
                    continue
                records.append(value)
        return records

    def write(self, records: list[JsonObject], *, overwrite: bool = False) -> None:
        if self._path.exists() and not overwrite:
            raise FileExistsError(f"Refusing to overwrite existing file: {self._path}")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self._path.with_suffix(self._path.suffix + ".tmp")
        with temp_path.open("wb") as handle:
            for record in records:
                handle.write(_dumps(record))
                handle.write(b"\n")
        temp_path.replace(self._path)

