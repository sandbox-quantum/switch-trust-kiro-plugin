#!/usr/bin/env python3
"""Kiro usage reporter -- CLI entrypoint.

Reports Kiro (V3 engine) session usage to Switch Trust as cost/ROI events.

  * Runs on the Stop and SessionEnd hooks; stdin carries session_id, cwd and
    hook_event_name, but no transcript path and no usage.
  * Reads ~/.kiro/sessions/*/<session_id>/messages.jsonl and reports the turns
    that have ended since the stored cursor. Stop runs before the current turn is
    finalized, so reporting lags by one turn and the last turn is delivered by
    SessionEnd, or by the stale-session sweep when SessionEnd never fires.
  * Credits become microcredits of the pseudo-model `kiro-credits`.

Pure Python 3 standard library. Fail-open: any error exits 0, this hook must
never block or fail a Kiro session.
"""

from __future__ import annotations

import json
import os
import sys
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ccusage import identity, state, upload
    from ccusage.config import (
        DEFAULT_INGESTION_ENDPOINT,
        DEFAULT_REPORT_MODE,
        GC_TIME_SLICE_S,
        HOOK_BUDGET_S,
        HTTP_TIMEOUT_S,
        MIN_POST_TIMEOUT_S,
        OPTION_SWITCH_TRUST_API_KEY,
        OPTION_SWITCH_TRUST_ENVIRONMENT,
        OPTION_SWITCH_TRUST_MODE,
        OPTION_SWITCH_TRUST_PII_REDACTION,
        OPTION_SWITCH_TRUST_USER_EMAIL,
        PII_REDACTION_DEFAULT,
        PII_REDACTION_LEVELS,
        REPORT_MODE_CONDENSED,
        REPORT_MODE_FULL,
        REPORT_MODE_NONE,
        VALID_REPORT_MODES,
    )
    from ccusage.events import (
        build_interaction_event,
        build_llm_interaction,
        build_llm_interaction_turn,
    )
    from ccusage.log import log, log_path
    from ccusage.pii import PiiRedactor
    from ccusage.redact import redact
    from kirousage import session_locator, settings, transcript
    from kirousage.kiro_config import (
        AGENT_NAME_PREFIX,
        KIRO,
        MID_SESSION_BACKFILL_MICROCREDITS,
        STOP_MIN_MICROCREDITS,
        SWEEP_IDLE_S,
        configure_locations,
    )

# Wrapped so an import failure is handled by main()'s fail-open path instead of
# crashing before any error handling exists.
_IMPORT_ERROR: Exception | None = None
try:
    from ccusage import identity, state, upload
    from ccusage.config import (
        DEFAULT_INGESTION_ENDPOINT,
        DEFAULT_REPORT_MODE,
        GC_TIME_SLICE_S,
        HOOK_BUDGET_S,
        HTTP_TIMEOUT_S,
        MIN_POST_TIMEOUT_S,
        OPTION_SWITCH_TRUST_API_KEY,
        OPTION_SWITCH_TRUST_ENVIRONMENT,
        OPTION_SWITCH_TRUST_MODE,
        OPTION_SWITCH_TRUST_PII_REDACTION,
        OPTION_SWITCH_TRUST_USER_EMAIL,
        PII_REDACTION_DEFAULT,
        PII_REDACTION_LEVELS,
        REPORT_MODE_CONDENSED,
        REPORT_MODE_FULL,
        REPORT_MODE_NONE,
        VALID_REPORT_MODES,
    )
    from ccusage.events import (
        build_interaction_event,
        build_llm_interaction,
        build_llm_interaction_turn,
    )
    from ccusage.log import log, log_path
    from ccusage.pii import PiiRedactor
    from ccusage.redact import redact
    from kirousage import session_locator, settings, transcript
    from kirousage.kiro_config import (
        AGENT_NAME_PREFIX,
        KIRO,
        MID_SESSION_BACKFILL_MICROCREDITS,
        STOP_MIN_MICROCREDITS,
        SWEEP_IDLE_S,
        configure_locations,
    )

    configure_locations()
except Exception as exc:  # noqa: BLE001 - fail-open entrypoint, see main()
    _IMPORT_ERROR = exc

UNTITLED = "(untitled Kiro session)"
SWEEP_MAX_SESSIONS = 20


