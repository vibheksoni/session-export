# CLI Reference

The CLI is invoked via `python -m unisessions` or the `unisessions` console script. All commands use system default paths unless overridden.

## Commands

### list

List sessions from a specific provider.

```bash
python -m unisessions list <provider> [--workers N]
```

| Argument | Description |
|---|---|
| `provider` | Required. One of `codex`, `pi`, `opencode`, `claude`, `devin`, `factory`, `windsurf`, `grok`, `freebuff`, `omp`, `commandcode`, `t3`. |
| `--workers N` | Parallel listing workers (default: 1). |

Output is tab-separated: provider, session ID, timestamp, message count, cwd, file path.

### Single-Session Conversion

90 conversion commands, one for each ordered pair of tools, plus 20 T3 Code commands:

```bash
python -m unisessions <source>-to-<target> <session-id> [flags]
```

| Command | Source | Target |
|---|---|---|
| `codex-to-pi` | Codex | Pi |
| `codex-to-opencode` | Codex | OpenCode |
| `codex-to-claude` | Codex | Claude Code |
| `codex-to-devin` | Codex | Devin |
| `codex-to-windsurf` | Codex | Windsurf |
| `codex-to-factory` | Codex | Factory |
| `pi-to-codex` | Pi | Codex |
| `pi-to-opencode` | Pi | OpenCode |
| `pi-to-claude` | Pi | Claude Code |
| `pi-to-devin` | Pi | Devin |
| `pi-to-windsurf` | Pi | Windsurf |
| `pi-to-factory` | Pi | Factory |
| `opencode-to-codex` | OpenCode | Codex |
| `opencode-to-pi` | OpenCode | Pi |
| `opencode-to-claude` | OpenCode | Claude Code |
| `opencode-to-devin` | OpenCode | Devin |
| `opencode-to-windsurf` | OpenCode | Windsurf |
| `opencode-to-factory` | OpenCode | Factory |
| `claude-to-pi` | Claude Code | Pi |
| `claude-to-codex` | Claude Code | Codex |
| `claude-to-opencode` | Claude Code | OpenCode |
| `claude-to-devin` | Claude Code | Devin |
| `claude-to-windsurf` | Claude Code | Windsurf |
| `claude-to-factory` | Claude Code | Factory |
| `devin-to-pi` | Devin | Pi |
| `devin-to-codex` | Devin | Codex |
| `devin-to-opencode` | Devin | OpenCode |
| `devin-to-claude` | Devin | Claude Code |
| `devin-to-windsurf` | Devin | Windsurf |
| `devin-to-factory` | Devin | Factory |
| `windsurf-to-pi` | Windsurf | Pi |
| `windsurf-to-codex` | Windsurf | Codex |
| `windsurf-to-opencode` | Windsurf | OpenCode |
| `windsurf-to-claude` | Windsurf | Claude Code |
| `windsurf-to-devin` | Windsurf | Devin |
| `windsurf-to-factory` | Windsurf | Factory |
| `factory-to-pi` | Factory | Pi |
| `factory-to-codex` | Factory | Codex |
| `factory-to-opencode` | Factory | OpenCode |
| `factory-to-claude` | Factory | Claude Code |
| `factory-to-devin` | Factory | Devin |
| `factory-to-windsurf` | Factory | Windsurf |
| `grok-to-pi` | Grok Build | Pi |
| `pi-to-grok` | Pi | Grok Build |
| `grok-to-codex` | Grok Build | Codex |
| `codex-to-grok` | Codex | Grok Build |
| `grok-to-opencode` | Grok Build | OpenCode |
| `opencode-to-grok` | OpenCode | Grok Build |
| `grok-to-claude` | Grok Build | Claude Code |
| `claude-to-grok` | Claude Code | Grok Build |
| `grok-to-devin` | Grok Build | Devin |
| `devin-to-grok` | Devin | Grok Build |
| `grok-to-factory` | Grok Build | Factory |
| `factory-to-grok` | Factory | Grok Build |
| `grok-to-windsurf` | Grok Build | Windsurf |
| `windsurf-to-grok` | Windsurf | Grok Build |
| `freebuff-to-pi` | Freebuff Desktop | Pi |
| `pi-to-freebuff` | Pi | Freebuff Desktop |
| `freebuff-to-codex` | Freebuff Desktop | Codex |
| `codex-to-freebuff` | Codex | Freebuff Desktop |
| `freebuff-to-opencode` | Freebuff Desktop | OpenCode |
| `opencode-to-freebuff` | OpenCode | Freebuff Desktop |
| `freebuff-to-claude` | Freebuff Desktop | Claude Code |
| `claude-to-freebuff` | Claude Code | Freebuff Desktop |
| `freebuff-to-devin` | Freebuff Desktop | Devin |
| `devin-to-freebuff` | Devin | Freebuff Desktop |
| `freebuff-to-factory` | Freebuff Desktop | Factory |
| `factory-to-freebuff` | Factory | Freebuff Desktop |
| `freebuff-to-windsurf` | Freebuff Desktop | Windsurf |
| `windsurf-to-freebuff` | Windsurf | Freebuff Desktop |
| `freebuff-to-grok` | Freebuff Desktop | Grok Build |
| `grok-to-freebuff` | Grok Build | Freebuff Desktop |
| `omp-to-pi` | OMP | Pi |
| `pi-to-omp` | Pi | OMP |
| `omp-to-codex` | OMP | Codex |
| `codex-to-omp` | Codex | OMP |
| `omp-to-opencode` | OMP | OpenCode |
| `opencode-to-omp` | OpenCode | OMP |
| `omp-to-claude` | OMP | Claude Code |
| `claude-to-omp` | Claude Code | OMP |
| `omp-to-devin` | OMP | Devin |
| `devin-to-omp` | Devin | OMP |
| `omp-to-factory` | OMP | Factory |
| `factory-to-omp` | Factory | OMP |
| `omp-to-windsurf` | OMP | Windsurf |
| `windsurf-to-omp` | Windsurf | OMP |
| `omp-to-grok` | OMP | Grok Build |
| `grok-to-omp` | Grok Build | OMP |
| `omp-to-freebuff` | OMP | Freebuff Desktop |
| `freebuff-to-omp` | Freebuff Desktop | OMP |
| `t3-to-pi` | T3 Code | Pi |
| `t3-to-codex` | T3 Code | Codex |
| `t3-to-opencode` | T3 Code | OpenCode |
| `t3-to-claude` | T3 Code | Claude Code |
| `t3-to-devin` | T3 Code | Devin |
| `t3-to-factory` | T3 Code | Factory |
| `t3-to-windsurf` | T3 Code | Windsurf |
| `t3-to-grok` | T3 Code | Grok Build |
| `t3-to-freebuff` | T3 Code | Freebuff Desktop |
| `t3-to-omp` | T3 Code | OMP |
| `pi-to-t3` | Pi | T3 Code (experimental) |
| `codex-to-t3` | Codex | T3 Code (experimental) |
| `opencode-to-t3` | OpenCode | T3 Code (experimental) |
| `claude-to-t3` | Claude Code | T3 Code (experimental) |
| `devin-to-t3` | Devin | T3 Code (experimental) |
| `factory-to-t3` | Factory | T3 Code (experimental) |
| `windsurf-to-t3` | Windsurf | T3 Code (experimental) |
| `grok-to-t3` | Grok Build | T3 Code (experimental) |
| `freebuff-to-t3` | Freebuff Desktop | T3 Code (experimental) |
| `omp-to-t3` | OMP | T3 Code (experimental) |
| `commandcode-to-pi` | Command Code | Pi |
| `pi-to-commandcode` | Pi | Command Code |
| `commandcode-to-codex` | Command Code | Codex |
| `codex-to-commandcode` | Codex | Command Code |
| `commandcode-to-opencode` | Command Code | OpenCode |
| `opencode-to-commandcode` | OpenCode | Command Code |
| `commandcode-to-claude` | Command Code | Claude Code |
| `claude-to-commandcode` | Claude Code | Command Code |
| `commandcode-to-devin` | Command Code | Devin |
| `devin-to-commandcode` | Devin | Command Code |
| `commandcode-to-factory` | Command Code | Factory |
| `factory-to-commandcode` | Factory | Command Code |
| `commandcode-to-windsurf` | Command Code | Windsurf |
| `windsurf-to-commandcode` | Windsurf | Command Code |
| `commandcode-to-grok` | Command Code | Grok Build |
| `grok-to-commandcode` | Grok Build | Command Code |
| `commandcode-to-freebuff` | Command Code | Freebuff Desktop |
| `freebuff-to-commandcode` | Freebuff Desktop | Command Code |
| `commandcode-to-omp` | Command Code | OMP |
| `omp-to-commandcode` | OMP | Command Code |
| `commandcode-to-t3` | Command Code | T3 Code (experimental) |
| `t3-to-commandcode` | T3 Code | Command Code |

