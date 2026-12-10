"""The reporting loop: Stop/SessionEnd, throttle, retries, cursor, sweep."""

from __future__ import annotations

import json
import os
import re
import time

import pytest
from kiro_fixtures import SESSION_ID, Transcript, write_session

import kiro_reporter
from ccusage import state, upload
from ccusage.config import (
    OPTION_SWITCH_TRUST_API_KEY,
    OPTION_SWITCH_TRUST_ENVIRONMENT,
    OPTION_SWITCH_TRUST_MODE,
    OPTION_SWITCH_TRUST_USER_EMAIL,
)
from kirousage import settings

OTHER_ID = "sess_00000000-0000-4000-8000-000000000002"


class _Sent(list):
    """The turn numbers of each delivered interaction event; `.raw` holds the bytes."""

    def __init__(self) -> None:
        super().__init__()
        self.raw: list[bytes] = []


def _setup(home, monkeypatch, results=None, **config):
    cfg = {
        OPTION_SWITCH_TRUST_API_KEY: "sk_test",
        OPTION_SWITCH_TRUST_ENVIRONMENT: "http://127.0.0.1:1",
        OPTION_SWITCH_TRUST_USER_EMAIL: "dev@example.com",
        **config,
    }
    cfg = {k: v for k, v in cfg.items() if v is not None}
    path = settings.config_path()
    with open(path, "w") as fh:
        json.dump(cfg, fh)
    os.chmod(path, 0o600)
    sent = _Sent()
    statuses = iter(results or [])

    def _fake_post(_endpoint, _key, event, _slot=None, _timeout=None):
        # Only interaction events carry the model; session-open events always succeed.
        if b"kiro-credits" not in event:
            return 200
        status = next(statuses, 200)
        if 200 <= status < 300:
            sent.append([int(t) for t in re.findall(rb"TURN-(\d+)", event)])
            sent.raw.append(event)
        return status

    monkeypatch.setattr(upload, "post_event_status", _fake_post)
    return sent


def _hook(session_id=SESSION_ID):
    return {"session_id": session_id, "cwd": "/nonexistent"}


def _transcript(n, **kw):
    t = Transcript()
    for i in range(1, n + 1):
        t.turn(i, **kw)
    return t


def _sent_turns(sent):
    return [x for x in sent if x]


def test_end_reports_every_ended_turn_in_order_and_clears_state(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(3))
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1], [2], [3]]
    assert state.read_cursor(SESSION_ID) is None  # cleaned up


def test_stop_lags_by_one_turn(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    t = _transcript(2)
    t.turn(3, complete=False)  # the turn that just ended, not finalized yet at Stop
    write_session(_isolated_home, t)
    kiro_reporter.run("stop", _hook())
    assert _sent_turns(sent) == [[1], [2]]
    assert state.read_cursor(SESSION_ID).endswith(":turn-2")


def test_end_delivers_the_last_turn_after_a_stop(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    pending = _transcript(1)
    pending.turn(2, complete=False)
    write_session(_isolated_home, pending)
    kiro_reporter.run("stop", _hook())
    write_session(_isolated_home, _transcript(2))
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1], [2]]


def test_throttle_defers_until_enough_time_or_credits(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(1, credits=0.1))
    kiro_reporter.run("stop", _hook())
    assert _sent_turns(sent) == [[1]]
    write_session(_isolated_home, _transcript(2, credits=0.1))
    kiro_reporter.run("stop", _hook())  # 0.1 credit, within 60 s: throttled
    assert _sent_turns(sent) == [[1]]
    write_session(_isolated_home, _transcript(2, credits=1.5))
    kiro_reporter.run(
        "stop", _hook()
    )  # 1.5 credits >= STOP_MIN_MICROCREDITS: not throttled
    assert _sent_turns(sent) == [[1], [2]]


def test_transient_failure_keeps_cursor_and_retries(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch, results=[200, 503])
    write_session(_isolated_home, _transcript(3))
    kiro_reporter.run("stop", _hook())
    assert _sent_turns(sent) == [[1]]
    assert state.read_cursor(SESSION_ID).endswith(":turn-1")
    assert state.read_sequence(SESSION_ID) == 1
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1], [2], [3]]


def test_permanent_rejection_skips_the_turn(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch, results=[400])
    write_session(_isolated_home, _transcript(2))
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[2]]


def test_turn_that_fails_to_build_is_skipped(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(3))
    real = kiro_reporter.build_llm_interaction_turn

    def _build(config, session_id, turn, *rest):
        if turn["uuid"] == "turn-2":
            raise ValueError("boom")
        return real(config, session_id, turn, *rest)

    monkeypatch.setattr(kiro_reporter, "build_llm_interaction_turn", _build)
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1], [3]]


def test_zero_credit_turn_with_content_is_reported(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    t = Transcript()
    t.turn(1, credits=None, stop="cancelled", status="aborted", say=None)
    write_session(_isolated_home, t)
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1]]


def test_out_of_time_keeps_the_rest_for_retry(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(3))
    real = kiro_reporter._Budget.post_timeout
    monkeypatch.setattr(kiro_reporter._Budget, "post_timeout", lambda self: None)
    kiro_reporter.run("end", _hook())
    assert sent == []
    assert state.read_cursor(SESSION_ID) is None
    monkeypatch.setattr(kiro_reporter._Budget, "post_timeout", real)
    kiro_reporter.run("end", _hook())
    assert _sent_turns(sent) == [[1], [2], [3]]


