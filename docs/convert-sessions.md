---
description: "Move a Claude Code session to Codex, Codex to Claude Code, or OpenCode to either, and resume it there with its tool calls and reasoning."
---

# Move a session between agents

Each recipe reads the original session without changing it. Run the resume command from the project folder of the session.

Install UniSessions first:

```bash
pip install unisessions
```

## Claude Code to Codex

```bash
unisessions list claude
unisessions claude-to-codex <session-id> --write
codex resume <session-id>
```

## Codex to Claude Code

```bash
unisessions list codex
unisessions codex-to-claude <session-id> --write
claude --resume <session-id>
```

## Claude Code or Codex to OpenCode

OpenCode keeps sessions in a database, so UniSessions writes a file for OpenCode to import. The path is printed as `destination`.

```bash
unisessions claude-to-opencode <session-id> --write
opencode import <path-to-json>            # OpenCode 1.x
opencode session import <path-to-json>    # OpenCode 2.x
```

## OpenCode to Claude Code or Codex

```bash
unisessions list opencode
unisessions opencode-to-claude <session-id> --write
unisessions opencode-to-codex <session-id> --write
```

## Any agent to Pi

```bash
unisessions claude-to-pi <session-id> --write
pi --session <session-id>
```

## Google Antigravity to another agent

Sessions of the IDE and the CLI are both listed.

```bash
unisessions list antigravity
unisessions antigravity-to-claude <session-id> --write
```

## Make the session smaller

A long session can be more than the new agent's model takes in. Leave parts out:

```bash
unisessions claude-to-codex <session-id> --write --max-tool-output 2000 --no-thinking
```

All switches are in the [CLI reference](cli.md#content-switches). What each format can hold is in [Data Fidelity](data-fidelity.md#format-support).
