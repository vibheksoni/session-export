---
description: "Python converters between AI coding agent session formats."
---

# Converters

Converters transform sessions between formats. Each converter pairs a source store with a target store, extracts messages via `MessageExtractor`, builds target-format records via a format-specific builder, and produces a `ConversionPlan`.

## Naming and Constructors

Each direction has a class named `<Source>To<Target>Converter`, for example `CodexToPiConverter` or `AntigravityToClaudeConverter`. A few targets use one generic class for every source:

- `ToOmpConverter` for OMP targets.
- `ToCommandCodeConverter` for Command Code targets.
- `ToT3Converter` for T3 Code targets (experimental).

Constructor arguments depend on the target:

| Target | Constructor |
|---|---|
| Pi | `(source_store, pi_store, dcp_store, id_factory)`. Pi needs the DCP sidecar store. |
| Any other standard provider | `(source_store, target_store, id_factory)` |
| OMP (`ToOmpConverter`) | `(source_store, omp_store, id_factory)` |
| Command Code (`ToCommandCodeConverter`) | `(source_store, commandcode_store, id_factory)` |
| T3 Code (`ToT3Converter`) | `(source_store, t3_store, id_factory, provider)`. `provider` is one of `T3_PROVIDER_DRIVERS`: `codex`, `claudeAgent`, `opencode`, `pi`, `grok`. |

The source store is `T3Store` for `T3To<Target>Converter` classes. The `ToOmp`, `ToCommandCode`, and `ToT3` converters accept any source.

```python
from session_sdk import CodexStore, CodexToPiConverter, PiDcpStore, PiStore, SessionIdFactory, WindowsDefaults

defaults = WindowsDefaults()
converter = CodexToPiConverter(
    CodexStore(defaults.codex_home),
    PiStore(defaults.pi_agent_home),
    PiDcpStore(defaults.pi_dcp_home),
    SessionIdFactory(preserve_ids=True),
)
```

## Common Interface

Every converter implements three methods:

```python
def plan(self, session_id: str, *, target_id: str | None = None) -> ConversionPlan: ...
def has_changes(self, session_id: str) -> bool: ...
def write(self, plan: ConversionPlan, *, overwrite: bool = False) -> None: ...
```

### plan(session_id, *, target_id=None)

Loads the source session, extracts text messages, builds target-format records, and returns a `ConversionPlan`. The `target_id` parameter is keyword-only and enables forking with a new session ID while preserving the old destination file.

### has_changes(session_id)

Fast change detection without a full JSON parse. Reads the source file's head metadata (via `_read_head_meta`) to get session ID, timestamp, and cwd, then counts source file lines (for JSONL) or messages array length (for OpenCode) and compares against the destination. Returns `True` if the destination does not exist or record counts differ. The T3 converter compares message counts instead.

