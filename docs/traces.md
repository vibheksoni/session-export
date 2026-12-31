---
description: "Export Claude Code, Codex and other agent sessions as OpenAI fine-tuning, ShareGPT or HuggingFace trace files."
---

# Trace Export

UniSessions can export any session from any supported provider into three
standard trace formats used for HuggingFace Hub upload, model fine-tuning,
and training data preparation.

## Supported Trace Formats

### 1. STS-Format (HuggingFace Session Trace Simple Format)

The official HuggingFace Hub trace viewer format. JSONL with a session
header line followed by message lines. Upload the resulting `.jsonl` to a
HuggingFace Dataset or Storage Bucket to open it in the trace viewer. Text only:
the format has no tool events, so tool calls are left out.

```jsonl
{"type":"session","harness":"codex","id":"abc123","cwd":"/project"}
{"type":"message","message":{"role":"user","content":"Fix the bug"}}
{"type":"message","message":{"role":"assistant","content":"Looking at it","timestamp":1719900000000,"model":"gpt-4o"}}
```

Spec: <https://huggingface.co/docs/hub/session-traces-format>

### 2. OpenAI Fine-tuning Format

Standard `{"messages": [...]}` JSONL, one conversation per line. Compatible with
OpenAI, Azure OpenAI, and HuggingFace TRL fine-tuning pipelines. An assistant turn
that called tools carries `tool_calls`, and each result follows as a `role: tool`
message with the matching `tool_call_id`. Reasoning is a `<think>...</think>` block
at the start of the assistant content.

```jsonl
{"messages":[{"role":"user","content":"Fix the bug"},{"role":"assistant","content":null,"tool_calls":[{"id":"c1","type":"function","function":{"name":"bash","arguments":"{\"command\": \"ls\"}"}}]},{"role":"tool","tool_call_id":"c1","content":"a.txt"},{"role":"assistant","content":"Looking at it"}]}
```

Spec: <https://platform.openai.com/docs/guides/fine-tuning>

### 3. ShareGPT Format

Community standard `{"conversations": [{"from": ..., "value": ...}]}` JSONL, the
form LLaMA-Factory reads. Role mapping: `user` -> `human`, `assistant` -> `gpt`,
`system` -> `system`. Each tool call is a `function_call` turn (JSON with `name` and
`arguments`), and each result is an `observation` turn. LLaMA-Factory expects human and
observation turns at odd positions and gpt and function_call turns at even positions.

```jsonl
{"conversations":[{"from":"human","value":"Fix the bug"},{"from":"function_call","value":"{\"name\": \"bash\", \"arguments\": {\"command\": \"ls\"}}"},{"from":"observation","value":"a.txt"},{"from":"gpt","value":"Looking at it"}]}
```

Leave parts out with the [content switches](cli.md#content-switches). See
[Options](https://github.com/vibheksoni/session-export/blob/main/README.md#options-tool-calls-and-thinking).

## Compaction and Context

Compaction summaries are written as `system` messages with a `[compaction summary]` prefix (`system` in ShareGPT), so they show in the trace viewer and mark context boundaries.

Contextual messages (system prompts, environment info, injected instructions) are always skipped in trace output. They should not appear in training data or public traces.

## CLI Usage

### Single session to trace

```powershell
# STS format (default) -- prints to stdout
python -m unisessions to-trace codex <session-id> --format sts

# OpenAI fine-tuning format -- write to file
python -m unisessions to-trace pi <session-id> --format openai --write -o output.jsonl

# ShareGPT format
python -m unisessions to-trace devin <session-id> --format sharegpt --write -o traces.jsonl
```

Arguments:

| Argument | Description |
|---|---|
| `provider` | Source provider: `codex`, `pi`, `opencode`, `claude`, `devin`, `factory`, `windsurf`, `grok`, `freebuff`, `antigravity`, `omp`, `commandcode`, `t3` |
| `session_id` | Session ID to export |
| `--format` | Trace format: `sts` (default), `openai`, `sharegpt` |
| `--output`, `-o` | Output file path |
| `--write` | Write to the `-o` file. Without it, the trace goes to stdout, even when `-o` is given |
| `--no-thinking` | Leave reasoning out of the trace |
| `--no-tool-calls` | Leave tool calls and their outputs out of the trace |

### All providers supported

`to-trace` accepts all 13 provider names. The format is independent of the provider:

```powershell
python -m unisessions to-trace antigravity <session-id> --format openai --write -o antigravity.jsonl
python -m unisessions to-trace commandcode <session-id> --format sharegpt --write -o commandcode.jsonl
python -m unisessions to-trace t3 <session-id> --format sts --write -o t3.jsonl
```

## SDK Usage

```python
import json

from session_sdk import CodexStore, WindowsDefaults, build_trace
from session_sdk.converters import MessageExtractor

defaults = WindowsDefaults()
store = CodexStore(defaults.codex_home)
session = store.load("session-id")
messages = MessageExtractor().from_codex(session)

# Build STS-format trace records
records = build_trace("sts", session, messages)

# Build OpenAI fine-tuning format
records = build_trace("openai", session, messages)

# Build ShareGPT format
records = build_trace("sharegpt", session, messages)

# Write to JSONL file
with open("trace.jsonl", "w", encoding="utf-8") as f:
    for record in records:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
```

`build_trace(format, session, messages)` accepts `"sts"`, `"openai"`, or `"sharegpt"`, listed in `TRACE_FORMATS`. Any other value raises `ValueError`.

### Direct builder usage

```python
from session_sdk import OpenAITraceBuilder, STSTraceBuilder, ShareGPTTraceBuilder

sts_records = STSTraceBuilder().build(session, messages)
openai_records = OpenAITraceBuilder().build(session, messages)
sharegpt_records = ShareGPTTraceBuilder().build(session, messages)
```

## How It Works

1. The source store loads the session in its native format.
2. `MessageExtractor` extracts `TextMessage` objects, skipping contextual
   messages and preserving compaction markers.
3. The trace builder transforms `TextMessage` objects into the target
   trace format's JSON structure.

Both the thinking and the tool-call switches apply here. The extractor drops what the options turn off, so every format sees the same history.

## HuggingFace Hub Upload

After generating STS-format traces, upload them to HuggingFace Hub:

```powershell
# Install huggingface-cli
pip install -U huggingface_hub

# Upload to a dataset
hf upload your-username/your-dataset trace.jsonl --repo-type dataset
```

The Hub auto-detects the trace format and renders it in the trace viewer.
