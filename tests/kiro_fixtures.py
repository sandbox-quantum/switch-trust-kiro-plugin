"""Synthetic V3 transcripts, built in the shapes observed from real sessions.

Nothing here is a recording: ids, prompts and replies are invented, so the tests
need no sanitized real data.
"""

from __future__ import annotations

import json
import os
from typing import Any

SESSION_ID = "sess_00000000-0000-4000-8000-000000000001"


class Transcript:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self._n = 0

    def add(self, payload: dict[str, Any], ts: str | None = None) -> None:
        self._n += 1
        entry = {
            "id": f"e{self._n}",
            "timestamp": ts or f"2026-11-16T10:00:{self._n % 60:02d}.000Z",
            "payload": payload,
        }
        self.lines.append(json.dumps(entry))

    def turn(
        self,
        n: int,
        *,
        credits: float | list[float] | None = 0.25,
        stop: str | None = "end_turn",
        status: str = "success",
        tool: str | None = None,
        tool_success: bool = True,
        say: str | None = "",
        complete: bool = True,
        units: tuple[str, ...] = ("credit",),
    ) -> None:
        """One turn. `complete=False` stops before usage_summary/turn_end (as at Stop)."""
        tid, tag = f"turn-{n}", f"prompt_{n}"
        self.add(
            {
                "type": "user",
                "content": f"TURN-{n} prompt",
                "_meta": {"kiro": {"userMessageTag": tag}},
            }
        )
        self.add(
            {
                "type": "turn_start",
                "turnId": tid,
                "executionId": tid,
                "userMessageTag": tag,
            }
        )
        self.add(
            {
                "type": "assistant",
                "operationType": "Reasoning",
                "turnId": tid,
                "content": f"SECRET-THOUGHT-{n}",
            }
        )
        if tool:
            call = f"call-{n}"
            self.add(
                {
                    "type": "tool_call",
                    "turnId": tid,
                    "toolCallId": call,
                    "toolName": tool,
                    "status": "completed" if tool_success else "denied",
                    "args": {"path": f"/work/file{n}.txt"},
                }
            )
            self.add(
                {
                    "type": "tool_result",
                    "turnId": tid,
                    "toolCallId": call,
                    "success": tool_success,
                    "content": f"TOOLOUT-{n}",
                }
            )
        if say is not None:
            self.add(
                {
                    "type": "assistant",
                    "operationType": "Say",
                    "turnId": tid,
                    "content": say or f"answer {n}",
                }
            )
        if not complete:
            return
        amounts = (
            credits
            if isinstance(credits, list)
            else ([] if credits is None else [credits])
        )
        self.add(
            {
                "type": "usage_summary",
                "turnId": tid,
                "status": status,
                "promptTurnSummaries": [
                    {
                        "unit": units[i % len(units)],
                        "unitPlural": units[i % len(units)] + "s",
                        "usage": amount,
                    }
                    for i, amount in enumerate(amounts)
                ],
            }
        )
        if stop is not None:
            self.add({"type": "turn_end", "turnId": tid, "stopReason": stop})

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


def write_session(
    home,
    transcript: Transcript | str,
    session_id: str = SESSION_ID,
    workspace_hash: str = "ws0123456789abcd",
    title: str | None = None,
    workspace: str = "/nonexistent",
) -> str:
    """Write a session under `home`/.kiro/sessions and return messages.jsonl's path."""
    directory = os.path.join(str(home), ".kiro", "sessions", workspace_hash, session_id)
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, "messages.jsonl")
    with open(path, "w") as fh:
        fh.write(transcript if isinstance(transcript, str) else transcript.text())
    info: dict[str, Any] = {"workspacePaths": [workspace], "modelId": "auto"}
    if title is not None:
        info["title"] = title
    with open(os.path.join(directory, "session.json"), "w") as fh:
        json.dump(info, fh)
    return path
