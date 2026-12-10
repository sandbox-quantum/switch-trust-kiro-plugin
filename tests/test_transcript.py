from __future__ import annotations

import json

import pytest
from kiro_fixtures import Transcript, write_session

from kirousage import transcript
from kirousage.kiro_config import MODEL_NAME


def _read(home, t, cursor=None, tools=True):
    return transcript.read_turns(write_session(home, t), cursor, tools)


def test_complete_turns_become_turns(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, credits=0.5)
    t.turn(2, credits=0.25)
    turns, cursor, total = _read(_isolated_home, t)
    assert [x["uuid"] for x, _ in turns] == ["turn-1", "turn-2"]
    first = turns[0][0]
    assert (
        first["model"] == MODEL_NAME
        and first["input"] == 500_000
        and first["output"] == 0
    )
    assert first["stop_reason"] == "end_turn"
    assert first["prompt_blocks"] == [{"kind": "text", "text": "TURN-1 prompt"}]
    assert first["response_blocks"] == [{"kind": "text", "text": "answer 1"}]
    assert total == 750_000
    assert cursor == turns[-1][1] and cursor.endswith(":turn-2")


def test_turn_without_turn_end_is_never_reported(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    t.turn(2, complete=False)  # what Stop sees: user + assistant, no summary/end
    turns, cursor, _ = _read(_isolated_home, t)
    assert [x["uuid"] for x, _ in turns] == ["turn-1"]
    assert cursor.endswith(":turn-1")


def test_cursor_returns_only_later_turns_and_picks_up_the_pending_one(
    _isolated_home,
) -> None:
    pending = Transcript()
    pending.turn(1)
    pending.turn(2, complete=False)
    _, cursor, _ = _read(_isolated_home, pending)
    # Later the same session has finished turn 2 (the file only grew).
    full = Transcript()
    full.turn(1)
    full.turn(2)
    turns, cursor2, _ = _read(_isolated_home, full, cursor)
    assert [x["uuid"] for x, _ in turns] == ["turn-2"]
    assert cursor2.endswith(":turn-2")
    assert _read(_isolated_home, full, cursor2)[0] == []


def test_reasoning_is_dropped_and_say_entries_concatenate_in_order(
    _isolated_home,
) -> None:
    t = Transcript()
    t.turn(1, say="first", complete=False)
    t.add(
        {
            "type": "assistant",
            "operationType": "Say",
            "turnId": "turn-1",
            "content": "second",
        }
    )
    t.add({"type": "usage_summary", "turnId": "turn-1", "promptTurnSummaries": []})
    t.add({"type": "turn_end", "turnId": "turn-1", "stopReason": "end_turn"})
    blocks = _read(_isolated_home, t)[0][0][0]["response_blocks"]
    assert [b["text"] for b in blocks] == ["first", "second"]


def test_tools_only_in_full_mode(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, tool="fs_read")
    full = _read(_isolated_home, t, tools=True)[0][0][0]
    kinds = [b["kind"] for b in full["response_blocks"]]
    assert kinds == ["tool_use", "text"]
    use = full["response_blocks"][0]
    assert use["id"] == "call-1" and use["name"] == "fs_read"
    assert json.loads(use["input_json"]) == {"path": "/work/file1.txt"}
    assert full["prompt_blocks"][-1] == {
        "kind": "tool_result",
        "tool_use_id": "call-1",
        "text": "TOOLOUT-1",
        "is_error": False,
    }
    text_only = _read(_isolated_home, t, tools=False)[0][0][0]
    assert [b["kind"] for b in text_only["response_blocks"]] == ["text"]
    assert [b["kind"] for b in text_only["prompt_blocks"]] == ["text"]


def test_denied_tool_call_still_pairs_a_failed_result(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, tool="fs_write", tool_success=False)
    turn = _read(_isolated_home, t)[0][0][0]
    assert turn["prompt_blocks"][-1]["is_error"] is True


def test_tool_call_without_args_still_parses(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, tool="fs_write")
    t.lines = [ln.replace('"args"', '"filePath"') for ln in t.lines]
    turn = _read(_isolated_home, t)[0][0][0]
    assert json.loads(turn["response_blocks"][0]["input_json"]) == {}


def test_aborted_turn_is_reported_with_its_prompt_and_no_credits(
    _isolated_home,
) -> None:
    t = Transcript()
    t.turn(1, credits=None, stop="cancelled", status="aborted", say=None)
    turns, _, total = _read(_isolated_home, t)
    turn = turns[0][0]
    assert turn["input"] == 0 and turn["stop_reason"] == "cancelled"
    assert (
        turn["response_blocks"] == []
        and turn["prompt_blocks"][0]["text"] == "TURN-1 prompt"
    )
    assert total == 0


def test_turn_with_no_content_and_no_credits_is_skipped_but_cursor_advances(
    _isolated_home,
) -> None:
    t = Transcript()
    t.add({"type": "turn_start", "turnId": "empty", "userMessageTag": "none"})
    t.add(
        {
            "type": "usage_summary",
            "turnId": "empty",
            "status": "aborted",
            "promptTurnSummaries": [],
        }
    )
    t.add({"type": "turn_end", "turnId": "empty", "stopReason": "cancelled"})
    turns, cursor, _ = _read(_isolated_home, t)
    assert turns == [] and cursor.endswith(":empty")


def test_credits_are_summed_and_other_units_ignored(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, credits=[0.1, 0.2])
    t.add(
        {
            "type": "usage_summary",
            "turnId": "turn-1",
            "promptTurnSummaries": [
                {"unit": "token", "usage": 999},
                {"unit": "credit", "usage": "bad"},
            ],
        }
    )
    turn = _read(_isolated_home, t)[0][0][0]
    assert turn["input"] == 300_000


def test_unknown_entries_and_malformed_lines_are_tolerated(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    t.lines.insert(2, "{not json")
    t.lines.insert(
        3,
        json.dumps(
            {"id": "x", "payload": {"type": "brand_new_thing", "turnId": "turn-1"}}
        ),
    )
    t.lines.insert(4, json.dumps({"no": "envelope"}))
    t.lines.insert(5, json.dumps({"payload": {"type": "ContextualHookInvoked"}}))
    turns, _, _ = _read(_isolated_home, t)
    assert len(turns) == 1


def test_unterminated_last_line_is_ignored_silently(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    text = t.text() + '{"payload": {"type": "turn_e'
    turns, _, _ = transcript.read_turns(write_session(_isolated_home, text), None, True)
    assert len(turns) == 1


def test_turn_end_without_trailing_newline_is_not_yet_complete(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    t.turn(2)
    text = t.text().rstrip(
        "\n"
    )  # the last line (turn 2's turn_end) is valid JSON, unterminated
    turns, _, _ = transcript.read_turns(write_session(_isolated_home, text), None, True)
    assert [x["uuid"] for x, _ in turns] == ["turn-1"]


def test_truncated_or_replaced_file_resets_the_cursor(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    t.turn(2)
    _, cursor, _ = _read(_isolated_home, t)
    other = Transcript()
    other.turn(7)
    turns, new_cursor, _ = _read(_isolated_home, other, cursor)
    assert [x["uuid"] for x, _ in turns] == ["turn-7"]
    assert new_cursor.endswith(":turn-7")


@pytest.mark.parametrize("cursor", ["garbage", "12", "x:turn-1", ":turn-1", "5:"])
def test_malformed_cursor_is_treated_as_none(cursor, _isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    assert len(_read(_isolated_home, t, cursor)[0]) == 1


def test_missing_file(tmp_path) -> None:
    assert transcript.read_turns(str(tmp_path / "nope"), "5:a", True) == ([], "5:a", 0)


def test_schema_drift_is_logged(_isolated_home, capsys) -> None:
    text = "\n".join(json.dumps({"kind": "x", "n": i}) for i in range(3)) + "\n"
    transcript.read_turns(write_session(_isolated_home, text), None, True)
    assert "schema drift" in capsys.readouterr().err


def test_turn_end_with_no_assembled_turn_is_logged_as_drift(
    _isolated_home, capsys
) -> None:
    text = (
        json.dumps({"payload": {"type": "turn_end", "stopReason": "end_turn"}}) + "\n"
    )
    transcript.read_turns(write_session(_isolated_home, text), None, True)
    assert "schema drift" in capsys.readouterr().err


def test_user_entry_links_by_tag_not_position(_isolated_home) -> None:
    t = Transcript()
    t.turn(1)
    # Move the user line after turn_start: linkage is by userMessageTag.
    t.lines[0], t.lines[1] = t.lines[1], t.lines[0]
    assert (
        _read(_isolated_home, t)[0][0][0]["prompt_blocks"][0]["text"] == "TURN-1 prompt"
    )


def test_session_totals(_isolated_home) -> None:
    t = Transcript()
    t.turn(1, credits=0.5)
    t.turn(2, credits=0.25)
    path = write_session(_isolated_home, t)
    bucket, cursor, total = transcript.read_session_totals(path, None)
    assert bucket is not None and bucket["input"] == total == 750_000
    assert bucket["last_uuid"] == "turn-2" and cursor.endswith(":turn-2")
    assert transcript.read_session_totals(path, cursor)[0] is None


@pytest.mark.parametrize(
    "title,prompt,usable",
    [
        ("Fix the login bug", "please help me debug why login is broken", True),
        ("New Session", "hi", False),
        ("", "hi", False),
        (None, "hi", False),
        (5, "hi", False),
        ("please help me debug", "please help me debug why login is broken", False),
        (
            "please help me debug why login is broken",
            "please help me debug why login is broken",
            False,
        ),
        ("Please Help Me Debug...", "please help me debug why login is broken", False),
        ("Anything", None, True),
    ],
)
def test_title_guard(title, prompt, usable) -> None:
    got = transcript.usable_title(title, prompt)
    assert (got is not None) is usable