def test_first_report_skips_a_huge_pre_existing_backlog(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    t = Transcript()
    t.turn(1, credits=30.0)
    t.turn(2, credits=0.1)
    write_session(_isolated_home, t)
    kiro_reporter.run("stop", _hook())
    assert _sent_turns(sent) == [[2]]


@pytest.mark.parametrize(
    "config", [{OPTION_SWITCH_TRUST_API_KEY: None}, {OPTION_SWITCH_TRUST_MODE: "none"}]
)
def test_no_key_or_mode_none_reports_nothing(
    config, _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch, **config)
    write_session(_isolated_home, _transcript(2))
    kiro_reporter.run("end", _hook())
    assert sent == []


@pytest.mark.parametrize("bad", [None, "", "../x", "sess_missing", 7])
def test_bad_or_unknown_session_id_is_skipped(bad, _isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(1))
    kiro_reporter.run("end", {"session_id": bad, "cwd": "/nonexistent"})
    assert sent == []


def test_text_mode_has_no_tool_blocks_and_full_mode_does(
    _isolated_home, monkeypatch
) -> None:
    t = Transcript()
    t.turn(1, tool="fs_read")
    sent = _setup(_isolated_home, monkeypatch, **{OPTION_SWITCH_TRUST_MODE: "text"})
    write_session(_isolated_home, t)
    kiro_reporter.run("end", _hook())
    assert b"TOOLOUT-1" not in b"".join(sent.raw)
    assert b"TURN-1 prompt" in b"".join(sent.raw)
    sent = _setup(_isolated_home, monkeypatch, **{OPTION_SWITCH_TRUST_MODE: "full"})
    kiro_reporter.run("end", _hook())
    assert b"TOOLOUT-1" in b"".join(sent.raw)


def test_reasoning_is_never_sent(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(1))
    kiro_reporter.run("end", _hook())
    assert b"SECRET-THOUGHT" not in b"".join(sent.raw)


def test_wire_identity_and_microcredits(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, _transcript(1, credits=0.25))
    kiro_reporter.run("end", _hook())
    body = b"".join(sent.raw)
    assert (
        b"kiro-credits" in body
        and b"kiro_plugin" in body
        and b"Kiro \xe2\x80\x94 dev@example.com" in body
    )
    assert b"\x90\xa1\x0f" in body  # varint of 250_000 microcredits


def test_stop_always_leaves_a_marker_for_the_sweep(_isolated_home, monkeypatch) -> None:
    _setup(_isolated_home, monkeypatch)
    write_session(_isolated_home, Transcript())  # nothing reportable yet
    kiro_reporter.run("stop", _hook())
    assert os.path.isfile(state.meta_path(SESSION_ID))


def _two_sessions(home):
    live = Transcript()
    live.turn(1)
    write_session(home, live, session_id=SESSION_ID)
    lost = Transcript()
    lost.turn(1)
    lost.turn(2)
    return write_session(home, lost, session_id=OTHER_ID, workspace_hash="other")


def test_sweep_reports_a_quiet_session_whose_session_end_never_came(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    lost_path = _two_sessions(_isolated_home)
    state.write_meta(OTHER_ID, lost_path)
    old = time.time() - 3600
    os.utime(lost_path, (old, old))
    kiro_reporter.run("stop", _hook())
    assert sorted(_sent_turns(sent)) == [[1], [1], [2]]


def test_sweep_leaves_a_recently_active_session_alone(
    _isolated_home, monkeypatch
) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    lost_path = _two_sessions(_isolated_home)
    state.write_meta(OTHER_ID, lost_path)  # mtime is now: still live
    kiro_reporter.run("stop", _hook())
    assert _sent_turns(sent) == [[1]]


def test_sweep_does_not_resend_what_was_reported(_isolated_home, monkeypatch) -> None:
    sent = _setup(_isolated_home, monkeypatch)
    lost_path = _two_sessions(_isolated_home)
    state.write_meta(OTHER_ID, lost_path)
    old = time.time() - 3600
    os.utime(lost_path, (old, old))
    kiro_reporter.run("stop", _hook())
    n = len(_sent_turns(sent))
    kiro_reporter.run("stop", _hook())
    assert len(_sent_turns(sent)) == n


def test_main_is_fail_open_on_garbage_stdin(_isolated_home, monkeypatch) -> None:
    _setup(_isolated_home, monkeypatch)
    monkeypatch.setattr("sys.argv", ["kiro_reporter.py", "stop"])
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("{not json"))
    assert kiro_reporter.main() == 0


def test_main_maps_the_hook_event_name_to_the_mode(_isolated_home, monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(
        kiro_reporter, "run", lambda mode, hook_input, *a: seen.append(mode) or 0
    )
    for name, expect in (("SessionEnd", "end"), ("Stop", "stop")):
        monkeypatch.setattr("sys.argv", ["kiro_reporter.py", "stop"])
        monkeypatch.setattr(
            "sys.stdin",
            __import__("io").StringIO(json.dumps({"hook_event_name": name})),
        )
        kiro_reporter.main()
        assert seen[-1] == expect


def test_status_never_prints_the_key(_isolated_home, monkeypatch, capsys) -> None:
    _setup(_isolated_home, monkeypatch)
    assert kiro_reporter.cmd_status() == 0
    out = capsys.readouterr().out
    assert "sk_test" not in out and "api key   : set" in out
