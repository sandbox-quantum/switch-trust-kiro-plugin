"""The turn shapes every transcript reader produces and `events.py` consumes.

Kept apart from any agent's transcript parser so the shared event builders
depend only on these shapes, not on one agent's format. Every parser returns the
same dicts and needs no variant of `events.py`.

Named `transcript_types` rather than `types` so it can never shadow the standard
library's `types` module if this directory ever ends up on `sys.path`.
"""

from __future__ import annotations

from typing import Any, TypedDict


class TranscriptBucket(TypedDict):
    input: int
    output: int
    cache_read: int
    cache_write: int
    last_uuid: str | None
    last_seconds: int
    last_nanos: int


class TranscriptTurn(TypedDict):
    model: str
    input: int
    output: int
    cache_read: int
    cache_write: int
    uuid: str | None
    seconds: int
    nanos: int
    prompt_blocks: list[dict[str, Any]]
    response_blocks: list[dict[str, Any]]
    stop_reason: str
