---
description: "Default session folders and environment variables of each AI coding agent."
---

# Paths

The `session_sdk/paths.py` module provides default path resolution, session ID generation, and encoding helpers for all supported tools.

## WindowsDefaults

Resolves default filesystem paths for each tool based on the user's home directory and environment variables.

```python
from session_sdk.paths import WindowsDefaults

defaults = WindowsDefaults()
# Or with a custom home:
defaults = WindowsDefaults(home=Path("/custom/home"))
```

### Properties

| Property | Path | Env Override |
|---|---|---|
| `codex_home` | `<home>/.codex` | `CODEX_HOME` |
| `pi_home` | `<home>/.pi` | -- |
| `pi_agent_home` | `<home>/.pi/agent` | `PI_CODING_AGENT_DIR` |
| `pi_dcp_home` | `<home>/.pi-dcp` | -- |
| `opencode_data_home` | `$XDG_DATA_HOME/opencode` or `~/.local/share/opencode`, on every platform | `OPENCODE_GLOBAL_DATA_DIR` |
| `claude_home` | `<home>/.claude` | `CLAUDE_CONFIG_DIR` |
| `devin_home` | Windows: `%APPDATA%/devin`, Linux/other: `$XDG_CONFIG_HOME/devin` or `~/.config/devin` | `DEVIN_CONFIG_DIR` |
| `windsurf_home` | `<home>/.codeium/windsurf` | `WINDSURF_CONFIG_DIR` |
| `grok_home` | `<home>/.grok` | `GROK_HOME` |
| `freebuff_home` | `<home>/.config/freebuff-desktop` | the folder of `FREEBUFF_DESKTOP_STATE_PATH` |
| `omp_agent_home` | `<home>/.omp/agent` | `PI_CONFIG_DIR`, `OMP_PROFILE`, `PI_PROFILE`, `PI_CODING_AGENT_DIR`, `XDG_DATA_HOME` |
| `commandcode_home` | `<home>/.commandcode` | -- (sessions live under `projects/`) |
| `antigravity_home` | `<home>/.gemini/antigravity` | `ANTIGRAVITY_HOME` |
| `t3_home` | `<home>/.t3` | `T3CODE_HOME` |
| `opencode_session_dir` | `<opencode_data_home>/session-export` | -- |

### Platform Behavior

`opencode_data_home` follows OpenCode, which uses the same location on Windows, macOS and Linux. On Windows, `%APPDATA%/opencode` is used only when it exists and `~/.local/share/opencode` does not. `OPENCODE_GLOBAL_DATA_DIR` is an override of UniSessions. OpenCode itself does not read it.

`claude_home` checks `CLAUDE_CONFIG_DIR` first, then falls back to `<home>/.claude`.

`freebuff_home` uses the folder of `FREEBUFF_DESKTOP_STATE_PATH` first, then falls back to `<home>/.config/freebuff-desktop`.

`omp_agent_home` is resolved like omp does. The default is `<home>/.omp/agent`. `PI_CONFIG_DIR` renames `.omp`. `OMP_PROFILE` (or legacy `PI_PROFILE`) selects `<home>/.omp/profiles/<name>/agent`. `PI_CODING_AGENT_DIR` overrides the agent dir when no profile is active. On Linux and macOS, `$XDG_DATA_HOME/omp` is used when that folder exists (after `omp config init-xdg`).

## SessionIdFactory

Controls whether session IDs are preserved or regenerated during conversion.

```python
from session_sdk.paths import SessionIdFactory

# Preserve source IDs (default)
factory = SessionIdFactory(preserve_ids=True)

# Generate new UUIDs for every conversion
factory = SessionIdFactory(preserve_ids=False)
```

### Methods

| Method | Behavior |
|---|---|
| `create(source_id)` | Returns `source_id` if `preserve_ids=True`, otherwise a new UUID v4. Used for Pi and Claude targets. |
| `create_codex(source_id)` | Returns `source_id` if it is a valid UUID and `preserve_ids=True`, otherwise a new UUID v4. Used for Codex targets. |
| `create_opencode(source_id, timestamp)` | Returns `source_id` if it starts with `ses_` and `preserve_ids=True`, otherwise generates a new OpenCode-style descending ID via `opencode_id("ses", timestamp)`. |

