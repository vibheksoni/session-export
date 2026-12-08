from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from session_sdk.converters import (
    AntigravityRecordBuilder,
    AntigravityToClaudeConverter,
    AntigravityToPiConverter,
    ClaudeToAntigravityConverter,
    MessageExtractor,
    PiToAntigravityConverter,
)
from session_sdk.models import NativeSession, TextMessage
from session_sdk.paths import (
    SessionIdFactory,
    decode_antigravity_workspace_uri,
    decode_antigravity_workspace_uris,
    encode_antigravity_workspace_uri,
)
from session_sdk.stores import AntigravityStore, ClaudeStore, PiDcpStore, PiStore

SESSION = "11111111-2222-4333-8444-555555555555"
CWD = r"D:\StealthX\example"
TS = "2026-12-08T12:00:00.000Z"


def _write_antigravity_fixture(home: Path, session_id: str, cwd: str, timestamp: str) -> None:
    """Build a minimal real-shape Antigravity fixture: a summaries row + a JSONL transcript."""
    home.mkdir(parents=True, exist_ok=True)
    (home / "brain" / session_id / ".system_generated" / "logs").mkdir(parents=True, exist_ok=True)
    transcript = home / "brain" / session_id / ".system_generated" / "logs" / "transcript.jsonl"
    rows = [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
         "created_at": timestamp,
         "content": "<USER_REQUEST>\nList files in the repo\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nnoise\n</ADDITIONAL_METADATA>"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
         "created_at": timestamp, "model": "gemini-4-neon-xhigh",
         "content": "Here is the file list.", "thinking": "Reading the directory."},
        # tool activity (should be skipped by the extractor)
        {"step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE",
         "created_at": timestamp, "content": ""},
        {"step_index": 3, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
         "created_at": timestamp, "content": "<USER_REQUEST>\nWhat about tests?\n</USER_REQUEST>"},
        {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
         "created_at": timestamp, "model": "gemini-4-neon-xhigh",
         "content": "Tests are in tests/."},
        # an ERROR planner response is discarded
        {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "ERROR",
         "created_at": timestamp, "content": ""},
    ]
    with transcript.open("wb") as handle:
        for row in rows:
            handle.write(json.dumps(row).encode("utf-8"))
            handle.write(b"\n")

    # Minimal conversation_summaries.db row.
    sdb = home / "conversation_summaries.db"
    connection = sqlite3.connect(str(sdb))
    try:
        connection.executescript(
            """
            CREATE TABLE conversation_summaries (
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
            """
        )
        connection.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, step_count, last_modified_time, workspace_uris, last_user_input_time) "
            "VALUES (?,?,?,?,?,?)",
            (session_id, "Antigravity test", len(rows), timestamp, encode_antigravity_workspace_uri(cwd), timestamp),
        )
        connection.commit()
    finally:
        connection.close()


class WorkspaceUriHelpersTests(unittest.TestCase):
    def test_decode_file_uri(self) -> None:
        self.assertEqual(decode_antigravity_workspace_uri("file:///d%3A/StealthX/hypervisor"), "d:/StealthX/hypervisor")
        self.assertEqual(decode_antigravity_workspace_uri("file:///home/user/x"), "/home/user/x")

    def test_decode_from_json_array(self) -> None:
        self.assertEqual(
            decode_antigravity_workspace_uris('["file:///c%3A/Users/alice"]'),
            "c:/Users/alice",
        )
        self.assertEqual(decode_antigravity_workspace_uris("[]"), "")
        self.assertEqual(decode_antigravity_workspace_uris(""), "")

    def test_encode_round_trip(self) -> None:
        for cwd in (r"D:\StealthX\hypervisor", "/home/alice/work", r"C:\Users\win\.gemini"):
            uri_json = encode_antigravity_workspace_uri(cwd)
            back = decode_antigravity_workspace_uris(uri_json)
            # Separator normalization: on round-trip the Windows path returns with forward slashes
            self.assertEqual(back.replace("/", "\\").lower().strip("\\"),
                             cwd.replace("/", "\\").lower().strip("\\"))


class AntigravityStoreTests(unittest.TestCase):
    def test_list_and_load_reads_the_summaries_db_and_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            _write_antigravity_fixture(home, SESSION, CWD, TS)
            store = AntigravityStore(home)
            rows = store.list()
            self.assertEqual(len(rows), 1)
            summary = rows[0]
            self.assertEqual(summary.session_id, SESSION)
            self.assertEqual(summary.message_count, 6)
            self.assertIn("stealthx", summary.cwd.lower())

            session = store.load(SESSION)
            self.assertEqual(session.provider, "antigravity")
            self.assertEqual(session.session_id, SESSION)
            # The JSONL rows come through as records
            self.assertTrue(any(r.get("type") == "USER_INPUT" for r in session.records))
            self.assertTrue(any(r.get("type") == "PLANNER_RESPONSE" for r in session.records))


