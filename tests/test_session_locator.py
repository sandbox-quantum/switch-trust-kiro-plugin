from __future__ import annotations

import os

import pytest
from kiro_fixtures import SESSION_ID, Transcript, write_session

from kirousage import session_locator


def _t() -> Transcript:
    t = Transcript()
    t.turn(1)
    return t


def test_finds_the_session_under_any_workspace_hash(_isolated_home) -> None:
    path = write_session(_isolated_home, _t(), workspace_hash="aaaa")
    assert session_locator.locate(SESSION_ID) == os.path.realpath(path)


@pytest.mark.parametrize(
    "bad",
    [
        None,
        5,
        "",
        "sess_",
        "../sess_x",
        "sess_a/../b",
        "sess_*",
        "x_abc",
        "sess_" + "a" * 129,
        "sess_a b",
    ],
)
def test_rejects_malformed_ids(bad, _isolated_home) -> None:
    write_session(_isolated_home, _t())
    assert session_locator.locate(bad) is None


def test_missing_session(_isolated_home) -> None:
    assert session_locator.locate(SESSION_ID) is None


def test_v2_layout_is_not_matched(_isolated_home) -> None:
    write_session(_isolated_home, _t(), workspace_hash="cli")
    assert session_locator.locate(SESSION_ID) is None


def test_symlink_escape_is_refused(_isolated_home, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "messages.jsonl").write_text("{}\n")
    d = _isolated_home / ".kiro" / "sessions" / "wsx"
    d.mkdir(parents=True)
    os.symlink(outside, d / SESSION_ID)
    assert session_locator.locate(SESSION_ID) is None


def test_newest_wins_when_two_workspaces_hold_the_id(_isolated_home) -> None:
    old = write_session(_isolated_home, _t(), workspace_hash="old")
    os.utime(old, (1, 1))
    new = write_session(_isolated_home, _t(), workspace_hash="new")
    assert session_locator.locate(SESSION_ID) == os.path.realpath(new)
