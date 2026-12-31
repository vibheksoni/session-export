from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from session_sdk.converters import MessageExtractor, OpenCodeExportBuilder
from session_sdk.models import NativeSession, TextMessage, ToolCall
from session_sdk.paths import OpenCodeIdSequence
from session_sdk.stores import DevinStore, OpenCodeStore, T3Store


def _chat(role: str, message_id: str, content: str, **extra: object) -> dict[str, object]:
    metadata = {"created_at": "2026-12-01T10:00:00Z", "is_user_input": role == "user" or None}
    return {"role": role, "message_id": message_id, "content": content, "metadata": metadata, **extra}


class DevinDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        (self.home / "cli").mkdir()
        failed = _chat("tool", "m4", "boom", tool_call_id="call-1")
        failed["metadata"] = {"created_at": "2026-12-01T10:00:00Z", "extensions": {"chisel/tool_failure": {}}}
        call = {"id": "call-1", "name": "exec", "arguments": {"command": "ls"}, "index": 0, "kind": "function"}
        nodes: list[tuple[int, int | None, dict[str, object], dict[str, object] | None]] = [
            (0, None, _chat("system", "m1", "system prompt"), None),
            (1, 0, _chat("user", "m2", "first question"), None),
            (2, 1, _chat("assistant", "m3", "working", thinking={"thinking": "hmm", "signature": "s"}, tool_calls=[call]), None),
            (3, 2, failed, None),
            (4, 1, _chat("assistant", "m5", "abandoned branch"), None),
            # After a compaction: a new root, the system prompt again, then the summary.
            (5, None, _chat("system", "m1", "system prompt"), None),
            (6, 5, _chat("system", "m6", "summary text"), {"summarized_from": 3}),
            (7, 6, _chat("user", "m7", "second question"), None),
        ]
        with closing(sqlite3.connect(self.home / "cli" / "sessions.db")) as db, db:
            db.execute("CREATE TABLE sessions (id TEXT, working_directory TEXT, model TEXT, created_at INTEGER, last_activity_at INTEGER, title TEXT, main_chain_id INTEGER)")
            db.execute("CREATE TABLE message_nodes (session_id TEXT, node_id INTEGER, parent_node_id INTEGER, chat_message TEXT, metadata TEXT)")
            db.execute("INSERT INTO sessions VALUES ('calm-river', '/work', 'model-a', 1796119200, 1796119300, 'T', 7)")
            db.executemany(
                "INSERT INTO message_nodes VALUES ('calm-river', ?, ?, ?, ?)",
                [(node, parent, json.dumps(message), json.dumps(meta)) for node, parent, message, meta in nodes],
            )

    def test_lists_and_loads_through_a_compaction(self) -> None:
        store = DevinStore(self.home)
        (summary,) = store.list()
        self.assertEqual((summary.session_id, summary.cwd), ("calm-river", "/work"))
        for session in (store.load("calm-river"), store.load_path(summary.path)):
            messages = [m for m in MessageExtractor().from_session(session) if not m.is_contextual]
            self.assertEqual([m.text for m in messages], ["first question", "working", "summary text", "second question"])
            self.assertEqual([m.is_compaction for m in messages], [False, False, True, False])
            (call,) = messages[1].tool_calls
            self.assertEqual((messages[1].thinking, call.name, call.arguments, call.output, call.is_error), ("hmm", "exec", {"command": "ls"}, "boom", True))

    def test_new_sessions_show_up_without_a_new_store(self) -> None:
        store = DevinStore(self.home)
        self.assertEqual(len(store.list()), 1)
        with closing(sqlite3.connect(self.home / "cli" / "sessions.db")) as db, db:
            db.execute("INSERT INTO sessions VALUES ('new-one', '/work', 'm', 1796119200, 1796119300, NULL, NULL)")
            db.execute("CREATE TABLE padding (x)")
        self.assertEqual({s.session_id for s in store.list()}, {"calm-river", "new-one"})


class OpenCodeDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def _database(self, name: str, script: str, rows: list[tuple[str, tuple[object, ...]]]) -> None:
        with closing(sqlite3.connect(self.home / name)) as db, db:
            db.executescript(script)
            for sql, values in rows:
                db.execute(sql, values)

    def _check(self, store: OpenCodeStore) -> None:
        (summary,) = store.list()
        self.assertEqual((summary.session_id, summary.cwd, summary.message_count), ("ses_1", "/work", 2))
        for session in (store.load("ses_1"), store.load_path(summary.path)):
            user, assistant = MessageExtractor().from_session(session)
            self.assertEqual((user.role, user.text), ("user", "hi"))
            self.assertEqual((assistant.text, assistant.thinking, assistant.model), ("done", "hmm", "m1"))
            (call,) = assistant.tool_calls
            self.assertEqual((call.id, call.name, call.output, call.is_error), ("c1", "bash", "no such file", True))

    def test_reads_the_v1_database(self) -> None:
        self._database(
            "opencode.db",
            "CREATE TABLE session (id TEXT, directory TEXT, title TEXT, version TEXT, time_created INTEGER, time_updated INTEGER);"
            "CREATE TABLE message (id TEXT, session_id TEXT, time_created INTEGER, data TEXT);"
            "CREATE TABLE part (id TEXT, message_id TEXT, session_id TEXT, data TEXT);",
            [
                ("INSERT INTO session VALUES (?, ?, ?, ?, ?, ?)", ("ses_1", "/work", "T", "1.19.0", 1796119200000, 1796119200000)),
                ("INSERT INTO message VALUES (?, ?, ?, ?)", ("msg_1", "ses_1", 1, json.dumps({"role": "user", "time": {"created": 1796119200000}}))),
                ("INSERT INTO message VALUES (?, ?, ?, ?)", ("msg_2", "ses_1", 2, json.dumps({"role": "assistant", "modelID": "m1", "providerID": "p", "time": {"created": 1796119201000}}))),
                ("INSERT INTO part VALUES (?, ?, ?, ?)", ("prt_1", "msg_1", "ses_1", json.dumps({"type": "text", "text": "hi"}))),
                ("INSERT INTO part VALUES (?, ?, ?, ?)", ("prt_2", "msg_2", "ses_1", json.dumps({"type": "reasoning", "text": "hmm"}))),
                ("INSERT INTO part VALUES (?, ?, ?, ?)", ("prt_3", "msg_2", "ses_1", json.dumps({"type": "tool", "callID": "c1", "tool": "bash", "state": {"status": "error", "input": {}, "error": "no such file"}}))),
                ("INSERT INTO part VALUES (?, ?, ?, ?)", ("prt_4", "msg_2", "ses_1", json.dumps({"type": "text", "text": "done"}))),
            ],
        )
        self._check(OpenCodeStore(self.home))

    def test_reads_the_v2_database(self) -> None:
        tool = {"id": "c1", "name": "bash", "state": {"status": "error", "input": {}, "error": {"type": "unknown", "message": "no such file"}}}
        self._database(
            "opencode-local.db",
            "CREATE TABLE session_v2 (id TEXT, directory TEXT, title TEXT, version TEXT, time_created INTEGER, time_updated INTEGER);"
            "CREATE TABLE session_message (id TEXT, session_id TEXT, type TEXT, seq INTEGER, data TEXT);"
            "CREATE TABLE session_part (message_id TEXT, session_id TEXT, ordinal INTEGER, type TEXT, data TEXT);",
            [
                ("INSERT INTO session_v2 VALUES (?, ?, ?, ?, ?, ?)", ("ses_1", "/work", "T", "2.7.0", 1796119200000, 1796119200000)),
                ("INSERT INTO session_message VALUES (?, ?, ?, ?, ?)", ("msg_2", "ses_1", "assistant", 2, json.dumps({"model": {"id": "m1", "providerID": "p"}, "content": [], "time": {"created": 1796119201000}}))),
                ("INSERT INTO session_message VALUES (?, ?, ?, ?, ?)", ("msg_1", "ses_1", "user", 1, json.dumps({"text": "hi", "time": {"created": 1796119200000}}))),
                ("INSERT INTO session_message VALUES (?, ?, ?, ?, ?)", ("msg_3", "ses_1", "idle", 3, json.dumps({"outcome": "succeeded", "time": {"created": 1796119202000}}))),
                ("INSERT INTO session_part VALUES (?, ?, ?, ?, ?)", ("msg_2", "ses_1", 2, "text", json.dumps({"text": "done"}))),
                ("INSERT INTO session_part VALUES (?, ?, ?, ?, ?)", ("msg_2", "ses_1", 0, "reasoning", json.dumps({"text": "hmm"}))),
                ("INSERT INTO session_part VALUES (?, ?, ?, ?, ?)", ("msg_2", "ses_1", 1, "tool", json.dumps(tool))),
            ],
        )
        self._check(OpenCodeStore(self.home))

    def test_export_has_both_import_shapes(self) -> None:
        at = "2026-12-01T10:00:00.000Z"
        call = ToolCall(id="c1", name="bash", arguments={"command": "ls"}, output="no", is_error=True)
        (export,) = OpenCodeExportBuilder().build("ses_1", "/work", at, [
            TextMessage("user", "earlier", at, is_compaction=True),
            TextMessage("user", "hi", at),
            TextMessage("assistant", "done", at, model="m1", provider="p", thinking="hmm", tool_calls=(call,)),
        ])
        self.assertEqual(export["info"]["location"], {"directory": "/work"})
        self.assertLessEqual({"id", "projectID", "cost", "tokens", "time"}, set(export["info"]))
        messages = export["messages"]
        self.assertEqual([m["type"] for m in messages], ["idle", "compaction", "user", "assistant"])
        self.assertTrue(all("info" in m and "parts" in m for m in messages))
        self.assertEqual(messages[1]["summary"], "earlier")
        self.assertEqual([part["type"] for part in messages[3]["content"]], ["reasoning", "text", "tool"])
        self.assertEqual(messages[3]["content"][2]["state"], {"status": "error", "input": {"command": "ls"}, "error": {"type": "unknown", "message": "no"}})
        # OpenCode 2.x keeps only its own fields. What is left must read back as the same conversation.
        flat = {**export, "messages": [{k: v for k, v in m.items() if k not in ("info", "parts")} for m in messages]}
        path = self.home / "flat.json"
        path.write_text(json.dumps(flat), encoding="utf-8")
        summary, user, assistant = MessageExtractor().from_session(OpenCodeStore(self.home).load_path(path))
        self.assertTrue(summary.is_compaction)
        self.assertEqual((user.text, assistant.text, assistant.thinking, assistant.model), ("hi", "done", "hmm", "m1"))
        self.assertEqual((assistant.tool_calls[0].output, assistant.tool_calls[0].is_error), ("no", True))

    def test_ids_sort_in_creation_order(self) -> None:
        sequence = OpenCodeIdSequence()
        ids = [sequence.next("prt", "2026-12-01T10:00:00.000Z") for _ in range(200)]
        self.assertEqual(ids, sorted(ids))


