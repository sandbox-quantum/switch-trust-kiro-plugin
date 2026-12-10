#!/usr/bin/env python3
"""Installer for the Switch Trust Kiro reporter. Pure Python 3 standard library.

    install.py install    [--project] [--force] [--ccusage-src DIR]
    install.py configure  [--api-key-stdin] [--environment URL] [--mode M]
                          [--pii-redaction L] [--user-email E]
    install.py status
    install.py uninstall  [--project] [--purge]

`install` copies the reporter to ~/.switch-trust/roi_kiro_plugin/hooks/ (a stable
path outside ~/.kiro that a Power update or removal cannot break mid-session) and
writes two hook definitions into ~/.kiro/hooks/ (or, with --project, the current
project's .kiro/hooks/, never both). Every subcommand is idempotent. The API key is
only ever read by `configure`, from a prompt or stdin, and is never printed.

A Power hands the agent exactly one command to run (see the skill); this script is
also the documented manual route, straight from a clone.
"""

from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PLUGIN_DIRNAME = "roi_kiro_plugin"
HOOK_FILES = ("switch-trust-stop.json", "switch-trust-end.json")
INSTALL_RECORD = "install.json"
CONFIG_NAME = "config.json"
MIN_V3_VERSION = (3, 0, 0)
# The oldest Python the hooks and the installer run on: stock macOS ships 3.9. The
# hook modules stick to APIs that exist there (tests/test_min_python.py).
MIN_PYTHON = (3, 9)

# The agent-neutral modules the reporter imports (the shared `ccusage` package).
# Modules that belong to another agent's plugin are never installed.
CORE_MODULES = (
    "__init__", "agent_config", "config", "events", "fingerprints", "identity",
    "locations", "log", "pii", "pii_ids", "redact", "state", "transcript_types",
    "upload", "wire",
)  # fmt: skip

# Ordered by how much is sent. An unset mode is the reporter's default, `full`.
VALID_MODES = ("none", "condensed", "text", "full")
DEFAULT_MODE = "full"
# How much is redacted: a lower number sends more.
PII_STRICTNESS = {"off": 0, "default": 1, "strict": 2}
VALID_PII = tuple(PII_STRICTNESS)
DEFAULT_PII = "default"
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


class InstallError(Exception):
    """A refusal the user should read; main() prints it and exits 1."""


# -- paths --------------------------------------------------------------------


def home() -> str:
    return os.path.expanduser("~")


def install_dir() -> str:
    return os.path.join(home(), ".switch-trust", PLUGIN_DIRNAME)


def reporter_path() -> str:
    return os.path.join(install_dir(), "hooks", "kiro_reporter.py")


def global_hooks_dir() -> str:
    return os.path.join(home(), ".kiro", "hooks")


def project_hooks_dir() -> str:
    return os.path.join(os.getcwd(), ".kiro", "hooks")


def sessions_root() -> str:
    return os.path.join(home(), ".kiro", "sessions")


def power_version() -> str:
    with open(os.path.join(ROOT, "plugin.json"), encoding="utf-8") as fh:
        return str(json.load(fh)["version"])


def _refuse_symlink(path: str) -> None:
    if os.path.islink(path):
        raise InstallError(f"refusing to write through a symlink: {path}")


def _private_dir(path: str) -> None:
    _refuse_symlink(path)
    os.makedirs(path, mode=0o700, exist_ok=True)
    if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
        os.chmod(path, 0o700)