#### Flags

| Flag | Description |
|---|---|
| `session_id` | Positional. The source session ID to convert. |
| `--write` | Write the converted session. Without this, only a plan is printed. |
| `--no-thinking` | Leave reasoning out (default: carried over). Also `UNISESSIONS_NO_THINKING=1`. |
| `--no-tool-calls` | Leave tool calls and their outputs out (default: carried over). Also `UNISESSIONS_NO_TOOL_CALLS=1`. |
| `--overwrite` | Allow replacing an existing destination. Alias for `--on-conflict overwrite`. |
| `--new-id` | Generate a new target session ID instead of preserving the source ID. |
| `--on-conflict {skip,overwrite,fork,update}` | Conflict resolution mode (default: `skip`). |

### codex-to-pi-all

Bulk export all Codex sessions to Pi.

```bash
python -m unisessions codex-to-pi-all [--write] [--workers N] [--on-conflict MODE]
```

### export-all

Bulk export all Codex sessions to one or more targets.

```bash
python -m unisessions export-all --targets pi opencode claude devin factory windsurf grok freebuff omp commandcode [--write] [--workers N] [--on-conflict MODE]
```

| Flag | Description |
|---|---|
| `--targets {pi,opencode,claude,devin,factory,windsurf,grok,freebuff,omp,commandcode} [...]` | Target formats. Default: `pi`. |
| `--write` | Write converted sessions. Without this, prints a dry-run summary. |
| `--workers N` | Parallel workers (default: 8). |
| `--overwrite` | Alias for `--on-conflict overwrite`. |
| `--new-id` | Generate new target session IDs. |
| `--on-conflict {skip,overwrite,fork,update}` | Conflict resolution mode (default: `skip`). |

