"""condensed mode, the title guard, and what each mode withholds."""

from __future__ import annotations

import re

from kiro_fixtures import SESSION_ID, Transcript, write_session
from test_reporter import _hook, _setup

import kiro_reporter
from ccusage.config import OPTION_SWITCH_TRUST_MODE


def _condensed(home, monkeypatch, title=None, results=None):
    sent = _setup(home, monkeypatch, results, **{OPTION_SWITCH_TRUST_MODE: "condensed"})
    t = Transcript()
    t.turn(1, tool="fs_read")
    t.turn(2)
    write_session(home, t, title=title)
    return sent


def test_condensed_is_silent_at_stop_and_one_row_at_end(
    _isolated_home, monkeypatch
) -> None:
    sent = _condensed(_isolated_home, monkeypatch, title="Refactor config loader")
    kiro_reporter.run("stop", _hook())
    assert sent.raw == []
    kiro_reporter.run("end", _hook())
    assert len(sent.raw) == 1
    body = sent.raw[0]
    assert b"Refactor config loader" in body and b"kiro-credits" in body


def test_condensed_carries_no_conversation_content(_isolated_home, monkeypatch) -> None:
    sent = _condensed(_isolated_home, monkeypatch, title="Refactor config loader")
    kiro_reporter.run("end", _hook())
    body = sent.raw[0]
    for secret in (b"TURN-1", b"TURN-2", b"answer 1", b"TOOLOUT", b"SECRET-THOUGHT"):
        assert secret not in body


def test_condensed_falls_back_when_the_title_is_the_raw_prompt(
    _isolated_home, monkeypatch
) -> None:
    sent = _condensed(_isolated_home, monkeypatch, title="TURN-1 prompt")
    kiro_reporter.run("end", _hook())
    assert b"TURN-1" not in sent.raw[0]
    assert b"(untitled Kiro session)" in sent.raw[0]


def test_condensed_falls_back_for_placeholder_and_missing_title(
    _isolated_home, monkeypatch
) -> None:
    for title in ("New Session", None):
        sent = _condensed(_isolated_home, monkeypatch, title=title)
        kiro_reporter.run("end", _hook())
        assert b"(untitled Kiro session)" in sent.raw[0]
        kiro_reporter.state.cleanup_state(SESSION_ID)


def test_condensed_retry_after_failure_sends_the_same_row(
    _isolated_home, monkeypatch
) -> None:
    sent = _condensed(
        _isolated_home, monkeypatch, title="Refactor config loader", results=[503]
    )
    kiro_reporter.run("end", _hook())
    assert sent.raw == []  # the POST failed; nothing delivered
    kiro_reporter.run("end", _hook())
    kiro_reporter.run("end", _hook())
    # State is cleared after delivery, so a repeated end re-sends the whole window;
    # the row is the same one (fingerprint keyed on the window start), so it upserts.
    ids = [re.search(rb"cci_[0-9a-f]{32}", e).group() for e in sent.raw]
    assert len(ids) == 2 and ids[0] == ids[1]
