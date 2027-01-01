from pathlib import Path

import zstandard

from session_sdk.jsonl import count_records


def test_count_compressed_records_uses_uncompressed_offsets(tmp_path: Path) -> None:
    path = tmp_path / "sample.jsonl.zst"
    record = b'{"type":"message","text":"example"}\n'
    path.write_bytes(zstandard.ZstdCompressor().compress(record * 40))

    assert count_records(path, "message") == 40
    assert count_records(path, "message", start=len(record)) == 39
    assert count_records(path, "message", end=2 * len(record)) == 2