### to-trace

Export any session as a trace file in HuggingFace STS, OpenAI fine-tuning, or ShareGPT format.

```bash
python -m unisessions to-trace <provider> <session-id> --format <format> [--write] [-o FILE]
```

| Argument | Description |
|---|---|
| `provider` | Source provider: `codex`, `pi`, `opencode`, `claude`, `devin`, `factory`, `windsurf`, `grok`, `freebuff`, `omp`, `commandcode`, `t3`. |
| `session_id` | Session ID to export. |
| `--format` | Trace format: `sts` (default), `openai`, `sharegpt`. |
| `--output`, `-o` | Output file path (required with `--write`). |
| `--write` | Write to file instead of stdout. |

See [Trace Export](traces.md) for format details and SDK usage.

## Conflict Resolution

When a destination file already exists, `--on-conflict` controls behavior:

| Mode | Behavior |
|---|---|
| `skip` (default) | Skip if destination exists. |
| `overwrite` | Replace existing destination with new content. |
| `fork` | Generate a new UUID session ID, preserve old file untouched. |
| `update` | Overwrite only when the source file was modified after the destination was written. |

`--overwrite` is kept as a backward-compatible alias for `--on-conflict overwrite`.

### Change Detection

The `update` mode uses `has_changes()` which reads the source file's head metadata (session ID, timestamp, cwd) and counts source file lines (for JSONL) or messages array length (for OpenCode), then compares against the destination. This avoids the expensive full parse + extract + build cycle. On a 913 MB file with 155K records, this takes <0.1s instead of ~36s.

