---
description: "Every UniSessions command and flag: 156 session conversions, bulk export, trace export and content switches."
---

# CLI Reference

The CLI is invoked with `python -m unisessions`. All commands use system default paths unless overridden. Global path flags go before the subcommand:

```bash
python -m unisessions --codex-session-dir <dir> list codex
```

## Commands

| Command | Purpose |
|---|---|
| `list <provider>` | List sessions from one provider |
| `<source>-to-<target> <session-id>` | Convert one session (156 commands) |
| `codex-to-pi-all` | Bulk export all Codex sessions to Pi |
| `export-all --targets ...` | Bulk export all sessions of a provider to several targets |
| `to-trace <provider> <session-id>` | Export one session as a trace file |

Provider names: `codex`, `pi`, `opencode`, `claude`, `devin`, `factory`, `windsurf`, `grok`, `freebuff`, `omp`, `commandcode`, `antigravity`, `t3`.

### list

List sessions from a specific provider.

```bash
python -m unisessions list <provider> [--workers N]
```

| Argument | Description |
|---|---|
| `provider` | Required. One of the 13 provider names above. |
| `--workers N` | Parallel listing workers (default: 8). |

Output is tab-separated: provider, session ID, timestamp, message count, cwd, file path.

### Single-Session Conversion

```bash
python -m unisessions <source>-to-<target> <session-id> [flags]
```

There are 156 conversion commands:

- 132 among the 12 standard providers (`codex`, `pi`, `opencode`, `claude`, `devin`, `factory`, `windsurf`, `grok`, `freebuff`, `omp`, `commandcode`, `antigravity`), one for each ordered pair.
- 12 `t3-to-<target>` commands that read T3 Code threads.
- 12 `<source>-to-t3` commands that write into a T3 Code home (experimental).

| Source | Targets (command is `<source>-to-<target>`) |
|---|---|
| `codex` | pi, opencode, claude, devin, factory, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `pi` | codex, opencode, claude, devin, factory, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `opencode` | codex, pi, claude, devin, factory, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `claude` | pi, codex, opencode, devin, factory, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `devin` | pi, codex, opencode, claude, factory, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `factory` | pi, codex, opencode, claude, devin, windsurf, grok, freebuff, omp, commandcode, antigravity, t3 |
| `windsurf` | pi, codex, opencode, claude, devin, factory, grok, freebuff, omp, commandcode, antigravity, t3 |
| `grok` | pi, codex, opencode, claude, devin, factory, windsurf, freebuff, omp, commandcode, antigravity, t3 |
| `freebuff` | pi, codex, opencode, claude, devin, factory, windsurf, grok, omp, commandcode, antigravity, t3 |
| `omp` | pi, codex, opencode, claude, devin, factory, windsurf, grok, freebuff, commandcode, antigravity, t3 |
| `commandcode` | pi, codex, opencode, claude, devin, factory, windsurf, grok, freebuff, omp, antigravity, t3 |
| `antigravity` | pi, codex, opencode, claude, devin, factory, windsurf, grok, freebuff, omp, commandcode, t3 |
| `t3` | pi, codex, opencode, claude, devin, factory, windsurf, grok, freebuff, omp, commandcode, antigravity |

Examples:

```bash
python -m unisessions codex-to-pi <session-id>            # dry run
python -m unisessions codex-to-pi <session-id> --write
python -m unisessions antigravity-to-codex <session-id> --write
python -m unisessions --t3-home C:\new-t3-home pi-to-t3 <session-id> --write --t3-provider codex
```

#### Flags

