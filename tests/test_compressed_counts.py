"""Counting records in a compressed file: offsets are in decompressed bytes, and the stream cannot seek."""

import tempfile
import unittest
from pathlib import Path

import zstandard

from session_sdk.jsonl import count_records

RECORD = b'{"type":"message","text":"example"}\n'


class CompressedCountTests(unittest.TestCase):
    def test_plain_and_compressed_files_count_the_same(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            plain = Path(tmp) / "sample.jsonl"
            plain.write_bytes(RECORD * 40)
            packed = Path(tmp) / "sample.jsonl.zst"
            packed.write_bytes(zstandard.ZstdCompressor().compress(RECORD * 40))
            for path in (plain, packed):
                with self.subTest(path.name):
                    self.assertEqual(count_records(path, "message"), 40)
                    self.assertEqual(count_records(path, "message", start=len(RECORD)), 39)
                    self.assertEqual(count_records(path, "message", end=2 * len(RECORD)), 2)
                    self.assertEqual(count_records(path, "message", start=len(RECORD) * 50), 0)


if __name__ == "__main__":
    unittest.main()
