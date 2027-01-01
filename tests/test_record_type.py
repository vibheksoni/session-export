"""The fast path of ``record_type`` on lines that are cut off or hold escapes."""

import tempfile
import unittest
from pathlib import Path

from session_sdk.jsonl import record_type
from session_sdk.stores import ClaudeStore


class RecordTypeTests(unittest.TestCase):
    def test_cut_off_type_is_none(self) -> None:
        self.assertIsNone(record_type(b'{"type":"mess'))
        self.assertIsNone(record_type(b'{"id":1,"type":"'))
        self.assertEqual(record_type(b'{"type":"message"}'), "message")

    def test_escaped_type_is_decoded(self) -> None:
        self.assertEqual(record_type(rb'{"type":"mess\u0061ge"}'), "message")
        self.assertEqual(record_type(rb'{"payload":{},"type":"say\"hi"}'), 'say"hi')

    def test_session_with_a_cut_off_last_line_is_still_listed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "projects" / "-work-app"
            project.mkdir(parents=True)
            record = b'{"type":"user","sessionId":"s1","cwd":"/work/app","timestamp":"2026-01-01T00:00:00Z"}\n'
            (project / "s1.jsonl").write_bytes(record + b'{"type":"assis')
            summary = ClaudeStore(Path(tmp))._safe_summary(project / "s1.jsonl")
        assert summary is not None
        self.assertEqual((summary.session_id, summary.message_count), ("s1", 1))


if __name__ == "__main__":
    unittest.main()