| Flag | Description |
|---|---|
| `session_id` | Positional. The source session ID to convert. |
| `--write` | Write the converted session. Without this, only a plan is printed. |
| [Content switches](#content-switches) | Leave out reasoning, tool calls, outputs, single tools, or compaction summaries. |
| `--overwrite` | Allow replacing an existing destination. Same as `--on-conflict overwrite`. |
| `--new-id` | Generate a new target session ID instead of preserving the source ID. |
| `--on-conflict {skip,overwrite,fork,update}` | Conflict resolution mode (default: `skip`). |
| `--t3-provider {codex,claudeAgent,opencode,pi,grok}` | `*-to-t3` only (experimental). T3 provider the imported thread runs on (default: `codex`). |

For `*-to-t3` commands, `--t3-home` (a global flag) is required with `--write`. The command exits with status 2 without it. See [Stores](stores.md#writing-into-t3-experimental).

#### Content switches

Everything is carried by default. These work on every conversion, on the bulk commands, and on `to-trace`. A flag adds to its environment variable.

| Flag | Environment variable | Leaves out |
|---|---|---|
| `--no-thinking` | `UNISESSIONS_NO_THINKING=1` | Reasoning |
| `--no-tool-calls` | `UNISESSIONS_NO_TOOL_CALLS=1` | Tool calls and their outputs |
| `--no-tool-outputs` | `UNISESSIONS_NO_TOOL_OUTPUTS=1` | Tool outputs. The calls and their arguments stay |
| `--no-compaction` | `UNISESSIONS_NO_COMPACTION=1` | Compaction summaries |
| `--only-tools NAMES` | `UNISESSIONS_ONLY_TOOLS` | Calls to every tool not named |
| `--exclude-tools NAMES` | `UNISESSIONS_EXCLUDE_TOOLS` | Calls to the tools named |
| `--max-tool-output N` | `UNISESSIONS_MAX_TOOL_OUTPUT` | The part of each output after N characters |

`NAMES` is a comma-separated list. Upper and lower case are the same, and `*` matches any text, as in `--exclude-tools "mcp__*,web*"`.

### codex-to-pi-all

Bulk export all Codex sessions to Pi.

```bash
python -m unisessions codex-to-pi-all [--write] [--workers N] [--on-conflict MODE]
```

### export-all

Bulk export all sessions of one provider to one or more targets. `--source` names the provider (default: `codex`). It can be any of the 13. T3 Code cannot be a target here.

With more than 16 sessions the work runs in `--workers` separate processes. Freebuff and Antigravity targets use threads, because each keeps its sessions in one shared database. Sessions over 200 MB run one at a time at the end, to limit memory use.

```bash
python -m unisessions export-all [--source PROVIDER] --targets pi opencode claude devin factory windsurf grok freebuff antigravity omp commandcode [--write] [--workers N] [--on-conflict MODE]
```

| Flag | Description |
|---|---|
| `--targets {pi,opencode,claude,devin,factory,windsurf,grok,freebuff,antigravity,omp,commandcode} [...]` | Target formats. Default: `pi`. Codex is always the source. |
| `--write` | Write converted sessions. Without this, prints a dry-run summary. |
| `--workers N` | Parallel workers (default: 8). |
| `--overwrite` | Same as `--on-conflict overwrite`. |
| `--new-id` | Generate new target session IDs. |
| `--on-conflict {skip,overwrite,fork,update}` | Conflict resolution mode (default: `skip`). |

`codex-to-pi-all` takes the same flags, with Pi as the only target.

### to-trace

Export any session as a trace file in HuggingFace STS, OpenAI fine-tuning, or ShareGPT format.

```bash
python -m unisessions to-trace <provider> <session-id> [--format <format>] [--write -o FILE] [content switches]
```

| Argument | Description |
|---|---|
| `provider` | Source provider. One of the 13 provider names above. |
| `session_id` | Session ID to export. |
| `--format {sts,openai,sharegpt}` | Trace format (default: `sts`). |
| `--output`, `-o` | Output file path. |
| `--write` | Write to the `-o` file. |
| [Content switches](#content-switches) | Leave parts out of the trace. |

To write a file, pass both `--write` and `-o FILE`. Without `--write`, the trace goes to stdout, even when `-o` is given.

See [Trace Export](traces.md) for format details and SDK usage.

## Conflict Resolution

When a destination file already exists, `--on-conflict` controls behavior:

| Mode | Behavior |
|---|---|
| `skip` (default) | Skip if destination exists. |
| `overwrite` | Replace existing destination with new content. |
| `fork` | Generate a new UUID session ID, preserve old file untouched. |
| `update` | Overwrite only when the source was modified after the destination was written. |

`--overwrite` is the same as `--on-conflict overwrite`.

### Change Detection

`update` compares file modification times. It overwrites the destination when the source's time is newer. For a session stored inside a database, the database file's time is used. The CLI does not call the converters' `has_changes()` method. That method is for SDK callers. It compares record counts (JSONL line counts, OpenCode message counts, T3 message counts) and is described in [Converters](converters.md#common-interface).

## Path Override Flags

All commands accept these flags. Each one replaces a default location. Defaults are shown with `<home>` for the user's home directory.

| Flag | Default | Description |
|---|---|---|
| `--codex-home` | `<home>/.codex` | Codex home root. |
| `--codex-session-dir` | `<codex-home>/sessions` and `<codex-home>/archived_sessions` | Root containing Codex rollout JSONL files. When set, only that directory is scanned. |
| `--pi-agent-home` | `<home>/.pi/agent` | Pi agent home. |
| `--pi-session-dir` | `<pi-agent-home>/sessions` | Root containing Pi session JSONL files. |
| `--pi-dcp-home` | `<home>/.pi-dcp` | Pi DCP sidecar home. Written by Pi targets. |
| `--opencode-data-home` | `OPENCODE_GLOBAL_DATA_DIR`, else `$XDG_DATA_HOME/opencode`, else `~/.local/share/opencode` | OpenCode data home, which holds `opencode*.db`. |
| `--opencode-session-dir` | `<opencode-data-home>/session-export` | Root containing OpenCode export JSON files. When set, sessions are read only from here, not from the database. |
| `--claude-home` | `CLAUDE_CONFIG_DIR`, else `<home>/.claude` | Claude Code home root. |
| `--claude-session-dir` | `<claude-home>/projects` | Root containing Claude Code session JSONL files. |
| `--devin-home` | `DEVIN_CONFIG_DIR`, else `%APPDATA%\devin` on Windows | Devin home root. |
| `--devin-session-dir` | `<devin-home>/cli/transcripts` | Root containing Devin transcript JSON files. |
| `--factory-home` | `FACTORY_HOME_OVERRIDE`, else `<home>/.factory` | Factory home root. |
| `--factory-session-dir` | `<factory-home>/sessions` | Root containing Factory JSONL transcript files. |
| `--windsurf-home` | `WINDSURF_CONFIG_DIR`, else `<home>/.codeium/windsurf` | Windsurf home root. |
| `--windsurf-session-dir` | `<windsurf-home>/cascade` | Root containing Windsurf Cascade `.pb` files. |
| `--grok-home` | `GROK_HOME`, else `<home>/.grok` | Grok Build home root. grok-cli's `grok.db` is read here too, except that a home taken from `GROK_HOME` uses `~/.grok/grok.db`, as grok-cli does. |
| `--grok-session-dir` | `<grok-home>/sessions` | Root containing Grok session directories (each with `updates.jsonl` + `summary.json`). |
| `--freebuff-home` | the folder of `FREEBUFF_DESKTOP_STATE_PATH`, else `<home>/.config/freebuff-desktop` | Freebuff Desktop home root. |
| `--freebuff-session-dir` | `<freebuff-home>/projects` | Root containing Freebuff project directories (each with `desktop-v2.db`). |
| `--antigravity-home` | `ANTIGRAVITY_HOME`, else `<home>/.gemini/antigravity` | Google Antigravity home root. |
| `--antigravity-session-dir` | `<antigravity-home>/brain` | Root holding `<id>/.system_generated/logs/` transcripts. |
| `--t3-home` | `T3CODE_HOME`, else `<home>/.t3` | T3 Code home. Reads come from `<home>/userdata` (read-only). `*-to-t3` writes need this flag and a new, empty home. |
| `--omp-agent-home` | Resolved like omp, usually `<home>/.omp/agent` (see [Paths](paths.md)) | OMP agent dir holding `sessions/`. |
| `--omp-session-dir` | `<omp-agent-home>/sessions` | OMP sessions root holding the per-project folders. |
| `--commandcode-home` | `<home>/.commandcode` | Command Code data dir holding `projects/`. |
| `--commandcode-session-dir` | `<commandcode-home>/projects` | Command Code projects root holding the per-project folders. |

The MCP server does not take these flags. It uses the defaults and the environment variables above. See [MCP Server](mcp-server.md).

## Examples

### List with parallel workers

```bash
python -m unisessions list codex --workers 4
```

### Convert with fork

```bash
python -m unisessions codex-to-pi 01234567-89ab-cdef-0123-456789abcdef --write --on-conflict fork
```

### Bulk export with update mode

```bash
python -m unisessions export-all --write --targets pi opencode --on-conflict update --workers 16
```

### Convert with custom paths

```bash
python -m unisessions --codex-session-dir /backup/codex/sessions --pi-session-dir /backup/pi/sessions codex-to-pi <id> --write
```

### Export a trace

```bash
python -m unisessions to-trace antigravity <session-id> --format openai --write -o train.jsonl
```

## See Also

- [Quick Start](quickstart.md): common workflows.
- [Converters](converters.md): the converter classes behind each command.
- [Stores](stores.md): how path overrides map to store constructors.
