"""Full sessions survive a trip through every target, and each content switch leaves out only its part."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import zstandard

from session_sdk import listing_cache
from session_sdk.converters import ClaudeRecordBuilder, CodexRecordBuilder, FactoryRecordBuilder, MessageExtractor, PiRecordBuilder
from session_sdk.jsonl import JsonlFile, _dumps, count_records, record_type
from session_sdk.models import TextMessage, ToolCall
from session_sdk.options import ConversionOptions, conversion_options
from session_sdk.paths import SessionIdFactory, codex_filename_timestamp, encode_commandcode_cwd, encode_factory_cwd, sanitize_claude_cwd
from session_sdk.stores import AntigravityStore, ClaudeStore, CodexStore, FactoryStore, FreebuffStore, PiStore
from unisessions.cli import PROVIDERS, CliApp, main

SID = "11111111-2222-4333-8444-555555555555"
AT = "2026-06-28T04:20:31.629Z"
MESSAGES = [
    TextMessage("user", "List the files", AT),
    TextMessage("assistant", "Checking.", AT, model="m", thinking="Use ls.", tool_calls=(
        ToolCall("c1", "bash", {"command": "ls"}, "a.txt"),
        ToolCall("c2", "read", {"path": "b.txt"}, "no such file", True),
    )),
    TextMessage("assistant", "", AT, model="m", thinking="Only a thought."),
    TextMessage("user", "Earlier work, in short", AT, is_compaction=True),
    TextMessage("user", "Thanks", AT),
    TextMessage("assistant", "Done.", AT, model="m"),
]
#: Formats with no place for a part. Everything else must come back.
NO_ERROR_FLAG = {"codex", "windsurf"}
COMPACTION_AS_TEXT = {"grok", "freebuff", "t3"}


def write_claude(home: Path) -> None:
    store = ClaudeStore(home)
    store.write(store.destination_path(SID, str(home)), ClaudeRecordBuilder().build(SID, str(home), AT, MESSAGES))


def run_cli(*argv: str) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = main(list(argv))
    return code, out.getvalue()


class RoundTripTests(unittest.TestCase):
    def test_every_target_keeps_the_whole_session(self) -> None:
        for target in PROVIDERS:
            if target == "claude":
                continue
            with self.subTest(target=target), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
                root = Path(name)
                write_claude(root / "claude")
                homes = [part for key in ("codex-home", "pi-agent-home", "pi-dcp-home", "opencode-data-home", "devin-home", "factory-home",
                                          "windsurf-home", "grok-home", "freebuff-home", "antigravity-home", "t3-home", "omp-agent-home",
                                          "commandcode-home") for part in (f"--{key}", str(root / key))]
                app = CliApp()
                args = app._parser().parse_args(["--claude-home", str(root / "claude"), *homes, f"claude-to-{target}", SID])
                stores = app._stores(args)
                converter = app._converters(args, stores, SessionIdFactory())[f"claude-to-{target}"]()
                plan = converter.plan(SID)
                converter.write(plan)
                stores[target].invalidate_paths()
                found = stores[target].list()
                self.assertEqual(len(found), 1)
                back = MessageExtractor().from_session(stores[target].load(found[0].session_id))
                if target == "t3":
                    text = "\n".join(message.text for message in back)
                    for part in ("Use ls.", "Only a thought.", "`bash`", "a.txt", "no such file", "Error:", "Earlier work"):
                        self.assertIn(part, text)
                    continue
                calls = [call for message in back for call in message.tool_calls]
                self.assertEqual([call.output for call in calls], ["a.txt", "no such file"])
                # Windsurf's own file-view step calls the path "uri".
                self.assertEqual([list(call.arguments.values()) for call in calls], [["ls"], ["b.txt"]])
                self.assertEqual([call.is_error for call in calls], [False, target not in NO_ERROR_FLAG])
                thinking = "\n".join(message.thinking or "" for message in back)
                self.assertIn("Use ls.", thinking)
                self.assertIn("Only a thought.", thinking)
                text = "\n".join(message.text for message in back)
                for part in ("List the files", "Checking.", "Earlier work, in short", "Thanks", "Done."):
                    self.assertIn(part, text)
                self.assertEqual(any(message.is_compaction for message in back), target not in COMPACTION_AS_TEXT)


class SwitchTests(unittest.TestCase):
    def carried(self, **options: object) -> list[TextMessage]:
        with tempfile.TemporaryDirectory() as name:
            write_claude(Path(name))
            session = ClaudeStore(Path(name)).load(SID)
            with conversion_options(ConversionOptions(**options)):  # type: ignore[arg-type]
                return MessageExtractor().from_session(session)

    def test_tool_filters(self) -> None:
        def names(**options: object) -> list[str]:
            return [call.name for message in self.carried(**options) for call in message.tool_calls]

        self.assertEqual(names(), ["bash", "read"])
        self.assertEqual(names(exclude_tools=("BASH",)), ["read"])
        self.assertEqual(names(only_tools=("b*",)), ["bash"])
        self.assertEqual(names(include_tool_calls=False, only_tools=("bash",)), [])

    def test_outputs_can_be_left_out_or_cut(self) -> None:
        calls = self.carried(include_tool_outputs=False)[1].tool_calls
        self.assertEqual(calls[0].arguments, {"command": "ls"})
        self.assertNotIn("a.txt", str(calls[0].output))
        self.assertTrue(calls[1].is_error)
        cut = self.carried(max_tool_output=4)[1].tool_calls[0].output
        self.assertTrue(str(cut).startswith("a.tx\n"))
        self.assertIn("1 more characters", str(cut))

    def test_compaction_and_thinking(self) -> None:
        self.assertFalse(any(message.is_compaction for message in self.carried(include_compaction=False)))
        kept = self.carried(include_thinking=False)
        self.assertFalse(any(message.thinking for message in kept))
        self.assertEqual(len(kept), len(MESSAGES) - 1)  # the turn that was only a thought is gone

    def test_environment(self) -> None:
        with mock.patch.dict(os.environ, {"UNISESSIONS_EXCLUDE_TOOLS": "bash, read*", "UNISESSIONS_MAX_TOOL_OUTPUT": "10"}):
            options = ConversionOptions.from_env()
        self.assertEqual(options.exclude_tools, ("bash", "read*"))
        self.assertEqual(options.max_tool_output, 10)
        with mock.patch.dict(os.environ, {"UNISESSIONS_MAX_TOOL_OUTPUT": "lots"}), self.assertRaises(ValueError):
            ConversionOptions.from_env()

    def test_bulk_export_from_another_provider_applies_the_switches(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            write_claude(root / "claude")
            homes = ["--claude-home", str(root / "claude"), "--factory-home", str(root / "factory"), "--pi-agent-home", str(root / "pi"), "--pi-dcp-home", str(root / "dcp")]
            command = [*homes, "export-all", "--source", "claude", "--targets", "factory", "pi", "--exclude-tools", "bash", "--no-thinking"]
            self.assertEqual(run_cli(*command)[0], 0)
            self.assertFalse((root / "factory").exists(), "a dry run writes nothing")
            code, out = run_cli(*command, "--write")
            self.assertEqual(code, 0, out)
            for store in (FactoryStore(root / "factory"), PiStore(root / "pi")):
                messages = MessageExtractor().from_session(store.load(SID))
                self.assertEqual([call.name for message in messages for call in message.tool_calls], ["read"])
                self.assertFalse(any(message.thinking for message in messages))

    def test_bulk_export_in_processes(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            store = ClaudeStore(root / "claude")
            for number in range(20):
                sid = f"{number:08x}-2222-4333-8444-555555555555"
                store.write(store.destination_path(sid, "C:/w"), ClaudeRecordBuilder().build(sid, "C:/w", AT, MESSAGES))
            code, out = run_cli("--claude-home", str(root / "claude"), "--factory-home", str(root / "factory"),
                                "export-all", "--source", "claude", "--targets", "factory", "--write", "--workers", "2", "--no-tool-calls")
            self.assertEqual(code, 0, out)
            self.assertIn("Exported: 20", out)
            target = FactoryStore(root / "factory")
            self.assertEqual(len(target.list()), 20)
            messages = MessageExtractor().from_session(target.load("00000003-2222-4333-8444-555555555555"))
            self.assertFalse(any(message.tool_calls for message in messages))

    def test_trace_goes_to_stdout_as_utf8_and_to_a_file_with_write(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            write_claude(root)
            target = root / "trace.jsonl"
            self.assertEqual(run_cli("--claude-home", str(root), "to-trace", "claude", SID, "-o", str(target))[0], 0)
            self.assertFalse(target.exists())
            run_cli("--claude-home", str(root), "to-trace", "claude", SID, "-o", str(target), "--write")
            self.assertNotIn(b"\r\n", target.read_bytes())
            self.assertTrue(all(json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()))


class ReaderTests(unittest.TestCase):
    def test_codex_reads_compressed_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            store = CodexStore(Path(name))
            records = CodexRecordBuilder().build(SID, "C:/w", AT, MESSAGES)
            path = store.destination_path(SID, AT)
            self.assertEqual(path.name, f"rollout-2026-06-28T04-20-31-{SID}.jsonl")
            path.parent.mkdir(parents=True)
            data = b"".join(_dumps(record) + b"\n" for record in records)
            half = len(data) // 2
            frames = zstandard.ZstdCompressor().compress(data[:half]) + zstandard.ZstdCompressor().compress(data[half:])
            path.with_name(path.name + ".zst").write_bytes(frames)
            self.assertEqual([summary.session_id for summary in store.list()], [SID])
            self.assertEqual(store.load(SID).records, records)
            path.write_bytes(data)
            self.assertEqual([summary.path for summary in CodexStore(Path(name)).list()], [path])

    def test_codex_id_comes_before_the_rollout_id(self) -> None:
        other = "99999999-2222-4333-8444-555555555555"
        self.assertEqual(CodexStore._id_from_filename(Path(f"rollout-2026-06-28T04-20-31-{SID}_{other}.jsonl.zst")), SID)

    def test_pi_follows_the_active_branch_and_steps_over_a_lost_parent(self) -> None:
        def entry(number: int, parent: str | None, text: str) -> dict:
            return {"type": "message", "id": f"0000000{number}", "parentId": parent, "timestamp": AT, "message": {"role": "user", "content": text}}

        with tempfile.TemporaryDirectory() as name:
            store = PiStore(Path(name))
            path = store.destination_path(SID, AT, "C:/w")
            header = {"type": "session", "version": 3, "id": SID, "timestamp": AT, "cwd": "C:/w"}
            JsonlFile(path).write([header, entry(1, None, "first"), entry(2, "00000001", "abandoned"), entry(3, "00000001", "kept"), entry(5, "00000004", "after a lost line")])
            raw = path.read_bytes().split(b"\n")
            raw[2] = b"\0" * 4097 + raw[2]  # NULs before a good record
            raw.insert(3, b"\0" * 4099)  # a line of NULs only
            path.write_bytes(b"\n".join(raw))
            self.assertEqual(store.list()[0].message_count, 4)
            renamed = PiStore(Path(name))
            path.rename(path.with_name("copy.jsonl"))
            self.assertEqual(renamed.load(SID).session_id, SID)
            path.with_name("copy.jsonl").rename(path)
            self.assertEqual([message.text for message in MessageExtractor().from_session(store.load(SID))], ["first", "kept", "after a lost line"])

    def test_claude_reads_moved_output_only_from_the_session_folder(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            secret = root / "secret.txt"
            secret.write_text("private", encoding="utf-8")

            def load(path_in_preview: str) -> str | None:
                preview = f"<persisted-output>\nOutput too large (40KB). Full output saved to: {path_in_preview}\n\nPreview</persisted-output>"
                messages = [TextMessage("assistant", "x", AT, tool_calls=(ToolCall("c", "bash", {}, preview),))]
                store = ClaudeStore(root)
                path = store.destination_path(SID, "C:/w")
                store.write(path, ClaudeRecordBuilder().build(SID, "C:/w", AT, messages), overwrite=True)
                folder = path.with_suffix("") / "tool-results"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "c.txt").write_text("everything", encoding="utf-8")
                return MessageExtractor().from_session(store.load(SID))[0].tool_calls[0].output

            self.assertEqual(load(r"C:\elsewhere\tool-results\c.txt"), "everything")
            self.assertIn("Preview", str(load(str(secret))))

    def test_factory_failures_and_model_only_notes(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            store = FactoryStore(Path(name))
            records = FactoryRecordBuilder().build(SID, "C:/w", AT, MESSAGES)
            for record in records:
                for block in (record.get("message") or {}).get("content") or []:  # type: ignore[union-attr]
                    block.pop("is_error", None)
                    if block.get("content") == "no such file":
                        block["content"] = "Error: no such file"
            records.append({"type": "message", "id": "n", "timestamp": AT, "message": {"role": "user", "visibility": "llm_only", "content": [{"type": "text", "text": "note"}]}})
            store.write(store.destination_path(SID, "C:/w"), records)
            messages = MessageExtractor().from_session(store.load(SID))
            self.assertEqual([call.is_error for call in messages[1].tool_calls], [False, True])
            self.assertTrue(messages[-1].is_contextual)

    def test_antigravity_tool_calls_come_from_the_full_transcript_of_either_home(self) -> None:
        rows = [
            {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "content": "<USER_REQUEST>\ngo\n</USER_REQUEST>"},
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "ERROR", "tool_calls": [{"name": "never_ran", "args": {}}]},
            {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "thinking": "hm",
             "tool_calls": [{"name": "run_command", "args": {"CommandLine": "ls"}}, {"name": "view_file", "args": {}}]},
            {"step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "RUNNING", "content": "started"},
            {"step_index": 4, "source": "MODEL", "type": "VIEW_FILE", "status": "DONE", "content": "text"},
            {"step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "DONE", "content": "failed", "exit_code": 2},
        ]
        with tempfile.TemporaryDirectory() as name:
            home = Path(name) / "antigravity"
            home.mkdir()
            cli = AntigravityStore(home.with_name("antigravity-cli"))
            path = cli.destination_path(SID, "")
            cli.write(path, [{"_summary": {"conversation_id": SID, "last_modified_time": "2026-12-30 10:00:00.1234567+02:00"}}, *rows])
            JsonlFile(path).write(rows[:1], overwrite=True)
            store = AntigravityStore(home)
            self.assertEqual([summary.timestamp for summary in store.list()], ["2026-12-30T08:00:00.123Z"])
            calls = [call for message in MessageExtractor().from_session(store.load(SID)) for call in message.tool_calls]
            self.assertEqual([(call.name, call.output, call.is_error) for call in calls], [("run_command", "failed", True), ("view_file", "text", False)])

    def test_folder_names(self) -> None:
        self.assertEqual(encode_factory_cwd(r"d:\work\my app.v2"), "-D-work-my-app.v2")
        self.assertEqual(encode_commandcode_cwd("C:/José & Co/MyApp"), "c-jose-and-co-my-app")
        self.assertEqual(sanitize_claude_cwd("C:\\José"), "C--Jos-")
        long = sanitize_claude_cwd("/" + "a" * 300)
        self.assertRegex(long, r"^-a{199}-[0-9a-z]+$")
        self.assertEqual(codex_filename_timestamp("2026-06-28T04:20:31.629Z"), "2026-06-28T04-20-31")

    def test_freebuff_marks_the_project_so_the_app_finds_it(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
            project = Path(name) / "My Project"
            project.mkdir()
            store = FreebuffStore(Path(name) / "home")
            path = store.destination_path(SID, str(project))
            self.assertFalse((project / ".freebuff").exists(), "planning writes nothing")
            store.write(path, [{"_thread": {"id": SID, "project_path": str(project)}}, {"role": "user", "parts": [{"kind": "text", "text": "hi"}]}])
            marker = (project / ".freebuff" / "project-id").read_text(encoding="utf-8")
            self.assertTrue(path.parent.name.endswith(marker))
            self.assertEqual(json.loads((path.parent / "project.json").read_text(encoding="utf-8"))["projectId"], marker)
            self.assertEqual(store.destination_path(SID, str(project)), path)


class ListingTests(unittest.TestCase):
    def test_record_type_is_the_top_level_type(self) -> None:
        values = [
            {"type": "user", "message": {"type": "x"}},
            {"parentUuid": None, "message": {"content": [{"type": "text"}]}, "type": "assistant", "uuid": "u"},
            {"message": {"type": "inner"}, "n": 1},
            {"message": {"text": '"type":"fake"', "deep": {"type": "a"}}, "type": "system", "tail": {"b": {}}},
            {"text": '{"type":"user"}'},
            {"type": None}, {"type": 3}, [1], "type",
        ]
        for value in values:
            expected = value.get("type") if isinstance(value, dict) and isinstance(value.get("type"), str) else None
            for line in (_dumps(value), json.dumps(value).encode()):
                self.assertEqual(record_type(line), expected, line)
        self.assertIsNone(record_type(b"\0" * 9))

    def test_saved_listing_is_dropped_when_the_file_changes(self) -> None:
        with tempfile.TemporaryDirectory() as name, mock.patch.dict(os.environ, {"LOCALAPPDATA": name}), mock.patch.object(listing_cache, "MIN_BYTES", 1):
            os.environ.pop("UNISESSIONS_NO_CACHE", None)
            home = Path(name) / "pi"
            path = PiStore(home).destination_path(SID, AT, "C:/w")
            records = PiRecordBuilder().build(SID, "C:/w", AT, MESSAGES)
            PiStore(home).write(path, records)
            first = PiStore(home).list()
            with mock.patch("session_sdk.stores.count_records", side_effect=AssertionError("read again")):
                self.assertEqual(PiStore(home).list(), first)
            with path.open("ab") as handle:  # it grows, as a running session does
                handle.write(_dumps(records[-1]) + b"\n")
            with mock.patch("session_sdk.stores.count_records", wraps=count_records) as count:
                self.assertEqual(PiStore(home).list()[0].message_count, first[0].message_count + 1)
            self.assertGreater(count.call_args.args[2], 0, "it reads only the new part")
            PiStore(home).write(path, records[:-1], overwrite=True)
            self.assertEqual(PiStore(home).list()[0].message_count, first[0].message_count - 1)
            for connection in listing_cache._connections.values():
                if connection is not None:
                    connection.close()
            listing_cache._connections.clear()


if __name__ == "__main__":
    unittest.main()