## encode_pi_cwd

Encodes a cwd path into Pi's directory naming convention.

```python
from session_sdk.paths import encode_pi_cwd

encode_pi_cwd("C:\\Projects\\myproject")
# --> "--C--Projects-myproject--"
```

Steps:
1. Strip Windows `\\?\` extended-length path prefix if present.
2. Resolve the path via `Path.resolve()`.
3. Strip `\\?\` prefix again (resolve may re-add it on Windows).
4. Strip leading `/` or `\`.
5. Replace `/`, `\`, and `:` with `-`.
6. Wrap with `--` prefix and suffix.

The `\\?\` prefix stripping is critical because it produces invalid `?` characters in directory names.

## sanitize_claude_cwd

Sanitizes a cwd path for Claude Code's directory naming.

```python
from session_sdk.paths import sanitize_claude_cwd

sanitize_claude_cwd("C:\\Projects\\myproject")
# --> "C--Projects-myproject"
```

Strips `\\?\` prefix, then replaces every non-alphanumeric character with `-`.

Only ASCII letters and digits stay. A name over 200 characters is cut and ends in a hash of the path, as in Claude Code.

## encode_commandcode_cwd

```python
from session_sdk.paths import encode_commandcode_cwd

encode_commandcode_cwd("C:/José & Co/MyApp")
# "c-jose-and-co-my-app"
```

Follows `@sindresorhus/slugify`, which Command Code uses: accents are dropped, words are split at capitals, and each run of other characters becomes `-`. Scripts other than Latin are not transliterated, so for such a path Command Code may use another folder.

## encode_factory_cwd

```python
from session_sdk.paths import encode_factory_cwd

encode_factory_cwd("C:\\Users\\me\\app.v2")
# "-C-Users-me-app.v2"
```

## encode_omp_cwd

Encodes a cwd path into OMP's session bucket name. Mirrors `getDefaultSessionDirName` in omp.

```python
from pathlib import Path

from session_sdk.paths import encode_omp_cwd

encode_omp_cwd("/home/me/projects/demo-app", home=Path("/home/me"))
# --> "-projects-demo-app"
encode_omp_cwd("C:\\srv\\app")
# --> "--C--srv-app--"
```

Steps:
1. Canonicalize the path (symlinks resolved). A cwd that is not absolute on the current platform is encoded as written.
2. Inside the temp root (Node `os.tmpdir()`: `TMPDIR`, `TMP`, `TEMP`, or `/tmp`): `-tmp-<relative>`.
3. Inside the home directory: `-<relative>`. The home directory itself is `-`.
4. Anywhere else: `--<absolute>--`.
5. Replace `/`, `\`, and `:` with `-`.

## encode_grok_cwd_dirname

Encodes a cwd path into Grok Build's sessions group directory naming.

```python
from session_sdk.paths import encode_grok_cwd_dirname

encode_grok_cwd_dirname("C:\\Projects\\myproject")
# --> "C%3A%5CProjects%5Cmyproject"
```

URL-encodes the cwd (`quote(cwd, safe="")`). When the encoded form exceeds 255 bytes it falls back to `{slug}-{blake2b-hex16}` and records the original path in a `.cwd` file inside the group, mirroring `encode_cwd_dirname` in Grok's `xai-grok-config` paths module.

## decode_grok_cwd_dirname

Recovers the original cwd from a Grok sessions group directory name.

```python
from session_sdk.paths import decode_grok_cwd_dirname

decode_grok_cwd_dirname("C%3A%5CProjects%5Cmyproject")
# --> "C:\\Projects\\myproject"
```

URL-decodes the name; absolute paths (starting with `/` or a drive letter) are returned directly. The slug-hash fallback never decodes to an absolute path, so a `.cwd` file in the group directory is read instead.

## encode_omp_cwd home and temp root

`encode_omp_cwd(cwd, *, home=None, temp_root=None)` takes the home and temp directories as optional keyword arguments. The defaults are the current user's home and the Node temp root, so pass them explicitly when you encode paths for another machine.

## stable_opencode_id

```python
from session_sdk.paths import stable_opencode_id