The CLI does not call this method. Its `--on-conflict update` compares file modification times. See [CLI Reference](cli.md#change-detection).

### write(plan, overwrite=False)

Writes the plan's records to the destination path. For Pi-bound converters, also writes DCP sidecar files listed in `plan.services`.

## ConversionPlan

```python
@dataclass(frozen=True, slots=True)
class ConversionPlan:
    source: NativeSession       # the loaded source session
    destination: Path           # target file path
    records: list[JsonObject]   # target-format records to write
    services: tuple[Path, ...]  # DCP sidecar paths (Pi targets only)
```

## Converter Matrix

Each cell is the converter class for that pair, shown without the `Converter` suffix. `ToOmp` and `ToCommandCode` are the generic classes described above. The 12 standard providers have 132 converters. The T3 converters (`T3To<Target>` and `ToT3`) are listed under [T3 Code](#t3-code-converters).

| Source \ Target | Pi | Codex | OpenCode | Claude | Devin | Factory | Windsurf | Grok | Freebuff | OMP | Command Code | Antigravity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Codex** | CodexToPi | -- | CodexToOpenCode | CodexToClaude | CodexToDevin | CodexToFactory | CodexToWindsurf | CodexToGrok | CodexToFreebuff | ToOmp | ToCommandCode | CodexToAntigravity |
| **Pi** | -- | PiToCodex | PiToOpenCode | PiToClaude | PiToDevin | PiToFactory | PiToWindsurf | PiToGrok | PiToFreebuff | ToOmp | ToCommandCode | PiToAntigravity |
| **OpenCode** | OpenCodeToPi | OpenCodeToCodex | -- | OpenCodeToClaude | OpenCodeToDevin | OpenCodeToFactory | OpenCodeToWindsurf | OpenCodeToGrok | OpenCodeToFreebuff | ToOmp | ToCommandCode | OpenCodeToAntigravity |
| **Claude** | ClaudeToPi | ClaudeToCodex | ClaudeToOpenCode | -- | ClaudeToDevin | ClaudeToFactory | ClaudeToWindsurf | ClaudeToGrok | ClaudeToFreebuff | ToOmp | ToCommandCode | ClaudeToAntigravity |
| **Devin** | DevinToPi | DevinToCodex | DevinToOpenCode | DevinToClaude | -- | DevinToFactory | DevinToWindsurf | DevinToGrok | DevinToFreebuff | ToOmp | ToCommandCode | DevinToAntigravity |
| **Factory** | FactoryToPi | FactoryToCodex | FactoryToOpenCode | FactoryToClaude | FactoryToDevin | -- | FactoryToWindsurf | FactoryToGrok | FactoryToFreebuff | ToOmp | ToCommandCode | FactoryToAntigravity |
| **Windsurf** | WindsurfToPi | WindsurfToCodex | WindsurfToOpenCode | WindsurfToClaude | WindsurfToDevin | WindsurfToFactory | -- | WindsurfToGrok | WindsurfToFreebuff | ToOmp | ToCommandCode | WindsurfToAntigravity |
| **Grok** | GrokToPi | GrokToCodex | GrokToOpenCode | GrokToClaude | GrokToDevin | GrokToFactory | GrokToWindsurf | -- | GrokToFreebuff | ToOmp | ToCommandCode | GrokToAntigravity |
| **Freebuff** | FreebuffToPi | FreebuffToCodex | FreebuffToOpenCode | FreebuffToClaude | FreebuffToDevin | FreebuffToFactory | FreebuffToWindsurf | FreebuffToGrok | -- | ToOmp | ToCommandCode | FreebuffToAntigravity |
| **OMP** | OmpToPi | OmpToCodex | OmpToOpenCode | OmpToClaude | OmpToDevin | OmpToFactory | OmpToWindsurf | OmpToGrok | OmpToFreebuff | -- | ToCommandCode | OmpToAntigravity |
| **Command Code** | CommandCodeToPi | CommandCodeToCodex | CommandCodeToOpenCode | CommandCodeToClaude | CommandCodeToDevin | CommandCodeToFactory | CommandCodeToWindsurf | CommandCodeToGrok | CommandCodeToFreebuff | ToOmp | -- | CommandCodeToAntigravity |
| **Antigravity** | AntigravityToPi | AntigravityToCodex | AntigravityToOpenCode | AntigravityToClaude | AntigravityToDevin | AntigravityToFactory | AntigravityToWindsurf | AntigravityToGrok | AntigravityToFreebuff | ToOmp | ToCommandCode | -- |

### T3 Code converters

- `T3To<Target>Converter` for the 12 reads: `T3ToPiConverter`, `T3ToCodexConverter`, ..., `T3ToAntigravityConverter`. Each takes `(t3_store, target_store, id_factory)` (`(t3_store, pi_store, dcp_store, id_factory)` for Pi).
- `ToT3Converter(source_store, t3_store, id_factory, provider)` for the 12 experimental writes. It writes into a new T3 home only. See [Stores](stores.md#writing-into-t3-experimental).

## MessageExtractor

All converters share a single `MessageExtractor` instance that extracts `TextMessage` objects from any source format. `from_session(session)` dispatches on `session.provider`.

| Method | Source Format |
|---|---|
| `from_codex(session)` | Codex rollout JSONL (old flat + new wrapped) |
| `from_pi(session)` | Pi session JSONL |
| `from_omp(session)` | OMP session JSONL (active branch only; see [Stores](stores.md#reading)) |
| `from_commandcode(session)` | Command Code JSONL, versions 1 to 3 (active branch) |
| `from_opencode(session)` | OpenCode export JSON |
| `from_claude(session)` | Claude Code session JSONL |
| `from_devin(session)` | Devin ATIF transcript JSON |
| `from_factory(session)` | Factory JSONL transcript |
| `from_windsurf(session)` | Windsurf Cascade encrypted protobuf |
| `from_grok(session)` | Grok Build ACP `updates.jsonl` (streamed chunks grouped by `messageId`) |
| `from_freebuff(session)` | Freebuff Desktop per-project SQLite (`threads` + `messages` rows; only `kind="text"` parts) |
| `from_antigravity(session)` | Antigravity transcript JSONL (`brain/<id>/.system_generated/logs/transcript.jsonl`) |
| `from_t3(session)` | T3 Code thread rows |
| `from_session(session)` | Dispatches to one of the above by `session.provider` |

### Role Mapping

The extractor maps `developer` and `system` to `user` (`MessageExtractor._ROLE_MAP`). Pi has no `system` role and drops such messages from its LLM context, so mapping them to `user` keeps them visible.

### Contextual Message Detection

Codex injects contextual messages (developer permissions, AGENTS.md instructions, environment context, skills, plugins). The extractor detects them with 25 marker patterns (`MessageExtractor._CONTEXTUAL_MARKERS`) and marks them `is_contextual=True`. Devin and Windsurf have their own marker sets. Builders skip contextual messages during export to prevent payload overflow in target tools.

### Compaction Extraction

These sources set `is_compaction=True` on the summary they read:

| Source | Detection |
|---|---|
| Codex | `compacted` records with `payload.message` as summary text. `replacement_history` items also extracted. |
| Pi | `compaction` entries with `summary` field. |
| OMP | `compaction` entries with `summary` field on the active branch. |
| Command Code | `compaction` entries, and user messages flagged `isSummary`. |
| OpenCode | Assistant messages with `summary=True`. `CompactionPart` entries filtered. |
| Claude | `system` records with `subtype="compact_boundary"` or messages with `isCompactSummary=True`. |
| Windsurf | Checkpoint steps (field 30) in `CortexTrajectory` protobuf. |
| Antigravity | `CHECKPOINT` rows whose content starts with `# Resuming from a compaction`. |

Devin, Factory, Grok, Freebuff, and T3 extractors do not set the compaction flag when they read. Their transcripts are read as plain messages. For how each target writes compaction, see [Data Fidelity](data-fidelity.md#compaction-summaries).

## Record Builders

Each target has a record builder that turns `TextMessage` rows into the target's records. Builders are used by the converters and are exported from `session_sdk.converters`.

### PiRecordBuilder

Builds Pi session JSONL with:
- Session header (`type: "session"`, `version: 3`)
- Append-only tree entries with sequential hex IDs (`f"{n:08x}"`)
- Compaction entries with `firstKeptEntryId`, `tokensBefore`, `fromHook=True`
- Assistant messages with `usage` (input, output, cacheRead, cacheWrite, reasoning, totalTokens, cost)
- Token estimation via `TokenEstimator` (tiktoken with char-based fallback)

### CodexRecordBuilder

Builds Codex rollout JSONL with:
- `session_meta` record (id, timestamp, cwd, originator, model_provider)
- `response_item` records with `payload.type="message"` and `content` array
- `compacted` records with `payload.message` as summary

### OpenCodeExportBuilder

Builds OpenCode export JSON with:
- `info` block (id, slug, projectID, directory, title, version, time)
- Messages with `info` and `parts` arrays
- Compaction as user message with `CompactionPart` + assistant message with `summary=True`
- OpenCode-style IDs via `opencode_id("msg"/"prt", timestamp)`

### ClaudeRecordBuilder

Builds Claude Code session JSONL with:
- `user` and `assistant` type records with `message`, `uuid`, `parentUuid`
- Compaction as `system` record with `subtype="compact_boundary"`
- UUID v4 for entry IDs

### DevinRecordBuilder and FactoryRecordBuilder

- `DevinRecordBuilder` builds an ATIF transcript. A compaction becomes a `system` step with `extra.compaction`.
- `FactoryRecordBuilder` builds a JSONL transcript with a session header, and writes thinking blocks in the Claude Code shape. Compaction messages are skipped.

### WindsurfRecordBuilder

Builds Windsurf Cascade encrypted protobuf `.pb` files with:
- `CortexTrajectory` protobuf with repeated `CortexTrajectoryStep` messages
- User input steps (field 19) for user messages
- Planner response steps (field 20) for assistant messages
- Checkpoint steps (field 30) for compaction summaries
- AES-256-GCM encryption using the hardcoded Windsurf key
- Requires the `cryptography` package for encryption

### GrokRecordBuilder

Builds Grok Build ACP session records with:
- One `session/update` envelope per message (`{timestamp, method, params: {sessionId, update}}`)
- Full-text `ContentChunk` payloads (`content: {type: "text", text}`), with no chunk splitting needed for import
- A leading `{"_summary": {...}}` marker record carrying flattened metadata that `GrokStore.write` turns into `summary.json`
- Compaction summaries imported as `user_message_chunk` so the conversation stays readable in Grok's TUI

### FreebuffRecordBuilder

Builds Freebuff Desktop records (SQLite rows) with:
- A leading `{"_thread": {...}}` metadata record (id, project_id, project_path, title, status, model, created_at/updated_at)
- One `{"seq", "role", "parts", "ts"}` record per message; `parts` is a `[{"kind": "text", "text": ...}]` array
- Compaction summaries prefixed with `[compaction summary]`
- `FreebuffStore.write` persists the records into a project `desktop-v2.db` (`projects`/`threads`/`messages` tables) plus `project.json`

### OmpRecordBuilder

Builds OMP session JSONL with:
- A 256-byte `title` slot (`omp_title_slot`) and a `session` header (`version: 3`)
- One `message` entry per user or assistant message, each the child of the previous one
- Compaction as a `compaction` entry whose `firstKeptEntryId` is its own id
- Source provider/model/api on assistant messages when known (else `session-export` / `imported` / `openai-completions`); zero token usage
- A final `custom` entry `foreign_session_import` recording the source

### CommandCodeRecordBuilder

Builds Command Code version 3 JSONL with:
- A `session` header, a `session_info` entry with the title, and a `model_change` entry when the model has a provider prefix
- One `message` entry per turn. Assistant turns hold `thinking`, `text`, and `tool_use` blocks. Tool results follow as one user message of `tool_result` blocks
- Compaction as a `compaction` entry whose `firstKeptEntryId` is its own id
- A final `custom` entry `foreign_session_import` recording the source

### AntigravityRecordBuilder

Builds Antigravity transcript rows, preceded by a `{"_summary": {...}}` record that `AntigravityStore.write` uses for the `conversation_summaries.db` row:
- `USER_INPUT` rows for user messages, and `PLANNER_RESPONSE` rows for assistant messages, with `thinking` and `tool_calls` when present, and one result row per call
- `CHECKPOINT` rows for compaction summaries, starting with `# Resuming from a compaction`
- Tool calls are not written
- The constructor's `model` argument is the default model name for rows that have none

The authoritative `conversations/<id>.db` protobuf is not produced. See [Stores](stores.md#antigravitystore).

### T3RecordBuilder

Builds the thread records for a T3 Code legacy database. It takes the T3 `provider` name (`codex`, `claudeAgent`, `opencode`, `pi`, or `grok`). Reasoning, tool calls and outputs are written as text, because T3 imports only messages. Compaction summaries become assistant messages.

## See Also

- [Models](models.md): `ConversionPlan`, `TextMessage`, `NativeSession`.
- [Stores](stores.md): source and target store classes.
- [CLI Reference](cli.md): how converters are invoked from the command line.
- [Trace Export](traces.md): trace format builders that consume the same TextMessage stream.
