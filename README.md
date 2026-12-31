<div align="center">

<img src="https://raw.githubusercontent.com/vibheksoni/session-export/main/docs/assets/banner.png" alt="UniSessions: convert AI coding sessions between Claude Code, Codex, OpenCode, Pi, Antigravity, Devin, Windsurf, Grok Build, Factory Droid, T3 Code, Freebuff, OMP and Command Code" width="100%">

# UniSessions: convert AI coding agent sessions

**Start in Claude Code, continue in Codex. Or any other pair of 13 AI coding agents.**

[![PyPI](https://img.shields.io/pypi/v/unisessions?logo=pypi&logoColor=white&color=f2a33a)](https://pypi.org/project/unisessions/)
[![Tests](https://github.com/vibheksoni/session-export/actions/workflows/tests.yml/badge.svg)](https://github.com/vibheksoni/session-export/actions/workflows/tests.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776ab?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-5cc8a1)](https://github.com/vibheksoni/session-export/blob/main/LICENSE)
[![Stars](https://img.shields.io/github/stars/vibheksoni/session-export?style=social)](https://github.com/vibheksoni/session-export/stargazers)

[**Documentation**](https://vibheksoni.com/session-export/) · [Quick start](#quick-start) · [Supported agents](#supported-agents) · [MCP server](#let-your-agent-search-past-chats) · [Python SDK](#python-sdk) · [FAQ](#faq)

</div>

```bash
pip install unisessions
```

UniSessions is a Python CLI, SDK and MCP server for the chat histories that AI coding agents keep on your computer.

- **Convert** a session from one agent's format to another's: text, tool calls, outputs, errors, reasoning and compaction summaries.
- **Choose** what to leave out: reasoning, tool outputs, single tools, and more.
- **Search** every past session from your agent through MCP, whichever tool it happened in.
- **Export** sessions as training data for OpenAI fine-tuning, ShareGPT or the HuggingFace trace viewer.

Everything runs locally, and converting is a dry run until you add `--write`.

## Quick start

Find a session, preview the conversion, then write it:

```bash
unisessions list claude
unisessions claude-to-codex <session-id>
unisessions claude-to-codex <session-id> --write
```

Then open it in the other agent, from the same project folder:

```bash
codex resume <session-id>
```

`python -m unisessions` does the same if the `unisessions` command is not on your `PATH`.

## Supported agents

Every agent converts to every other one: 156 commands, all named `<source>-to-<target>`.

| Agent | Name in commands | Read | Write | Where sessions live |
|---|---|:-:|:-:|---|
| [Claude Code](https://docs.anthropic.com/en/docs/claude-code) | `claude` | ✅ | ✅ | JSONL transcripts |
| [OpenAI Codex](https://github.com/openai/codex) (CLI and desktop) | `codex` | ✅ | ✅ | JSONL rollouts, also compressed `.zst` |
| [OpenCode](https://github.com/anomalyco/opencode) 1.x and 2.x | `opencode` | ✅ | ✅ | SQLite. Writes a file for `opencode import` |
| [Pi](https://github.com/earendil-works/pi) | `pi` | ✅ | ✅ | JSONL tree |
| [OMP](https://github.com/can1357/oh-my-pi) (oh-my-pi) | `omp` | ✅ | ✅ | JSONL tree |
| [Factory](https://factory.ai) Droid | `factory` | ✅ | ✅ | JSONL transcripts |
| [Windsurf](https://windsurf.com) Cascade | `windsurf` | ✅ | ✅ | Encrypted protobuf |
| [Grok Build](https://x.ai) and [grok-cli](https://github.com/superagent-ai/grok-cli) | `grok` | ✅ | ✅ | ACP updates, or SQLite |
| [Freebuff](https://freebuff.com) Desktop | `freebuff` | ✅ | ✅ | SQLite per project |
| [Command Code](https://commandcode.ai) | `commandcode` | ✅ | ✅ | JSONL, versions 1 to 3 |
| [Devin](https://devin.ai) CLI and desktop | `devin` | ✅ | ⚠️ | SQLite. Current versions do not list written files |
| Google Antigravity (IDE and CLI) | `antigravity` | ✅ | ⚠️ | JSONL transcripts. Written sessions cannot be resumed |
| [T3 Code](https://t3.codes) | `t3` | ✅ | ⚠️ | SQLite. Writes only to a new, empty home |

⚠️ means the write works but the app only partly supports it. Details are in [Known limits](https://vibheksoni.com/session-export/data-fidelity/#known-limits).

<details>
<summary><b>All 132 commands between the 12 standard agents</b> (T3 Code adds 24)</summary>

<br>

| From \ To | Pi | Codex | OpenCode | Claude | Devin | Factory | Windsurf | Grok | Freebuff | OMP | Command Code | Antigravity |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **Pi** | -- | `pi-to-codex` | `pi-to-opencode` | `pi-to-claude` | `pi-to-devin` | `pi-to-factory` | `pi-to-windsurf` | `pi-to-grok` | `pi-to-freebuff` | `pi-to-omp` | `pi-to-commandcode` | `pi-to-antigravity` |
| **Codex** | `codex-to-pi` | -- | `codex-to-opencode` | `codex-to-claude` | `codex-to-devin` | `codex-to-factory` | `codex-to-windsurf` | `codex-to-grok` | `codex-to-freebuff` | `codex-to-omp` | `codex-to-commandcode` | `codex-to-antigravity` |
| **OpenCode** | `opencode-to-pi` | `opencode-to-codex` | -- | `opencode-to-claude` | `opencode-to-devin` | `opencode-to-factory` | `opencode-to-windsurf` | `opencode-to-grok` | `opencode-to-freebuff` | `opencode-to-omp` | `opencode-to-commandcode` | `opencode-to-antigravity` |
| **Claude** | `claude-to-pi` | `claude-to-codex` | `claude-to-opencode` | -- | `claude-to-devin` | `claude-to-factory` | `claude-to-windsurf` | `claude-to-grok` | `claude-to-freebuff` | `claude-to-omp` | `claude-to-commandcode` | `claude-to-antigravity` |
| **Devin** | `devin-to-pi` | `devin-to-codex` | `devin-to-opencode` | `devin-to-claude` | -- | `devin-to-factory` | `devin-to-windsurf` | `devin-to-grok` | `devin-to-freebuff` | `devin-to-omp` | `devin-to-commandcode` | `devin-to-antigravity` |
| **Factory** | `factory-to-pi` | `factory-to-codex` | `factory-to-opencode` | `factory-to-claude` | `factory-to-devin` | -- | `factory-to-windsurf` | `factory-to-grok` | `factory-to-freebuff` | `factory-to-omp` | `factory-to-commandcode` | `factory-to-antigravity` |
| **Windsurf** | `windsurf-to-pi` | `windsurf-to-codex` | `windsurf-to-opencode` | `windsurf-to-claude` | `windsurf-to-devin` | `windsurf-to-factory` | -- | `windsurf-to-grok` | `windsurf-to-freebuff` | `windsurf-to-omp` | `windsurf-to-commandcode` | `windsurf-to-antigravity` |
| **Grok** | `grok-to-pi` | `grok-to-codex` | `grok-to-opencode` | `grok-to-claude` | `grok-to-devin` | `grok-to-factory` | `grok-to-windsurf` | -- | `grok-to-freebuff` | `grok-to-omp` | `grok-to-commandcode` | `grok-to-antigravity` |
| **Freebuff** | `freebuff-to-pi` | `freebuff-to-codex` | `freebuff-to-opencode` | `freebuff-to-claude` | `freebuff-to-devin` | `freebuff-to-factory` | `freebuff-to-windsurf` | `freebuff-to-grok` | -- | `freebuff-to-omp` | `freebuff-to-commandcode` | `freebuff-to-antigravity` |
| **OMP** | `omp-to-pi` | `omp-to-codex` | `omp-to-opencode` | `omp-to-claude` | `omp-to-devin` | `omp-to-factory` | `omp-to-windsurf` | `omp-to-grok` | `omp-to-freebuff` | -- | `omp-to-commandcode` | `omp-to-antigravity` |
| **Command Code** | `commandcode-to-pi` | `commandcode-to-codex` | `commandcode-to-opencode` | `commandcode-to-claude` | `commandcode-to-devin` | `commandcode-to-factory` | `commandcode-to-windsurf` | `commandcode-to-grok` | `commandcode-to-freebuff` | `commandcode-to-omp` | -- | `commandcode-to-antigravity` |
| **Antigravity** | `antigravity-to-pi` | `antigravity-to-codex` | `antigravity-to-opencode` | `antigravity-to-claude` | `antigravity-to-devin` | `antigravity-to-factory` | `antigravity-to-windsurf` | `antigravity-to-grok` | `antigravity-to-freebuff` | `antigravity-to-omp` | `antigravity-to-commandcode` | -- |

</details>

## Choose what is exported

The full session is carried by default. These switches work on every conversion, on bulk export and on trace export:

| Flag | Environment variable | Leaves out |
|---|---|---|
| `--no-thinking` | `UNISESSIONS_NO_THINKING=1` | Reasoning |
| `--no-tool-calls` | `UNISESSIONS_NO_TOOL_CALLS=1` | Tool calls and their outputs |
| `--no-tool-outputs` | `UNISESSIONS_NO_TOOL_OUTPUTS=1` | Tool outputs. The calls and their arguments stay |
| `--no-compaction` | `UNISESSIONS_NO_COMPACTION=1` | Compaction summaries |
| `--only-tools NAMES` | `UNISESSIONS_ONLY_TOOLS` | Calls to every tool not named |
| `--exclude-tools NAMES` | `UNISESSIONS_EXCLUDE_TOOLS` | Calls to the tools named |
| `--max-tool-output N` | `UNISESSIONS_MAX_TOOL_OUTPUT` | The part of each output after N characters |

`NAMES` is a comma-separated list, and `*` matches any text.

```bash
unisessions claude-to-codex <session-id> --write --exclude-tools "mcp__*" --max-tool-output 2000
```

## Export many sessions at once

```bash
unisessions export-all --source claude --targets codex pi opencode            # dry run
unisessions export-all --source claude --targets codex pi opencode --write
```

`--on-conflict` decides what happens to sessions that already exist: `skip` (default), `overwrite`, `fork` (write under a new ID) or `update` (only when the source is newer).

## Let your agent search past chats

The MCP server gives any MCP client full-text search over your sessions from all 13 agents. Ask your agent how you fixed something last month, even if that was in another tool.

```bash
pip install "unisessions[mcp]"
claude mcp add unisessions -- unisessions-mcp
```

Other clients take the usual JSON:

```json
{
  "mcpServers": {
    "unisessions": { "command": "unisessions-mcp" }
  }
}
```

| Tool | What it does |
|---|---|
| `search_chats` | Finds messages by text, regex or keywords, with filters for agent, folder, role and date |
| `search_sessions` | Finds which sessions were about a topic |
| `list_chats` | Lists sessions, by agent or project |
| `refresh_chats_index`, `index_status` | Update and inspect the local SQLite index |

More in the [MCP server docs](https://vibheksoni.com/session-export/mcp-server/).

## Turn sessions into training data

```bash
unisessions to-trace codex <session-id> --format openai --write -o train.jsonl
```

To share one on HuggingFace, `pip install -U huggingface_hub` and then `hf upload your-username/your-dataset train.jsonl --repo-type dataset`.

| Format | For | Tool calls |
|---|---|:-:|
| `openai` | OpenAI and Azure fine-tuning, HuggingFace TRL | ✅ |
| `sharegpt` | LLaMA-Factory, Axolotl | ✅ |
| `sts` | HuggingFace Hub trace viewer | text only |

Reasoning becomes a `<think>` block. More in the [trace docs](https://vibheksoni.com/session-export/traces/).

## Python SDK

The CLI and MCP server are thin layers over `session_sdk`, which you can use on its own:

```python
from session_sdk import ClaudeStore, ClaudeToCodexConverter, CodexStore, SessionIdFactory, WindowsDefaults

defaults = WindowsDefaults()  # default folders on Windows, macOS and Linux
converter = ClaudeToCodexConverter(
    ClaudeStore(defaults.claude_home), CodexStore(defaults.codex_home), SessionIdFactory()
)

plan = converter.plan("your-session-id")
print(plan.destination, len(plan.records))
converter.write(plan)
```

See the docs for [stores](https://vibheksoni.com/session-export/stores/), [converters](https://vibheksoni.com/session-export/converters/), [search](https://vibheksoni.com/session-export/search/) and [models](https://vibheksoni.com/session-export/models/), and [`examples/`](https://github.com/vibheksoni/session-export/tree/main/examples) for seven scripts.

## Default folders

Each agent's own environment variables are respected, and every folder has a CLI flag such as `--claude-home`. Path flags go before the command.

<details>
<summary><b>Where each agent keeps its sessions</b></summary>

<br>

| Agent | Default Location |
|---|---|
| Codex sessions | `~/.codex/sessions` and `~/.codex/archived_sessions` |
| Pi sessions | `~/.pi/agent/sessions` |
| Pi DCP sidecars | `~/.pi-dcp/sessions` (written by Pi targets) |
| OpenCode data | `~/.local/share/opencode` on every platform, `$XDG_DATA_HOME/opencode`, or `OPENCODE_GLOBAL_DATA_DIR` (read by UniSessions only). Sessions are read from `opencode*.db` there, or from the database `OPENCODE_DB` names |
| Claude Code | `~/.claude/projects` or `CLAUDE_CONFIG_DIR` |
| Devin | `%APPDATA%\devin\cli\sessions.db` on Windows, `~/.config/devin/cli/sessions.db` elsewhere, or under `DEVIN_CONFIG_DIR` |
| Factory | `~/.factory/sessions` or `$FACTORY_HOME_OVERRIDE/sessions` |
| Windsurf Cascade | `~/.codeium/windsurf/cascade/` or `WINDSURF_CONFIG_DIR` |
| Grok Build | `$GROK_HOME/sessions` or `~/.grok/sessions` |
| grok-cli | `~/.grok/grok.db` (grok-cli does not read `GROK_HOME`) |
| Freebuff Desktop | the folder of `$FREEBUFF_DESKTOP_STATE_PATH`, then `projects`, or `~/.config/freebuff-desktop/projects` |
| OMP | `~/.omp/agent/sessions` (or the agent dir of the active profile, `PI_CODING_AGENT_DIR`, or `$XDG_DATA_HOME/omp`) |
| Command Code | `~/.commandcode/projects` (one folder per cwd, named by its lowercase slug) |
| Google Antigravity | `~/.gemini/antigravity/brain` (transcripts) and `~/.gemini/antigravity/conversation_summaries.db` (index), or `ANTIGRAVITY_HOME` |
| T3 Code | `$T3CODE_HOME/userdata` or `~/.t3/userdata` (`statev2.sqlite`, then legacy `state.sqlite`). Writes need an explicit `--t3-home` |

</details>

## Speed

Measured on one Windows PC with about 1,500 sessions, including 14 GB of Claude Code transcripts:

| | Time |
|---|---|
| List every session, first run | about 20 s |
| List every session, later runs | 1.1 s |
| Convert 238 Factory sessions to two formats, 8 workers | 2.1 s |

`pip install "unisessions[fast]"` adds faster JSON and regex libraries.

## Why I built this

I looked for a tool that could convert one AI CLI session into another and found nothing, so I built one.

I also wanted my agent to remember things from my other sessions. If I solved a bug in one project, I wanted to tell it "hey, in that other session I fixed this by doing X" and have it go check and learn from it, instead of me explaining the same thing again.

It is SDK-first so you are not locked into a CLI or MCP. You can build a GUI or whatever you want on top.

## FAQ

**How do I move a Claude Code session to Codex?**

Run `unisessions list claude` to find the ID, then `unisessions claude-to-codex <session-id> --write`, then `codex resume <session-id>` in the same project folder. The other direction is `codex-to-claude`, then `claude --resume <session-id>`.

**Are tool calls and reasoning kept?**

Yes. Tool names, arguments, outputs, error flags and reasoning are carried wherever the target format has a place for them. T3 Code gets them as text. Images are not carried. See [what each format holds](https://vibheksoni.com/session-export/data-fidelity/#format-support).

**Can a conversion damage my original session?**

Source sessions are only read. Nothing is written without `--write`, and existing sessions at the destination are skipped unless you choose otherwise.

**Is anything uploaded?**

No. UniSessions sends no session data anywhere. Its token counter, `tiktoken`, downloads a public vocabulary file the first time it is used. Sessions can contain secrets from your code and terminal, so check them before you share an export.

**Does it run on macOS and Linux?**

Yes, on Python 3.11 or newer. The tests run on Linux and Windows.

**Do apps need to be closed?**

Reading is safe while they run. Close Freebuff or Antigravity before writing to them, because they keep all sessions in a shared database.

## Contributing

Issues and pull requests are welcome, above all for agents that changed their format or are not supported yet.

```bash
git clone https://github.com/vibheksoni/session-export.git
cd session-export
pip install -e ".[mcp,fast]"
python -m unittest discover -s tests
```

The [architecture page](https://vibheksoni.com/session-export/architecture/) explains how the parts fit together.

## Links

[Documentation](https://vibheksoni.com/session-export/) · [PyPI](https://pypi.org/project/unisessions/) · [X/Twitter: @ImVibhek](https://x.com/ImVibhek) · [vibheksoni.com](https://vibheksoni.com/) · [opendoors.wtf](https://opendoors.wtf/)

MIT licensed. Not affiliated with the makers of the agents listed above.