def _write_file(path: str, text: str, mode: int) -> None:
    """Atomic write that never follows a symlink at `path`."""
    _refuse_symlink(path)
    directory = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(prefix=".tmp.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# -- engine check (DESIGN.md 2.2) ---------------------------------------------


def _run(args: list[str]) -> tuple[int, str]:
    """Run kiro-cli; (returncode, stdout+stderr), (127, "") if it is not installed."""
    try:
        proc = subprocess.run(
            args, capture_output=True, text=True, timeout=20, check=False
        )
    except FileNotFoundError:
        return 127, ""
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def kiro_version() -> tuple[int, ...] | None:
    code, out = _run(["kiro-cli", "--version"])
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", out) if code == 0 else None
    return tuple(int(g) for g in match.groups()) if match else None


def kiro_engine() -> str | None:
    """The saved chat.agentEngine, or None if unset."""
    code, out = _run(["kiro-cli", "settings", "chat.agentEngine"])
    if code != 0:
        return None
    # Printed as `v3 (global)`: the value, then where it was set.
    words = out.strip().split()
    value = words[0].strip('"').lower() if words else ""
    return value if value in ("v1", "v2", "v3") else None


def _newest_session_layouts() -> tuple[bool, bool]:
    """(any V3 session on disk, any V2-only evidence): V3 is sessions/<hash>/sess_*/."""
    root = sessions_root()
    v3 = v2 = False
    try:
        entries = os.listdir(root)
    except OSError:
        return False, False
    for name in entries:
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        if name == "cli":
            v2 = v2 or bool(os.listdir(path))
            continue
        try:
            v3 = v3 or any(
                e.startswith("sess_")
                and os.path.isfile(os.path.join(path, e, "messages.jsonl"))
                for e in os.listdir(path)
            )
        except OSError:
            continue
    return v3, v2


def hook_python() -> tuple[str | None, tuple[int, int] | None]:
    """(path, (major, minor)) of the `python3` the hooks run as.

    The hook command is `python3 <reporter> ...`, so the interpreter is whatever
    `python3` resolves to on PATH, not necessarily the one running this script.
    """
    path = shutil.which("python3")
    if path is None:
        return None, None
    code, out = _run([path, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"])
    match = re.fullmatch(r"(\d+)\.(\d+)", out.strip()) if code == 0 else None
    return path, (int(match.group(1)), int(match.group(2))) if match else None


def python_check() -> tuple[list[str], list[str]]:
    """(failures, warnings) for the interpreter the hooks will run under."""
    wanted = ".".join(map(str, MIN_PYTHON))
    path, version = hook_python()
    if path is None:
        return [
            "python3 was not found on PATH, and the hooks run as `python3`. Install "
            f"Python {wanted} or newer and put it on PATH."
        ], []
    if version is None:
        return [], [
            f"could not read the version of {path}, so the Python {wanted}+ check "
            "was skipped."
        ]
    if version < MIN_PYTHON:
        return [
            f"python3 on PATH ({path}) is {version[0]}.{version[1]}, and the hooks "
            f"need Python {wanted} or newer: on an older one they fail on import and "
            "report nothing, with no visible error. Install a newer Python (for "
            "example `brew install python`) and put it ahead of that one on PATH."
        ], []
    return [], []


def engine_check() -> tuple[list[str], list[str]]:
    """(failures, warnings). A failure blocks `install` unless --force."""
    failures, warnings = python_check()
    version = kiro_version()
    engine = kiro_engine()
    if version is None:
        warnings.append(
            "kiro-cli was not found or its version could not be read, so the V3 "
            "engine check was skipped."
        )
        return failures, warnings
    if version < MIN_V3_VERSION and engine != "v3":
        failures.append(
            "kiro-cli %s is older than 3.0.0 and chat.agentEngine is not v3, so Kiro "
            "will not run these hooks. Update Kiro, or run: kiro-cli settings "
            "chat.agentEngine v3" % ".".join(map(str, version))
        )
    if engine is None:
        warnings.append(
            "chat.agentEngine is not set. Kiro 3.x makes V3 the default only for "
            "interactive sessions: scripted runs (--no-interactive) were observed "
            "to use V2, where these hooks do not fire. To cover both, run: "
            "kiro-cli settings chat.agentEngine v3"
        )
    if engine in ("v1", "v2"):
        warnings.append(
            f"chat.agentEngine is {engine}: the hooks are installed but will not fire "
            "until the engine is v3 (kiro-cli settings chat.agentEngine v3)."
        )
    v3_sessions, v2_sessions = _newest_session_layouts()
    if v2_sessions and not v3_sessions:
        warnings.append(
            "Only V2-layout sessions (~/.kiro/sessions/cli) were found, and no V3 "
            "session. Usage will not be reported until you run Kiro with the V3 engine."
        )
    return failures, warnings


# -- install / uninstall --------------------------------------------------------


def _find_ccusage(explicit: str | None) -> str:
    candidates = (
        [explicit]
        if explicit
        else [
            os.path.join(ROOT, "hooks", "ccusage"),  # an exported repo vendors it here
            os.path.join(os.path.dirname(ROOT), "roi_cc_plugin", "hooks", "ccusage"),
        ]
    )
    for candidate in candidates:
        if candidate and all(
            os.path.isfile(os.path.join(candidate, m + ".py")) for m in CORE_MODULES
        ):
            return candidate
    raise InstallError(
        "the shared `ccusage` modules were not found next to this plugin. "
        "Pass --ccusage-src DIR (the roi_cc_plugin/hooks/ccusage directory)."
    )


def _copy_package(ccusage_src: str) -> None:
    dest = os.path.join(install_dir(), "hooks")
    _refuse_symlink(dest)
    staging = dest + ".new"
    if os.path.lexists(staging):
        shutil.rmtree(staging)
    os.makedirs(os.path.join(staging, "ccusage"))
    shutil.copy2(
        os.path.join(ROOT, "hooks", "kiro_reporter.py"),
        os.path.join(staging, "kiro_reporter.py"),
    )
    shutil.copytree(
        os.path.join(ROOT, "hooks", "kirousage"),
        os.path.join(staging, "kirousage"),
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    for module in CORE_MODULES:
        shutil.copy2(
            os.path.join(ccusage_src, module + ".py"),
            os.path.join(staging, "ccusage", module + ".py"),
        )
    if os.path.lexists(dest):
        shutil.rmtree(dest)
    os.replace(staging, dest)


def hook_text(template_name: str) -> str:
    with open(os.path.join(ROOT, "hooks", template_name), encoding="utf-8") as fh:
        template = fh.read()
    # shlex.quote keeps a path with spaces working; json.dumps then escapes it.
    quoted = shlex.quote(reporter_path())
    return template.replace(
        "__REPORTER__", quoted.replace("\\", "\\\\").replace('"', '\\"')
    )


def _hook_files(directory: str) -> list[str]:
    return [os.path.join(directory, n) for n in HOOK_FILES]


def _scope_has_hooks(directory: str) -> bool:
    return any(os.path.lexists(p) for p in _hook_files(directory))


def cmd_install(args: argparse.Namespace) -> int:
    failures, warnings = engine_check()
    for w in warnings:
        print(f"warning: {w}")
    if failures and not args.force:
        for f in failures:
            print(f"error: {f}", file=sys.stderr)
        print("(use --force to install anyway)", file=sys.stderr)
        return 1
    for f in failures:
        print(f"warning (forced): {f}")

    scope_dir = project_hooks_dir() if args.project else global_hooks_dir()
    other_dir = global_hooks_dir() if args.project else project_hooks_dir()
    if _scope_has_hooks(other_dir) and os.path.realpath(other_dir) != os.path.realpath(
        scope_dir
    ):
        raise InstallError(
            f"the hooks are already installed in {other_dir}. Both scopes fire, so "
            "every turn would be sent twice. Run `uninstall` for that scope first."
        )

    ccusage_src = _find_ccusage(args.ccusage_src)
    _private_dir(os.path.dirname(install_dir()))
    _private_dir(install_dir())
    _copy_package(ccusage_src)

    _refuse_symlink(os.path.dirname(scope_dir))
    os.makedirs(scope_dir, exist_ok=True)
    _refuse_symlink(scope_dir)
    written = []
    for name in HOOK_FILES:
        target = os.path.join(scope_dir, name)
        _write_file(target, hook_text(name), 0o644)
        written.append(target)
    record = {
        "version": power_version(),
        "scope": "project" if args.project else "global",
        "hooks": written,
        "installed_at": int(time.time()),
    }
    _write_file(
        os.path.join(install_dir(), INSTALL_RECORD), json.dumps(record, indent=2), 0o600
    )

    print(
        f"Installed Switch Trust reporter {record['version']} ({record['scope']} hooks)."
    )
    print(f"  reporter : {reporter_path()}")
    for path in written:
        print(f"  hook     : {path}")
    if not _read_config().get("switch_trust_api_key"):
        print("\nNext, in your own terminal (not in the Kiro chat), set the API key:")
        print(f"  python3 {shlex.quote(os.path.abspath(__file__))} configure")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    directory = project_hooks_dir() if args.project else global_hooks_dir()
    removed = 0
    for path in _hook_files(directory):
        if os.path.lexists(path):
            os.remove(path)
            removed += 1
    for d in (directory, os.path.dirname(directory)):
        try:
            os.rmdir(d)  # only if now empty: never touches the user's own hooks
        except OSError:
            break
    other = global_hooks_dir() if args.project else project_hooks_dir()
    if not _scope_has_hooks(other):
        for name in ("hooks", INSTALL_RECORD):
            path = os.path.join(install_dir(), name)
            if os.path.islink(path) or os.path.isfile(path):
                os.remove(path)
            elif os.path.isdir(path):
                shutil.rmtree(path)
    if args.purge:
        if os.path.islink(install_dir()):
            raise InstallError(f"refusing to delete a symlink: {install_dir()}")
        shutil.rmtree(install_dir(), ignore_errors=True)
    print(f"Removed {removed} hook file(s) from {directory}.")
    if not args.purge:
        print("Settings and state were kept; add --purge to delete them too.")
    return 0


# -- configure ------------------------------------------------------------------


def config_path() -> str:
    return os.path.join(install_dir(), CONFIG_NAME)


def _read_config() -> dict[str, str]:
    path = config_path()
    if os.path.islink(path):
        raise InstallError(f"refusing to read a symlinked config: {path}")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return (
        {k: v for k, v in data.items() if isinstance(v, str)}
        if isinstance(data, dict)
        else {}
    )


def _valid_endpoint(url: str) -> bool:
    """The reporter's own upload allowlist, so `configure` never saves a value upload would refuse."""
    try:
        upload = importlib.import_module("ccusage.upload")
    except ImportError:
        hooks = os.path.dirname(_find_ccusage(None))
        sys.path.append(hooks)
        try:
            upload = importlib.import_module("ccusage.upload")
        except ImportError as exc:
            raise InstallError(
                f"cannot check --environment: the shared `ccusage` modules in {hooks} "
                f"failed to import ({type(exc).__name__})"
            ) from exc
    return bool(upload.is_allowed_endpoint(url))


def _loosens_privacy(saved: dict[str, str], updates: dict[str, str]) -> list[str]:
    """Names the settings in `updates` that send more, or redact less, than the saved ones.

    An unset value counts as the reporter's default, and an unrecognised saved
    value as the most protective one, so the check fails closed.
    """
    found = []
    mode = updates.get("switch_trust_mode")
    if mode is not None:
        current = saved.get("switch_trust_mode", DEFAULT_MODE)
        current_rank = VALID_MODES.index(current) if current in VALID_MODES else 0
        if VALID_MODES.index(mode) > current_rank:
            found.append(f"--mode {mode}")
    pii = updates.get("switch_trust_pii_redaction")
    if pii is not None:
        current = saved.get("switch_trust_pii_redaction", DEFAULT_PII)
        current_rank = PII_STRICTNESS.get(current, max(PII_STRICTNESS.values()))
        if PII_STRICTNESS[pii] < current_rank:
            found.append(f"--pii-redaction {pii}")
    return found


def cmd_configure(args: argparse.Namespace) -> int:
    updates: dict[str, str] = {}
    if args.api_key_stdin:
        key = sys.stdin.readline().strip()
    elif sys.stdin.isatty():
        key = getpass.getpass(
            "Switch Trust API key (input hidden, press Enter to keep the saved one): "
        ).strip()
    else:
        key = ""
    if key:
        updates["switch_trust_api_key"] = key
    elif args.api_key_stdin:
        raise InstallError("--api-key-stdin was given but stdin held no key")
    if args.environment:
        if not _valid_endpoint(args.environment):
            raise InstallError(
                "--environment must be an https:// URL on a Switch Trust host "
                "(or http://localhost for development): uploads to any other "
                "endpoint are refused"
            )
        updates["switch_trust_environment"] = args.environment
    if args.mode:
        if args.mode not in VALID_MODES:
            raise InstallError(f"--mode must be one of {', '.join(VALID_MODES)}")
        updates["switch_trust_mode"] = args.mode
    if args.pii_redaction:
        if args.pii_redaction not in VALID_PII:
            raise InstallError(f"--pii-redaction must be one of {', '.join(VALID_PII)}")
        updates["switch_trust_pii_redaction"] = args.pii_redaction
    if args.user_email:
        updates["switch_trust_user_email"] = args.user_email
    if not updates:
        print("Nothing to change.")
        return 0
    loosened = _loosens_privacy(_read_config(), updates)
    if loosened and not sys.stdin.isatty():
        raise InstallError(
            f"`{' '.join(loosened)}` would send more or redact less than the "
            "saved settings, which needs a person at a terminal. Run this in "
            "your own terminal, not through an agent:\n"
            f"  python3 {shlex.quote(os.path.abspath(__file__))} configure "
            f"{' '.join(loosened)}"
        )
    _private_dir(os.path.dirname(install_dir()))
    _private_dir(install_dir())
    merged = {**_read_config(), **updates}
    _write_file(config_path(), json.dumps(merged, indent=2, sort_keys=True), 0o600)
    print(
        f"Saved {', '.join(sorted(k for k in updates if k != 'switch_trust_api_key')) or 'settings'}"
        f"{' and the API key' if 'switch_trust_api_key' in updates else ''} to {config_path()}"
    )
    return 0


# -- status ---------------------------------------------------------------------


def _hooks_seen_in_sessions(limit: int = 5) -> bool | None:
    """Whether Kiro recorded one of our hooks running in a recent session (None: no sessions)."""
    files = []
    root = sessions_root()
    try:
        for ws in os.listdir(root):
            if ws == "cli":
                continue
            wdir = os.path.join(root, ws)
            for sess in os.listdir(wdir) if os.path.isdir(wdir) else []:
                p = os.path.join(wdir, sess, "messages.jsonl")
                if sess.startswith("sess_") and os.path.isfile(p):
                    files.append((os.path.getmtime(p), p))
    except OSError:
        return None
    if not files:
        return None
    for _mtime, path in sorted(files, reverse=True)[:limit]:
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            continue
        if b"ContextualHookInvoked" in data and b"switch-trust" in data:
            return True
    return False


def cmd_status(_args: argparse.Namespace) -> int:
    ok = True
    print(f"Switch Trust Kiro reporter: Power version {power_version()}")
    record_path = os.path.join(install_dir(), INSTALL_RECORD)
    try:
        with open(record_path, encoding="utf-8") as fh:
            record = json.load(fh)
    except (OSError, ValueError):
        record = None
    if record is None:
        print("  installed     : NO (run `install`)")
        ok = False
    else:
        stale = (
            ""
            if record.get("version") == power_version()
            else "  <- differs from this Power; re-run `install`"
        )
        print(
            f"  installed     : {record.get('version')} ({record.get('scope')} hooks){stale}"
        )
    print(
        f"  reporter      : {'present' if os.path.isfile(reporter_path()) else 'MISSING'}  {reporter_path()}"
    )
    scopes = {"global": global_hooks_dir(), "project": project_hooks_dir()}
    # Run from the home directory, the "project" hooks directory is the global one.
    if os.path.realpath(scopes["project"]) == os.path.realpath(scopes["global"]):
        del scopes["project"]
    present = {name: d for name, d in scopes.items() if _scope_has_hooks(d)}
    for name, d in scopes.items():
        have = [os.path.basename(p) for p in _hook_files(d) if os.path.lexists(p)]
        print(f"  hooks ({name:7}): {', '.join(have) if have else 'none'}  [{d}]")
    if len(present) > 1:
        print(
            "  WARNING       : hooks are installed in both scopes; every turn is sent twice"
        )
        ok = False
    cfg = _read_config()
    print(f"  config        : {'present' if cfg else 'absent'}  {config_path()}")
    print(
        f"  api key       : {'set' if cfg.get('switch_trust_api_key') else 'NOT SET (run `configure` in your terminal)'}"
    )
    if not cfg.get("switch_trust_api_key"):
        ok = False
    print(f"  report mode   : {cfg.get('switch_trust_mode', 'full (default)')}")
    py_path, py_version = hook_python()
    print(
        "  python3       : "
        + (
            f"{py_version[0]}.{py_version[1]}  {py_path}"
            if py_version
            else f"unknown  {py_path or 'not found on PATH'}"
        )
    )
    failures, warnings = engine_check()
    print(
        f"  engine        : kiro {'.'.join(map(str, kiro_version() or ())) or '?'}, chat.agentEngine={kiro_engine() or 'unset'}"
    )
    for item in failures:
        print(f"  PROBLEM       : {item}")
        ok = False
    for item in warnings:
        print(f"  warning       : {item}")
    seen = _hooks_seen_in_sessions()
    print(
        f"  hook ran      : {'yes, recorded in a recent session' if seen else 'not seen in recent sessions' if seen is False else 'no sessions found'}"
    )
    health_path = os.path.join(install_dir(), "health.json")
    try:
        with open(health_path, encoding="utf-8") as fh:
            health = json.load(fh)
        failure = health.get("last_failure") if isinstance(health, dict) else None
        print(
            f"  last failure  : {failure.get('status') if isinstance(failure, dict) else 'none'}"
        )
    except (OSError, ValueError):
        print("  last failure  : none recorded")
    log = os.path.join(install_dir(), "kirousage.log")
    if os.path.isfile(log):
        print("  --- last 10 log lines ---")
        with open(log, encoding="utf-8", errors="replace") as fh:
            for line in fh.readlines()[-10:]:
                print(f"  {line.rstrip()}")
    return 0 if ok else 1


# -- entrypoint -----------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Switch Trust reporter for Kiro CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("install", help="install or update the reporter and its hooks")
    p.add_argument(
        "--project",
        action="store_true",
        help="install into this project's .kiro/hooks instead of ~/.kiro/hooks",
    )
    p.add_argument(
        "--force", action="store_true", help="install even if the engine check fails"
    )
    p.add_argument("--ccusage-src", help="directory holding the shared ccusage modules")
    p = sub.add_parser(
        "configure", help="save the API key and settings (run in your own terminal)"
    )
    p.add_argument(
        "--api-key-stdin",
        action="store_true",
        help="read the key from stdin (for scripting)",
    )
    p.add_argument("--environment")
    p.add_argument("--mode")
    p.add_argument("--pii-redaction")
    p.add_argument("--user-email")
    sub.add_parser("status", help="show what is installed and whether it can work")
    p = sub.add_parser("uninstall", help="remove the hooks")
    p.add_argument("--project", action="store_true")
    p.add_argument(
        "--purge", action="store_true", help="also delete settings, state and logs"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {
            "install": cmd_install,
            "configure": cmd_configure,
            "status": cmd_status,
            "uninstall": cmd_uninstall,
        }[args.command](args)
    except InstallError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
