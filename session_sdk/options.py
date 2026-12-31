"""Conversion options: which parts of a session are carried across.

Everything is carried by default. Each option leaves something out:

- ``include_thinking``: reasoning text (the thinking field on each message).
- ``include_tool_calls``: tool invocations and their outputs.
- ``include_tool_outputs``: only the outputs. The calls and their arguments stay.
- ``include_compaction``: the summaries that replace older history.
- ``only_tools`` / ``exclude_tools``: tool names to keep or drop, with ``*`` wildcards.
- ``max_tool_output``: cut each tool output to this many characters.

The CLI reads the defaults from the environment (``UNISESSIONS_NO_THINKING=1`` and so on, see
``ConversionOptions.from_env``) and from flags with the same names. SDK code can scope options with
``conversion_options(...)``. The extractors apply the options when they return messages, so every
builder and trace format sees the same filtered history.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Iterator

_TRUE = {"1", "true", "yes", "on"}


def _enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUE


def tool_patterns(value: str | None) -> tuple[str, ...]:
    """Split a comma-separated list of tool names."""
    return tuple(item.strip() for item in (value or "").split(",") if item.strip())


@dataclass(frozen=True, slots=True)
class ConversionOptions:
    include_thinking: bool = True
    include_tool_calls: bool = True
    include_tool_outputs: bool = True
    include_compaction: bool = True
    only_tools: tuple[str, ...] = ()
    exclude_tools: tuple[str, ...] = ()
    max_tool_output: int | None = None

    @classmethod
    def from_env(cls) -> ConversionOptions:
        limit = os.environ.get("UNISESSIONS_MAX_TOOL_OUTPUT", "").strip()
        if limit and not limit.isdigit():
            raise ValueError(f"UNISESSIONS_MAX_TOOL_OUTPUT must be a whole number, not {limit!r}")
        return cls(
            include_thinking=not _enabled("UNISESSIONS_NO_THINKING"),
            include_tool_calls=not _enabled("UNISESSIONS_NO_TOOL_CALLS"),
            include_tool_outputs=not _enabled("UNISESSIONS_NO_TOOL_OUTPUTS"),
            include_compaction=not _enabled("UNISESSIONS_NO_COMPACTION"),
            only_tools=tool_patterns(os.environ.get("UNISESSIONS_ONLY_TOOLS")),
            exclude_tools=tool_patterns(os.environ.get("UNISESSIONS_EXCLUDE_TOOLS")),
            max_tool_output=int(limit) if limit else None,
        )

    @property
    def carries_everything(self) -> bool:
        return self == ConversionOptions()

    def keeps_tool(self, name: str) -> bool:
        """Whether calls to this tool are carried. Names compare without case."""
        if not self.include_tool_calls:
            return False
        lowered = name.lower()
        if self.only_tools and not any(fnmatchcase(lowered, pattern.lower()) for pattern in self.only_tools):
            return False
        return not any(fnmatchcase(lowered, pattern.lower()) for pattern in self.exclude_tools)

    def shape_output(self, output: str | None) -> str | None:
        if output is None:
            return None
        if not self.include_tool_outputs:
            return "(output left out of this export)"
        if self.max_tool_output is not None and len(output) > self.max_tool_output:
            return f"{output[: self.max_tool_output]}\n... ({len(output) - self.max_tool_output} more characters left out of this export)"
        return output


_current: ContextVar[ConversionOptions] = ContextVar("unisessions_conversion_options", default=ConversionOptions())


def current_options() -> ConversionOptions:
    return _current.get()


@contextmanager
def conversion_options(options: ConversionOptions) -> Iterator[ConversionOptions]:
    """Apply ``options`` to every extraction inside the block. A new thread starts without them, so
    enter the block inside the thread, or run the thread's work through ``contextvars.copy_context()``."""
    token = _current.set(options)
    try:
        yield options
    finally:
        _current.reset(token)