stable_opencode_id("source-id", "2026-06-11T20:03:35Z")
# --> "ses_<12-char-hex><14-char-base62>"
```

Like `opencode_id("ses", ...)`, but the random suffix is a SHA-256 hash of `seed`. The same seed and timestamp always give the same ID.

## Antigravity Workspace URIs

Antigravity stores a session's workspace as a JSON array of percent-encoded `file://` URIs.

```python
from session_sdk.paths import (
    decode_antigravity_workspace_uri,
    decode_antigravity_workspace_uris,
    encode_antigravity_workspace_uri,
)

encode_antigravity_workspace_uri("C:\\Users\\me\\proj")
# --> '["file:///C%3A/Users/me/proj"]'

decode_antigravity_workspace_uris('["file:///C%3A/Users/me/proj"]')
# first URI, decoded, as a filesystem path
decode_antigravity_workspace_uri("file:///d%3A/path/proj")
# --> "d:/path/proj"
```

`encode_antigravity_workspace_uri(cwd)` returns the JSON array for one URI. `decode_antigravity_workspace_uris(json)` decodes the first URI in the array. `decode_antigravity_workspace_uri(uri)` decodes a single URI. On Windows the drive letter is percent-encoded (`%3A`), and the leading slash is dropped.

## opencode_id

Generates OpenCode-style session/message/part IDs.

```python
from session_sdk.paths import opencode_id

session_id = opencode_id("ses", "2026-06-11T20:03:35Z")
# --> "ses_<12-char-hex><14-char-base62>"
```

Format: `<prefix>_<12-char-hex-timestamp><14-char-random-base62>`

- The hex portion encodes `epoch_ms * 0x1000 + 1` as a 48-bit value.
- For `ses` prefix, bitwise NOT is applied to produce descending IDs matching OpenCode's reverse chronological sort order.
- Prefixes: `ses` (sessions), `msg` (messages), `prt` (parts).

## opencode_slug

Generates a URL-safe slug from text (used for OpenCode session titles).

```python
from session_sdk.paths import opencode_slug

opencode_slug("Fix the login bug in auth.py")
# --> "fix-the-login-bug-in-auth-py"
```

Converts to lowercase, replaces non-alphanumeric characters with `-`, collapses consecutive dashes, and takes up to 8 dash-separated segments.

## Timestamp Helpers

### iso_to_epoch_ms

```python
from session_sdk.paths import iso_to_epoch_ms

iso_to_epoch_ms("2026-06-11T20:03:35Z")
# --> 1781208215000 (integer milliseconds)
```

Converts an ISO 8601 string to epoch milliseconds. Returns current time if the string is empty or unparseable.

### epoch_ms_to_iso

```python
from session_sdk.paths import epoch_ms_to_iso

epoch_ms_to_iso(1781208215000)
# --> "2026-06-11T20:03:35.000Z"
```

Converts epoch milliseconds to an ISO 8601 string with millisecond precision and `Z` suffix.

## Filename Timestamp Helpers

### pi_filename_timestamp

```python
from session_sdk.paths import pi_filename_timestamp

pi_filename_timestamp("2026-06-11T20:03:35.686Z")
# --> "2026-06-11T20-03-35-686Z"
```

Replaces `:` and `.` with `-` for filesystem-safe timestamps in Pi filenames.

### codex_filename_timestamp

```python
from session_sdk.paths import codex_filename_timestamp

codex_filename_timestamp("2026-06-11T20:03:35.686Z")
# "2026-06-11T20-03-35"
```

Whole seconds only. Codex does not list a file whose name has a fraction.

### codex_date_parts

```python
from session_sdk.paths import codex_date_parts

codex_date_parts("2026-06-11T20:03:35Z")
# --> ("2026", "06", "11")
```

Extracts year, month, and day from an ISO timestamp for building Codex's `YYYY/MM/DD` directory structure.

## is_uuid

```python
from session_sdk.paths import is_uuid

is_uuid("01234567-89ab-cdef-0123-456789abcdef")  # True
is_uuid("not-a-uuid")                              # False
```

Validates whether a string is a parseable UUID.

## See Also

- [Stores](stores.md) -- how `WindowsDefaults` feeds into store constructors.
- [Converters](converters.md) -- how `SessionIdFactory` and path helpers are used in conversion.
