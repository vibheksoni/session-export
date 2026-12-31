---
description: "Convert AI coding sessions between Claude Code, Codex, OpenCode, Pi, Antigravity, Devin, Windsurf, Grok and more, with tool calls and reasoning. CLI, Python SDK and MCP server."
hide:
  - navigation
  - toc
---

# UniSessions: convert AI coding agent sessions

![UniSessions converts sessions between 13 AI coding agents](assets/banner.png)

Convert AI coding CLI sessions between **Codex**, **Claude Code**, **Pi**,
**OpenCode**, **Devin**, **Factory**, **Windsurf Cascade**, **Grok Build**,
**Freebuff Desktop**, **OMP** (oh-my-pi), **Command Code**, and **Google
Antigravity**. T3 Code threads can be read too. SDK, CLI, MCP chat recall, and
trace export for fine-tuning.

[![PyPI](https://img.shields.io/pypi/v/unisessions?logo=pypi&logoColor=white)](https://pypi.org/project/unisessions/)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue?logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-yellow)]()
[![GitHub stars](https://img.shields.io/github/stars/vibheksoni/session-export?style=social)](https://github.com/vibheksoni/session-export/stargazers)

[:material-download: Install](installation.md){ .md-button .md-button--primary }
[:material-swap-horizontal: Move a session](convert-sessions.md){ .md-button }
[:material-rocket-launch: Quick Start](quickstart.md){ .md-button }
[:material-github: GitHub](https://github.com/vibheksoni/session-export){ .md-button }

---

## Why I built this

I use a lot of AI coding CLIs (Codex, Claude Code, Pi, OpenCode, Devin,
Factory, Windsurf Cascade, Grok Build, Freebuff Desktop, OMP, Command Code,
Antigravity) and wanted to move a session from one tool into another without
losing the useful conversation history.

I looked for a tool that could convert one AI CLI session into another and
found nothing, so I built one.

I also wanted my agent to remember things from my other sessions. Like if I
solved a bug in one project, I wanted to tell it "hey in that other session I
fixed this by doing X" and it would go check and learn from it instead of me
explaining the same thing again.

So this does three things:

- **Move sessions** between the 12 standard providers in any direction, and
  between them and T3 Code (156 directions in total)
- **Export traces** in HuggingFace STS, OpenAI fine-tuning, or ShareGPT
  format for Hub upload or model training
- **Search chat history** across all sessions, providers, and projects so
  your agent can recall what you did before

The project is SDK-first so you can build GUIs or other tools on top. The CLI
and MCP server are just built on top of the SDK.

## Features

### 156 conversion directions

The 12 standard providers convert in every ordered pair: 12 × 11 = 132
directions. T3 Code adds 24 more: 12 `t3-to-<provider>` commands (read) and 12
`<provider>-to-t3` commands (write, experimental). The full list is in the
[CLI Reference](cli.md#single-session-conversion).

### Trace export

Export sessions as training data in three formats:

| Format | Use case |
|---|---|
| `sts` | HuggingFace Hub trace viewer |
| `openai` | OpenAI / Azure fine-tuning JSONL |
| `sharegpt` | LLaMA-Factory, Axolotl, torchtune |

### MCP chat recall

A FastMCP server exposes a SQLite FTS5 full-text search index over all your
parsed session chat history. Your AI agent can search across every session
from every provider to recall past conversations.

### SDK-first

The `session_sdk` package is a standalone library with no CLI dependencies.
Import stores, converters, and the search engine directly in your own Python
projects.

## Quick install

```bash
pip install unisessions
```

With extras:

```bash
pip install "unisessions[mcp,fast]"
```

## One-liner conversion

```bash
python -m unisessions codex-to-pi <session-id> --write
```

## Stats

- **13 providers**: the 12 standard ones above, plus T3 Code (read, and experimental write)
- **156 conversion directions**: 132 among the 12 standard providers, 24 with T3 Code
- **3 trace formats**: HuggingFace STS, OpenAI, ShareGPT
- **203 tests** across 14 test modules
- **MIT licensed**: open source, do whatever

---

[:material-download: Get started](installation.md){ .md-button .md-button--primary }
[:material-book-open: Read the docs](quickstart.md){ .md-button }
