"""messages.jsonl -> turns.

Every line is `{"id", "timestamp", "payload": {"type": ...}}`. A turn is
`turn_start` ... `turn_end`, keyed by `payload.turnId`; the user's prompt is
written before `turn_start` with no turnId and links to it through
`_meta.kiro.userMessageTag`. `usage_summary` (the credits) is written before
`turn_end`, so a turn is complete only at `turn_end`. Credits become microcredits
(credits.py). The format is undocumented: unknown entries and fields are skipped,
a malformed line is logged and skipped, never fatal.

The cursor is "<byte offset just past a turn_end>:<turnId>". The whole file is
re-read on every call (a session file is small) and only turns that end after the
cursor are returned, so the cursor does not depend on where a user entry sits
relative to it. A cursor that no longer matches the file (truncated or replaced)
is dropped and the file re-scanned; fingerprints keyed on turnId keep a re-send
idempotent.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ccusage.log import log
from ccusage.transcript_types import TranscriptBucket, TranscriptTurn

from .credits import credits_to_microcredits
from .kiro_config import MODEL_NAME
from .session_locator import session_json_path

# (turn, cursor to store once this turn has been delivered)
CursoredTurn = tuple[TranscriptTurn, str]

NEW_SESSION_TITLE = "New Session"


def parse_ts(ts: Any) -> tuple[int, int]:
    """ISO-8601 (with trailing Z) -> (epoch_seconds, nanos); (0, 0) if unusable."""
    if not isinstance(ts, str) or not ts:
        return 0, 0
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        epoch = dt.timestamp()
        seconds = int(epoch)
        return seconds, int(round((epoch - seconds) * 1e9))
    except Exception:
        return 0, 0


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        text = "\n".join(
            b["text"]
            for b in content
            if isinstance(b, dict) and isinstance(b.get("text"), str) and b["text"]
        )
    else:
        return ""
    if "\x00" in text:
        return f"[binary output omitted: {len(text)} chars]"
    return text


def _cursor_parts(cursor: str | None) -> tuple[int, str] | None:
    if not cursor:
        return None
    offset, _, turn_id = cursor.partition(":")
    if not offset.isdigit() or not turn_id:
        return None
    return int(offset), turn_id


class _Turn:
    """What has been seen of one turn so far."""

    def __init__(self, turn_id: str) -> None:
        self.turn_id = turn_id
        self.user_tag: str | None = None
        self.blocks: list[dict[str, Any]] = []  # response side, file order
        self.results: list[dict[str, Any]] = []  # tool results, prompt side
        self.microcredits = 0
        self.end_ts: Any = None
        self.stop_reason = ""
        self.end_offset: int | None = None


class _Parsed:
    def __init__(self) -> None:
        self.turns: dict[str, _Turn] = {}
        self.users: dict[str, str] = {}  # userMessageTag -> prompt text
        self.first_prompt: str | None = None
        self.ends: list[_Turn] = []  # complete turns in file order
        self.lines = 0
        self.enveloped = 0
        self.turn_end_seen = 0


def _entry(payload: dict[str, Any], include_tools: bool, parsed: _Parsed) -> None:
    ptype = payload.get("type")
    turn_id = payload.get("turnId")
    if ptype == "user":
        content = payload.get("content")
        text = content if isinstance(content, str) else ""
        meta = payload.get("_meta")
        kiro = meta.get("kiro") if isinstance(meta, dict) else None
        tag = kiro.get("userMessageTag") if isinstance(kiro, dict) else None
        if isinstance(tag, str):
            parsed.users[tag] = text
        if parsed.first_prompt is None and text:
            parsed.first_prompt = text
        return
    if not isinstance(turn_id, str) or not turn_id:
        return
    turn = parsed.turns.get(turn_id)
    if turn is None:
        turn = parsed.turns[turn_id] = _Turn(turn_id)
    if ptype == "turn_start":
        tag = payload.get("userMessageTag")
        turn.user_tag = tag if isinstance(tag, str) else None
    elif ptype == "assistant":
        # "Reasoning" entries are dropped in every mode, as thinking is.
        text = payload.get("content")
        if payload.get("operationType") == "Say" and isinstance(text, str) and text:
            turn.blocks.append({"kind": "text", "text": text})
    elif ptype == "tool_call" and include_tools:
        args = payload.get("args")
        turn.blocks.append(
            {
                "kind": "tool_use",
                "id": str(payload.get("toolCallId") or ""),
                "name": str(payload.get("toolName") or ""),
                "input_json": json.dumps(args if isinstance(args, dict) else {}),
            }
        )
    elif ptype == "tool_result" and include_tools:
        turn.results.append(
            {
                "kind": "tool_result",
                "tool_use_id": str(payload.get("toolCallId") or ""),
                "text": _tool_result_text(payload.get("content")),
                "is_error": payload.get("success") is False,
            }
        )
    elif ptype == "usage_summary":
        summaries = payload.get("promptTurnSummaries")
        if isinstance(summaries, list):
            for item in summaries:
                if isinstance(item, dict) and item.get("unit") == "credit":
                    turn.microcredits += credits_to_microcredits(item.get("usage"))


def _parse(path: str, include_tools: bool) -> _Parsed:
    parsed = _Parsed()
    with open(path, "rb") as fh:
        raw = fh.read()
    offset = 0
    for chunk in raw.splitlines(keepends=True):
        start, offset = offset, offset + len(chunk)
        if not chunk.strip():
            continue
        parsed.lines += 1
        try:
            obj = json.loads(chunk)
            payload = obj["payload"]
            if not isinstance(payload, dict) or "type" not in payload:
                raise ValueError("no payload.type")
        except Exception as exc:
            if not chunk.endswith(b"\n"):
                continue  # the last line may still be being written
            log(
                f"skipping malformed transcript line at byte {start}: {type(exc).__name__}"
            )
            continue
        parsed.enveloped += 1
        try:
            if payload["type"] == "turn_end":
                parsed.turn_end_seen += 1
                turn_id = payload.get("turnId")
                if isinstance(turn_id, str) and turn_id in parsed.turns:
                    turn = parsed.turns[turn_id]
                    turn.end_ts = obj.get("timestamp")
                    reason = payload.get("stopReason")
                    turn.stop_reason = reason if isinstance(reason, str) else ""
                    if chunk.endswith(b"\n"):
                        turn.end_offset = offset
                        parsed.ends.append(turn)
                continue
            _entry(payload, include_tools, parsed)
        except Exception as exc:
            log(f"skipping malformed transcript entry: {type(exc).__name__}")
    if parsed.lines and not parsed.enveloped:
        log(
            "schema drift? no line has the {payload:{type}} envelope; reporting nothing"
        )
    elif parsed.turn_end_seen and not parsed.ends:
        log("schema drift? turn_end entries seen but no turn could be assembled")
    return parsed


def _build(turn: _Turn, parsed: _Parsed) -> TranscriptTurn | None:
    prompt = parsed.users.get(turn.user_tag or "", "")
    prompt_blocks: list[dict[str, Any]] = (
        [{"kind": "text", "text": prompt}] if prompt else []
    )
    prompt_blocks.extend(turn.results)
    if not prompt_blocks and not turn.blocks and not turn.microcredits:
        return None
    seconds, nanos = parse_ts(turn.end_ts)
    return {
        "model": MODEL_NAME,
        "input": turn.microcredits,
        "output": 0,
        "cache_read": 0,
        "cache_write": 0,
        "uuid": turn.turn_id,
        "seconds": seconds,
        "nanos": nanos,
        "prompt_blocks": prompt_blocks,
        "response_blocks": list(turn.blocks),
        "stop_reason": turn.stop_reason,
    }


def _new_ends(parsed: _Parsed, cursor: str | None) -> list[_Turn]:
    """The complete turns after the cursor, resetting a cursor the file contradicts."""
    parts = _cursor_parts(cursor)
    if parts is None:
        return parsed.ends
    offset, turn_id = parts
    if not any(t.end_offset == offset and t.turn_id == turn_id for t in parsed.ends):
        log("cursor does not match the transcript (truncated or replaced); rescanning")
        return parsed.ends
    return [t for t in parsed.ends if (t.end_offset or 0) > offset]


def _cursor_after(turn: _Turn) -> str:
    return f"{turn.end_offset}:{turn.turn_id}"


def read_turns(
    path: str, cursor: str | None, include_tools: bool
) -> tuple[list[CursoredTurn], str | None, int]:
    """Return (turns, new_cursor, total_new) for the text/full modes.

    Turns carry the cursor to store after delivering them. A turn with neither
    content nor credits is skipped, but the returned cursor still moves past it.
    `total_new` is in microcredits.
    """
    try:
        parsed = _parse(path, include_tools)
    except FileNotFoundError:
        return [], cursor, 0
    except Exception as exc:
        log(f"transcript read error: {type(exc).__name__}")
        return [], cursor, 0
    fresh = _new_ends(parsed, cursor)
    out: list[CursoredTurn] = []
    new_cursor = cursor
    total = 0
    for turn in fresh:
        new_cursor = _cursor_after(turn)
        built = _build(turn, parsed)
        if built is None:
            continue
        out.append((built, new_cursor))
        total += built["input"]
    return out, new_cursor, total


def read_session_totals(
    path: str, cursor: str | None
) -> tuple[TranscriptBucket | None, str | None, int]:
    """Return (bucket, new_cursor, total_new) for `condensed`: all credits after the cursor."""
    turns, new_cursor, total = read_turns(path, cursor, include_tools=False)
    if not turns:
        return None, new_cursor, 0
    last = turns[-1][0]
    bucket: TranscriptBucket = {
        "input": total,
        "output": 0,
        "cache_read": 0,
        "cache_write": 0,
        "last_uuid": last["uuid"],
        "last_seconds": last["seconds"],
        "last_nanos": last["nanos"],
    }
    return bucket, new_cursor, total


def first_user_prompt(path: str) -> str | None:
    try:
        return _parse(path, include_tools=False).first_prompt
    except Exception:
        return None


def usable_title(title: Any, first_prompt: str | None) -> str | None:
    """The session title, unless it may be the user's raw prompt.

    Kiro first stores the raw prompt as the title and later replaces it with a
    generated one. A title equal to the first prompt or a prefix of it (also with
    a trailing ellipsis), or the placeholder, is not used: `condensed` must not
    send prompt text.
    """
    if not isinstance(title, str):
        return None
    clean = title.strip()
    if not clean or clean == NEW_SESSION_TITLE:
        return None
    if first_prompt:
        prompt = first_prompt.strip().casefold()
        probe = clean.rstrip(".…").rstrip().casefold()
        if prompt.startswith(clean.casefold()) or (probe and prompt.startswith(probe)):
            return None
    return clean


def read_session_json(messages_path: str) -> dict[str, Any]:
    try:
        with open(session_json_path(messages_path), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def workspace_path(session: dict[str, Any]) -> str | None:
    paths = session.get("workspacePaths")
    if isinstance(paths, list) and paths and isinstance(paths[0], str):
        return paths[0]
    return None