class T3TurnItemTests(unittest.TestCase):
    def test_reads_reasoning_and_tool_items(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            data = Path(root) / "userdata"
            data.mkdir()
            from test_t3 import V2_THREADS_DDL

            def at(second: int) -> str:
                return f"2026-12-01T10:00:{second:02d}.000Z"

            with closing(sqlite3.connect(data / "statev2.sqlite")) as db, db:
                db.executescript(V2_THREADS_DDL)
                db.execute("CREATE TABLE orchestration_v2_projection_turn_items (turn_item_id TEXT, thread_id TEXT, ordinal INTEGER, payload_json TEXT)")
                db.execute("INSERT INTO projection_projects VALUES ('p', 'P', '/work', NULL, '[]', ?, ?, NULL)", (at(0), at(0)))
                db.execute("INSERT INTO orchestration_v2_projection_threads VALUES ('t1', 'p', 'T', 'codex', 'full-access', 'default', NULL, ?, ?, NULL, NULL, ?)", (at(0), at(0), json.dumps({"modelSelection": {"instanceId": "codex", "model": "m"}})))
                for number, (role, text, second) in enumerate((("user", "hi", 1), ("assistant", "done", 4))):
                    db.execute("INSERT INTO orchestration_v2_projection_messages VALUES (?, 't1', NULL, NULL, ?, 0, ?, ?, ?)", (f"m{number}", role, at(second), at(second), json.dumps({"role": role, "text": text, "createdAt": at(second)})))
                items = [
                    {"id": "i1", "type": "reasoning", "text": "hmm", "status": "completed", "startedAt": at(2)},
                    {"id": "i2", "type": "command_execution", "input": "ls", "output": "no", "exitCode": 2, "status": "completed", "startedAt": at(3)},
                    {"id": "i3", "type": "checkpoint", "status": "completed", "startedAt": at(3)},
                ]
                db.executemany("INSERT INTO orchestration_v2_projection_turn_items VALUES (?, 't1', ?, ?)", [(item["id"], n, json.dumps(item)) for n, item in enumerate(items)])
            user, work, answer = MessageExtractor().from_session(T3Store(Path(root)).load("t1"))
            self.assertEqual((user.text, answer.text, work.thinking), ("hi", "done", "hmm"))
            (call,) = work.tool_calls
            self.assertEqual((call.name, call.arguments, call.output, call.is_error), ("bash", {"command": "ls"}, "no", True))


class GrokBuildTimestampTests(unittest.TestCase):
    def test_unix_seconds_become_iso(self) -> None:
        update = {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "hi"}}
        record = {"timestamp": 1767225600, "method": "session/update", "params": {"sessionId": "s", "update": update}}
        session = NativeSession("grok", "s", "/work", "2020-01-01T00:00:00Z", Path("s"), [record])
        (message,) = MessageExtractor().from_session(session)
        self.assertEqual(message.timestamp, "2026-01-01T00:00:00.000Z")


if __name__ == "__main__":
    unittest.main()