class AntigravityExtractorTests(unittest.TestCase):
    def test_extract_strips_user_request_wrapper_and_skips_noise(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir)
            _write_antigravity_fixture(home, SESSION, CWD, TS)
            store = AntigravityStore(home)
            session = store.load(SESSION)

            extractor = MessageExtractor()
            messages = extractor.from_antigravity(session)

        roles = [m.role for m in messages]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])
        # ADDITIONAL_METADATA block is stripped
        self.assertNotIn("ADDITIONAL_METADATA", messages[0].text)
        self.assertNotIn("<USER_REQUEST>", messages[0].text)
        self.assertEqual(messages[0].text, "List files in the repo")
        self.assertEqual(messages[1].thinking, "Reading the directory.")
        self.assertEqual(messages[1].provider, "google")
        self.assertEqual(messages[2].text, "What about tests?")
        # ERROR planner response was dropped.
        for m in messages:
            self.assertNotEqual(m.text, "")


class AntigravityBuilderTests(unittest.TestCase):
    def test_builder_emits_summary_then_transcript_rows(self) -> None:
        messages = [
            TextMessage("user", "Hi", TS),
            TextMessage("assistant", "Hello.", TS, thinking="Pondering.", model="gemini-4-neon-xhigh"),
        ]
        records = AntigravityRecordBuilder().build(SESSION, CWD, TS, messages, title="Hi")
        self.assertIn("_summary", records[0])
        self.assertEqual(records[0]["_summary"]["conversation_id"], SESSION)
        self.assertEqual(records[0]["_summary"]["step_count"], 2)
        self.assertEqual(records[1]["type"], "USER_INPUT")
        self.assertIn("Hi", records[1]["content"])
        self.assertEqual(records[2]["type"], "PLANNER_RESPONSE")
        self.assertEqual(records[2]["thinking"], "Pondering.")


class AntigravityToPiTests(unittest.TestCase):
    def test_converts_antigravity_to_pi(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / "antigravity"
            pi_home = Path(tmpdir) / "pi"
            pi_dcp_home = Path(tmpdir) / "pi-dcp"
            _write_antigravity_fixture(home, SESSION, CWD, TS)

            source = AntigravityStore(home)
            pi = PiStore(pi_home)
            dcp = PiDcpStore(pi_dcp_home)
            converter = AntigravityToPiConverter(source, pi, dcp, SessionIdFactory())
            plan = converter.plan(SESSION)
            converter.write(plan, overwrite=True)

            written = plan.destination.read_text(encoding="utf-8").splitlines()
            # Session header + at least one user + one assistant message
            header = json.loads(written[0])
            self.assertEqual(header["type"], "session")
            self.assertEqual(header["id"], SESSION)
            kinds = [json.loads(line).get("type") for line in written]
            self.assertIn("message", kinds)


class AntigravityRoundTripTests(unittest.TestCase):
    def test_claude_to_antigravity_to_pi(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            claude_home = Path(tmpdir) / "claude"
            anti_home = Path(tmpdir) / "antigravity"
            pi_home = Path(tmpdir) / "pi"
            pi_dcp_home = Path(tmpdir) / "pi-dcp"

            # Minimal Claude session on disk.
            project_dir = claude_home / "projects" / "D--demo"
            project_dir.mkdir(parents=True)
            session_path = project_dir / f"{SESSION}.jsonl"
            with session_path.open("w", encoding="utf-8") as fh:
                fh.write(json.dumps({"type": "user", "sessionId": SESSION, "cwd": r"D:\demo", "uuid": "u1",
                                      "parentUuid": None, "timestamp": TS,
                                      "message": {"role": "user", "content": "Hello"}}) + "\n")
                fh.write(json.dumps({"type": "assistant", "sessionId": SESSION, "cwd": r"D:\demo", "uuid": "a1",
                                      "parentUuid": "u1", "timestamp": TS,
                                      "message": {"role": "assistant", "content": [{"type": "text", "text": "Hi back"}]}}) + "\n")

            claude = ClaudeStore(claude_home)
            anti = AntigravityStore(anti_home)
            pi = PiStore(pi_home)
            dcp = PiDcpStore(pi_dcp_home)

            # Convert Claude -> Antigravity, then Antigravity -> Pi.
            factory = SessionIdFactory()
            to_anti = ClaudeToAntigravityConverter(claude, anti, factory)
            plan_a = to_anti.plan(SESSION)
            to_anti.write(plan_a, overwrite=True)
            self.assertTrue(plan_a.destination.is_file())

            anti_to_pi = AntigravityToPiConverter(anti, pi, dcp, factory)
            plan_p = anti_to_pi.plan(SESSION)
            anti_to_pi.write(plan_p, overwrite=True)
            self.assertTrue(plan_p.destination.is_file())
            lines = plan_p.destination.read_text(encoding="utf-8").splitlines()
            # Round-trip keeps the user text.
            self.assertTrue(any("Hello" in line for line in lines))
            self.assertTrue(any("Hi back" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