## Path Override Flags

All commands accept these flags to override system default paths:

| Flag | Default | Description |
|---|---|---|
| `--codex-home` | `<home>/.codex` | Codex home root. |
| `--codex-session-dir` | `<codex-home>/sessions` | Root containing Codex rollout JSONL files. |
| `--pi-agent-home` | `<home>/.pi/agent` | Pi agent home. |
| `--pi-session-dir` | `<pi-agent-home>/sessions` | Root containing Pi session JSONL files. |
| `--pi-dcp-home` | `<home>/.pi-dcp` | Pi DCP home root. |
| `--opencode-data-home` | `%APPDATA%/opencode` | OpenCode data home. |
| `--opencode-session-dir` | `<opencode-data-home>/session-export` | Root containing OpenCode export JSON files. When a session has no export file yet, `opencode session export` is run and cached here. |
| `--claude-home` | `<home>/.claude` | Claude Code home root. |
| `--claude-session-dir` | `<claude-home>/projects` | Root containing Claude Code session JSONL files. |
| `--devin-home` | `%APPDATA%/devin` | Devin home root. |
| `--devin-session-dir` | `<devin-home>/cli/transcripts` | Root containing Devin transcript JSON files. |
| `--windsurf-home` | `<home>/.codeium/windsurf` | Windsurf home root. |
| `--windsurf-session-dir` | `<windsurf-home>/cascade` | Root containing Windsurf Cascade `.pb` files. |
| `--grok-home` | `$GROK_HOME` or `<home>/.grok` | Grok Build home root. |
| `--grok-session-dir` | `<grok-home>/sessions` | Root containing Grok session directories (each with `updates.jsonl` + `summary.json`). |
| `--freebuff-home` | `$FREEBUFF_CONFIG_DIR` or `<home>/.config/freebuff-desktop` | Freebuff Desktop home root. |
| `--t3-home` | `$T3CODE_HOME` or `~/.t3` | T3 Code home. Reads come from `<home>/userdata` (read-only). `*-to-t3` writes need this flag and a new, empty home. |
| `--t3-provider` | `codex` | `*-to-t3` only (experimental). T3 provider the imported thread runs on: `codex`, `claudeAgent`, `opencode`, `pi`, or `grok`. |
| `--freebuff-session-dir` | `<freebuff-home>/projects` | Root containing Freebuff project directories (each with `desktop-v2.db`). |
| `--omp-agent-home` | `<home>/.omp/agent` (see [Paths](paths.md)) | OMP agent dir holding `sessions/`. |
| `--omp-session-dir` | `<omp-agent-home>/sessions` | OMP sessions root holding the per-project folders. |
| `--commandcode-home` | `<home>/.commandcode` (see [Paths](paths.md)) | Command Code data dir holding `projects/`. |
| `--commandcode-session-dir` | `<commandcode-home>/projects` | Command Code projects root holding the per-project folders. |

When a session directory override is provided, the store scans that directory directly instead of the tool's default location. This is useful for testing, custom installations, or working with exported session archives.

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
python -m unisessions codex-to-pi <id> --write --codex-session-dir /backup/codex/sessions --pi-session-dir /backup/pi/sessions
```

## See Also

- [Quick Start](quickstart.md) -- common workflows.
- [Converters](converters.md) -- the converter classes behind each command.
- [Stores](stores.md) -- how path overrides map to store constructors.