def _fallback_log(msg: str) -> None:
    """Best-effort logging that doesn't depend on the packages being importable."""
    try:
        sys.stderr.write(f"[kirousage] {msg}\n")
    except Exception:
        pass
    try:
        base = os.path.join(os.path.expanduser("~"), ".switch-trust", "roi_kiro_plugin")
        os.makedirs(base, mode=0o700, exist_ok=True)
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(os.path.join(base, "kirousage.log"), flags, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{ts} {msg}\n")
    except Exception:
        pass


def _configured_pii_level() -> str:
    level = settings.get(OPTION_SWITCH_TRUST_PII_REDACTION)
    return level if level in PII_REDACTION_LEVELS else PII_REDACTION_DEFAULT


class _Budget:
    """Starts a POST only if the last POST's duration still fits before the deadline."""

    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds
        self.last_post_s = 0.0

    def post_timeout(self) -> float | None:
        remaining = self.deadline - time.monotonic()
        if remaining < max(MIN_POST_TIMEOUT_S, self.last_post_s):
            return None
        return min(HTTP_TIMEOUT_S, remaining)

    def timed(self, fn: Any, *args: Any) -> Any:
        started = time.monotonic()
        try:
            return fn(*args)
        finally:
            self.last_post_s = time.monotonic() - started


class _Context:
    """What is the same for every session reported in one run."""

    def __init__(
        self, report_mode: str, endpoint: str, api_key: str, budget: _Budget
    ) -> None:
        self.report_mode = report_mode
        self.endpoint = endpoint
        self.api_key = api_key
        self.budget = budget
        self.pii = PiiRedactor(_configured_pii_level())
        self.probing = False


def run(mode: str, hook_input: dict[str, Any], budget_s: float | None = None) -> int:
    """Report the session's new turns, sweep stale sessions, then GC state. Returns 0."""
    if budget_s is None:
        budget_s = HOOK_BUDGET_S.get(mode, HOOK_BUDGET_S["stop"])
    budget = _Budget(budget_s)
    upload.begin_run()
    try:
        _report(mode, hook_input, budget)
    finally:
        _collect_garbage(hook_input.get("session_id") or "unknown", budget)
    return 0


def _report(mode: str, hook_input: dict[str, Any], budget: _Budget) -> int:
    report_mode = settings.get(OPTION_SWITCH_TRUST_MODE) or DEFAULT_REPORT_MODE
    if report_mode not in VALID_REPORT_MODES:
        log(f"unknown {OPTION_SWITCH_TRUST_MODE}={report_mode!r}; using condensed")
        report_mode = REPORT_MODE_CONDENSED
    if report_mode == REPORT_MODE_NONE:
        return 0
    api_key = settings.get(OPTION_SWITCH_TRUST_API_KEY)
    if not api_key:
        log(f"no {OPTION_SWITCH_TRUST_API_KEY} configured; skipping")
        return 0
    endpoint = (
        settings.get(OPTION_SWITCH_TRUST_ENVIRONMENT) or DEFAULT_INGESTION_ENDPOINT
    )
    ctx = _Context(report_mode, endpoint, api_key, budget)

    retry_at = upload.breaker_retry_at(endpoint, api_key)
    ctx.probing = time.time() < retry_at
    if ctx.probing and mode != "end":
        log(
            f"mode={mode}: ingestion failing; not posting for {int(retry_at - time.time())}s more"
        )
        return 0

    session_id = hook_input.get("session_id")
    path = session_locator.locate(session_id)
    if path is None:
        log(f"mode={mode}: no V3 transcript for the hook's session_id; skipping")
    else:
        # Always leave a marker, even when nothing is reported, so a lost
        # SessionEnd is recoverable by the sweep.
        if not os.path.isfile(state.meta_path(session_id)):
            state.write_meta(session_id, path)
        cwd = hook_input.get("cwd") or os.getcwd()
        _report_session(ctx, mode, session_id, path, cwd)
    if not ctx.probing:
        _sweep(ctx, session_id if path else None)
    return 0


def _agent_name(cwd: str | None) -> str:
    email = identity.get_user_email(
        cwd, override=settings.get(OPTION_SWITCH_TRUST_USER_EMAIL)
    )
    return f"{AGENT_NAME_PREFIX} — {email}"


def _ensure_open(ctx: _Context, session_id: str, repo_url: str) -> bool | None:
    timeout = ctx.budget.post_timeout()
    if timeout is None:
        return None
    return ctx.budget.timed(
        upload.ensure_session_open,
        ctx.endpoint,
        ctx.api_key,
        session_id,
        KIRO,
        repo_url,
        timeout,
    )


def _report_session(
    ctx: _Context,
    mode: str,
    session_id: str,
    path: str,
    cwd: str | None,
    quiet: bool = False,
) -> None:
    """Report one session's ended turns. `mode` is "stop", "end" or "sweep".

    "sweep" behaves like "end" for a session whose SessionEnd never came, except
    that text/full state is kept (the session may be resumed).
    """
    sid = session_id[:13]
    budget = ctx.budget
    cursor = state.read_cursor(session_id)

    def note(msg: str) -> None:
        if not quiet:
            log(f"{sid} mode={mode}: {msg}")

    if ctx.report_mode == REPORT_MODE_CONDENSED:
        if mode == "stop":
            return
        bucket, _new_cursor, total_new = transcript.read_session_totals(path, cursor)
        if bucket is None:
            note("no new turns since last report")
            if mode == "end":
                state.cleanup_state(session_id)
            return
        info = transcript.read_session_json(path)
        title = (
            transcript.usable_title(
                info.get("title"), transcript.first_user_prompt(path)
            )
            or UNTITLED
        )
        repo_url = identity.get_repo_url(cwd)
        repo_name = identity.repo_name_from_url(repo_url)
        branch = identity.get_branch(cwd)
        slot = identity.slot_id(KIRO, repo_url)
        opened = _ensure_open(ctx, session_id, repo_url)
        if ctx.probing and opened is False:
            return
        timeout = budget.post_timeout()
        if timeout is None:
            note("out of hook time; keeping state for retry")
            return
        try:
            interaction = build_llm_interaction(
                KIRO,
                session_id,
                transcript.MODEL_NAME,
                bucket,
                _agent_name(cwd),
                title,
                repo_name,
                repo_url,
                branch,
                window_start=cursor,
                pii=ctx.pii,
            )
            event = build_interaction_event(KIRO, interaction, repo_url)
        except Exception as exc:
            log(f"{sid} skipping condensed row: build failed: {type(exc).__name__}")
            return
        status = budget.timed(
            upload.post_event_status, ctx.endpoint, ctx.api_key, event, slot, timeout
        )
        log(
            f"{sid} {'reported' if upload.is_success(status) else 'send failed'} "
            f"condensed microcredits={total_new} branch={redact(branch, ctx.pii) or '-'} status={status}"
        )
        if upload.is_success(status) or upload.is_permanent_rejection(status):
            state.cleanup_state(session_id)
        return

    # text / full: one row per ended turn.
    turns, new_cursor, total_new = transcript.read_turns(
        path, cursor, include_tools=ctx.report_mode == REPORT_MODE_FULL
    )
    if cursor is None and len(turns) > 1:
        # No cursor is either a new session or the plugin enabled partway
        # through one with a lot of history; only a backlog far past normal
        # catch-up is treated as history that must not be uploaded silently.
        prior = sum(t["input"] for t, _ in turns[:-1])
        if prior > MID_SESSION_BACKFILL_MICROCREDITS:
            log(
                f"{sid} mode={mode}: {len(turns) - 1} prior turn(s) ({prior} microcredits) "
                "already present at first report; skipping backfill"
            )
            turns = turns[-1:]
            total_new = turns[0][0]["input"]
    if not turns:
        note("no new turns since last report")
        if new_cursor != cursor:
            state.write_cursor(session_id, new_cursor)
        if mode == "end":
            state.cleanup_state(session_id)
        return
    if mode == "stop" and state.should_throttle_stop(
        session_id, total_new, STOP_MIN_MICROCREDITS
    ):
        log(f"{sid} mode=stop: throttled ({total_new} microcredits pending)")
        return

    repo_url = identity.get_repo_url(cwd)
    repo_name = identity.repo_name_from_url(repo_url)
    agent_name = _agent_name(cwd)
    slot = identity.slot_id(KIRO, repo_url)
    opened = _ensure_open(ctx, session_id, repo_url)
    if ctx.probing and opened is False:
        return

    seq = state.read_sequence(session_id)
    log(
        f"{sid} mode={mode}: reporting {len(turns)} turns ({ctx.report_mode}), {total_new} microcredits"
    )
    all_ok = True
    for index, (turn, turn_cursor) in enumerate(turns):
        timeout = budget.post_timeout()
        if timeout is None:
            log(
                f"{sid} mode={mode}: out of hook time; {len(turns) - index} turns kept for retry"
            )
            all_ok = False
            break
        try:
            interaction = build_llm_interaction_turn(
                KIRO, session_id, turn, agent_name, repo_name, repo_url, seq, ctx.pii
            )
            event = build_interaction_event(KIRO, interaction, repo_url)
        except Exception as exc:
            log(
                f"{sid} skipping turn {index}: event build failed: {type(exc).__name__}"
            )
            state.write_cursor(session_id, turn_cursor)
            continue
        status = budget.timed(
            upload.post_event_status, ctx.endpoint, ctx.api_key, event, slot, timeout
        )
        ok = upload.is_success(status)
        log(
            f"{sid} {'reported turn' if ok else 'send failed turn'} seq={seq} "
            f"microcredits={turn['input']} stop={turn['stop_reason'] or '-'} status={status}"
        )
        if ok:
            seq += 1
            state.write_sequence(session_id, seq)
            state.write_cursor(session_id, turn_cursor)
        elif upload.is_permanent_rejection(status):
            log(f"{sid} skipping turn {turn['uuid']}: rejected with status={status}")
            state.write_cursor(session_id, turn_cursor)
        else:
            all_ok = False
            break
    if all_ok:
        state.write_cursor(session_id, new_cursor)
        state.mark_emitted(session_id)
        if mode == "end":
            state.cleanup_state(session_id)


def _sweep(ctx: _Context, current_session_id: str | None) -> None:
    """Report other sessions that went quiet with unreported turns (a lost SessionEnd)."""
    try:
        sessions = state._session_files(state.state_dir())
    except OSError:
        return
    candidates: list[tuple[float, str, str]] = []
    now = time.time()
    for sid in sessions:
        if sid == current_session_id or not session_locator.is_valid_session_id(sid):
            continue
        path = session_locator.locate(sid)
        if path is None:
            continue
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            continue
        if now - mtime >= SWEEP_IDLE_S:
            candidates.append((mtime, sid, path))
    candidates.sort(reverse=True)
    for _mtime, sid, path in candidates[:SWEEP_MAX_SESSIONS]:
        if ctx.budget.post_timeout() is None:
            return
        try:
            cwd = transcript.workspace_path(transcript.read_session_json(path))
            _report_session(ctx, "sweep", sid, path, cwd, quiet=True)
        except Exception as exc:
            log(f"sweep of {sid[:13]} failed: {type(exc).__name__}")


def _collect_garbage(session_id: str, budget: _Budget) -> None:
    time_slice = min(GC_TIME_SLICE_S, budget.deadline - time.monotonic())
    if time_slice <= 0:
        return
    try:
        if not state.gc_due():
            return
        removed, complete = state.gc_sessions(session_id, time_slice)
    except Exception as exc:
        log(f"state GC failed: {type(exc).__name__}")
        return
    if removed or not complete:
        log(f"state GC removed {removed} stale sessions (complete={complete})")


def cmd_status() -> int:
    """Print where state lives, config presence (never values), and recent activity."""
    d = state.state_dir()
    print("kirousage plugin status")
    print(f"  state dir : {d}")
    print(f"  log file  : {log_path()}")
    cfg = settings.load()
    print(
        f"  config    : {settings.config_path()} ({'present' if cfg else 'absent or empty'})"
    )
    print(
        f"  api key   : {'set' if cfg.get(OPTION_SWITCH_TRUST_API_KEY) else 'NOT SET'}"
    )
    mode = cfg.get(OPTION_SWITCH_TRUST_MODE) or DEFAULT_REPORT_MODE
    print(
        f"  report mode : {mode if mode in VALID_REPORT_MODES else mode + ' (invalid, falls back to condensed)'}"
    )
    print(f"  pii redaction : {_configured_pii_level()}")
    print(
        f"  ingestion endpoint : {cfg.get(OPTION_SWITCH_TRUST_ENVIRONMENT) or DEFAULT_INGESTION_ENDPOINT}"
    )
    print(f"  slot id   : {identity.slot_id(KIRO, identity.get_repo_url(os.getcwd()))}")
    root = session_locator.sessions_root()
    print(
        f"  kiro sessions : {root} ({'present' if os.path.isdir(root) else 'absent'})"
    )
    try:
        cursors = sorted(f for f in os.listdir(d) if f.endswith(".cursor"))
    except OSError:
        cursors = []
    print(f"  active session cursors: {len(cursors)}")
    lp = log_path()
    if os.path.isfile(lp):
        print("  --- last 15 log lines ---")
        try:
            with open(lp) as fh:
                for line in fh.readlines()[-15:]:
                    print(f"  {line.rstrip()}")
        except OSError:
            pass
    else:
        print("  (no log yet: the hook hasn't run)")
    return 0


def main() -> int:
    """Dispatch to `cmd_status()` or parse hook stdin and call `run()`; never fail."""
    try:
        if _IMPORT_ERROR is not None:
            _fallback_log(f"import failed; hook disabled: {_IMPORT_ERROR}")
            return 0
        mode = sys.argv[1] if len(sys.argv) > 1 else "stop"
        if mode in ("status", "where"):
            return cmd_status()
        try:
            raw = sys.stdin.read()
            hook_input = json.loads(raw) if raw.strip() else {}
            if not isinstance(hook_input, dict):
                hook_input = {}
        except Exception:
            hook_input = {}
        event_name = hook_input.get("hook_event_name")
        if event_name == "SessionEnd":
            mode = "end"
        elif event_name == "Stop":
            mode = "stop"
        run(mode, hook_input)
    except Exception as exc:
        _fallback_log(f"unexpected error: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
