"""installer/install.py in a throwaway HOME. Nothing here touches a real ~/.kiro."""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys

import pytest

import install
from kirousage.kiro_config import KIRO

KEY = "sk_live_super_secret_value"


@pytest.fixture(autouse=True)
def _engine_v3(monkeypatch):
    """Default: a healthy 3.x install on a new enough Python. Tests override via
    _kiro() and _python()."""
    _kiro(monkeypatch, "3.3.0", "v3")
    _python(monkeypatch, "/usr/local/bin/python3", (3, 12))


def _python(monkeypatch, path, version):
    monkeypatch.setattr(install, "hook_python", lambda: (path, version))


def _kiro(monkeypatch, version, engine):
    def fake(args):
        if version is None:
            return 127, ""
        if args[1:] == ["--version"]:
            return 0, f"kiro-cli {version}\n"
        if args[1:] == ["settings", "chat.agentEngine"]:
            return (0, f"{engine}\n") if engine else (1, "error: No value associated\n")
        return 1, ""

    monkeypatch.setattr(install, "_run", fake)


def _main(*argv) -> int:
    return install.main(list(argv))


def _hooks(home, scope=".kiro/hooks"):
    return [os.path.join(str(home), scope, n) for n in install.HOOK_FILES]


def test_install_writes_package_and_both_hooks(_isolated_home, capsys) -> None:
    assert _main("install") == 0
    out = capsys.readouterr().out
    assert os.path.isfile(install.reporter_path())
    for path in _hooks(_isolated_home):
        data = json.load(open(path))
        (hook,) = data["hooks"]
        assert data["version"] == "v1" and hook["action"]["type"] == "command"
        argv = shlex.split(hook["action"]["command"])
        assert argv[0] == "python3" and argv[1] == install.reporter_path()
    triggers = {
        json.load(open(p))["hooks"][0]["trigger"] for p in _hooks(_isolated_home)
    }
    assert triggers == {"Stop", "SessionEnd"}
    assert "configure" in out  # tells the user how to set the key, in their terminal


def test_hook_timeout_exceeds_the_reporter_budget() -> None:
    from ccusage.config import HOOK_BUDGET_S

    for name, mode in (
        ("switch-trust-stop.json", "stop"),
        ("switch-trust-end.json", "end"),
    ):
        text = install.hook_text(name)
        assert json.loads(text)["hooks"][0]["timeout"] > HOOK_BUDGET_S[mode]


def test_command_survives_a_home_with_spaces(tmp_path, monkeypatch) -> None:
    weird = tmp_path / "my home 'x' \"q\""
    weird.mkdir()
    monkeypatch.setenv("HOME", str(weird))
    assert _main("install") == 0
    hook = json.load(open(_hooks(weird)[0]))["hooks"][0]
    assert shlex.split(hook["action"]["command"])[1] == install.reporter_path()


def test_installed_copy_runs_standalone_with_only_vendored_modules(
    _isolated_home,
) -> None:
    """Proves CORE_MODULES is complete: the copy needs nothing outside itself."""
    assert _main("install") == 0
    pkg = os.path.join(install.install_dir(), "hooks")
    assert sorted(os.listdir(os.path.join(pkg, "ccusage"))) == sorted(
        m + ".py" for m in install.CORE_MODULES
    )
    env = {"HOME": str(_isolated_home), "PATH": os.environ.get("PATH", "")}
    proc = subprocess.run(
        [sys.executable, os.path.join(pkg, "kiro_reporter.py"), "status"],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(_isolated_home),
        timeout=60,
    )
    assert proc.returncode == 0 and "kirousage plugin status" in proc.stdout, (
        proc.stdout + proc.stderr
    )
    hook = subprocess.run(
        [sys.executable, os.path.join(pkg, "kiro_reporter.py"), "stop"],
        input='{"hook_event_name": "Stop", "session_id": "sess_x"}',
        capture_output=True,
        text=True,
        env=env,
        cwd=str(_isolated_home),
        timeout=60,
    )
    assert hook.returncode == 0 and "import failed" not in hook.stderr


def test_install_is_idempotent_and_keeps_config_and_state(_isolated_home) -> None:
    assert _main("install") == 0
    assert _main("configure", "--mode", "text") == 0
    with open(os.path.join(install.install_dir(), "abc.cursor"), "w") as fh:
        fh.write("1:t")
    before = [open(p).read() for p in _hooks(_isolated_home)]
    assert _main("install") == 0
    assert [open(p).read() for p in _hooks(_isolated_home)] == before
    assert json.load(open(install.config_path()))["switch_trust_mode"] == "text"
    assert os.path.isfile(os.path.join(install.install_dir(), "abc.cursor"))


def test_reinstall_replaces_a_stale_package(_isolated_home) -> None:
    assert _main("install") == 0
    stale = os.path.join(install.install_dir(), "hooks", "kirousage", "leftover.py")
    open(stale, "w").write("x")
    assert _main("install") == 0
    assert not os.path.exists(stale)


def test_refuses_to_write_through_symlinks(_isolated_home, tmp_path, capsys) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (_isolated_home / ".kiro").mkdir()
    os.symlink(elsewhere, _isolated_home / ".kiro" / "hooks")
    assert _main("install") == 1
    assert "symlink" in capsys.readouterr().err
    assert os.listdir(elsewhere) == []


def test_refuses_a_symlinked_hook_file(_isolated_home, tmp_path, capsys) -> None:
    (_isolated_home / ".kiro" / "hooks").mkdir(parents=True)
    target = tmp_path / "victim"
    target.write_text("keep")
    os.symlink(target, _hooks(_isolated_home)[0])
    assert _main("install") == 1
    assert target.read_text() == "keep"


def test_refuses_a_symlinked_install_dir(_isolated_home, tmp_path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (_isolated_home / ".switch-trust").mkdir()
    os.symlink(target, _isolated_home / ".switch-trust" / install.PLUGIN_DIRNAME)
    assert _main("install") == 1
    assert os.listdir(target) == []


def test_second_scope_is_refused_in_both_directions(
    _isolated_home, tmp_path, monkeypatch, capsys
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    assert _main("install") == 0
    assert _main("install", "--project") == 1
    assert "twice" in capsys.readouterr().err
    assert _main("uninstall") == 0
    assert _main("install", "--project") == 0
    assert _main("install") == 1
    assert os.path.isfile(project / ".kiro" / "hooks" / install.HOOK_FILES[0])


def test_status_flags_hooks_in_both_scopes(
    _isolated_home, tmp_path, monkeypatch, capsys
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.chdir(project)
    assert _main("install") == 0
    os.makedirs(project / ".kiro" / "hooks")
    for name in install.HOOK_FILES:
        (project / ".kiro" / "hooks" / name).write_text("{}")
    capsys.readouterr()
    assert _main("status") == 1
    assert "both scopes" in capsys.readouterr().out


# -- engine check -------------------------------------------------------------


def test_old_cli_without_v3_fails_and_force_overrides(
    _isolated_home, monkeypatch, capsys
) -> None:
    _kiro(monkeypatch, "2.37.1", None)
    assert _main("install") == 1
    assert "3.0.0" in capsys.readouterr().err
    assert not os.path.exists(install.reporter_path())
    assert _main("install", "--force") == 0
    assert os.path.isfile(install.reporter_path())


def test_old_cli_with_v3_saved_passes(_isolated_home, monkeypatch) -> None:
    _kiro(monkeypatch, "2.37.1", "v3")
    assert _main("install") == 0


def test_v2_engine_warns_but_installs(_isolated_home, monkeypatch, capsys) -> None:
    _kiro(monkeypatch, "3.3.0", "v2")
    assert _main("install") == 0
    assert "will not fire" in capsys.readouterr().out


def test_unset_engine_on_3x_installs_but_warns_about_scripted_runs(
    _isolated_home, monkeypatch, capsys
) -> None:
    _kiro(monkeypatch, "3.3.0", None)
    assert install.engine_check()[0] == []
    assert any("--no-interactive" in w for w in install.engine_check()[1])
    assert _main("install") == 0
    assert "chat.agentEngine v3" in capsys.readouterr().out


@pytest.mark.parametrize("printed", ["v3 (global)\n", '"v3"\n', "V3\n", "v3\n"])
def test_engine_value_is_parsed_from_real_output_formats(printed, monkeypatch) -> None:
    monkeypatch.setattr(install, "_run", lambda args: (0, printed))
    assert install.kiro_engine() == "v3"


def test_missing_kiro_cli_warns_not_fails(_isolated_home, monkeypatch, capsys) -> None:
    _kiro(monkeypatch, None, None)
    assert _main("install") == 0
    assert "skipped" in capsys.readouterr().out


def test_v2_only_sessions_warn(_isolated_home) -> None:
    os.makedirs(_isolated_home / ".kiro" / "sessions" / "cli")
    (_isolated_home / ".kiro" / "sessions" / "cli" / "a.json").write_text("{}")
    _, warnings = install.engine_check()
    assert any("V2-layout" in w for w in warnings)
    d = _isolated_home / ".kiro" / "sessions" / "wshash" / "sess_1"
    d.mkdir(parents=True)
    (d / "messages.jsonl").write_text("{}\n")
    assert install.engine_check() == ([], [])


# -- Python version of the hooks ------------------------------------------------


def test_old_python_fails_install_and_force_overrides(
    _isolated_home, monkeypatch, capsys
) -> None:
    _python(monkeypatch, "/usr/bin/python3", (3, 8))
    assert _main("install") == 1
    err = capsys.readouterr().err
    assert "/usr/bin/python3" in err and "3.8" in err and "3.9 or newer" in err
    assert not os.path.exists(install.reporter_path())
    assert _main("install", "--force") == 0
    assert "warning (forced)" in capsys.readouterr().out


def test_the_minimum_python_passes(_isolated_home, monkeypatch) -> None:
    _python(monkeypatch, "/usr/bin/python3", install.MIN_PYTHON)
    assert install.python_check() == ([], [])
    assert _main("install") == 0


def test_a_missing_python3_fails(_isolated_home, monkeypatch, capsys) -> None:
    _python(monkeypatch, None, None)
    failures, _ = install.python_check()
    assert failures and "not found on PATH" in failures[0]
    assert _main("install") == 1


def test_an_unreadable_python_version_warns_not_fails(
    _isolated_home, monkeypatch, capsys
) -> None:
    _python(monkeypatch, "/opt/odd/python3", None)
    assert install.python_check()[0] == []
    assert any("/opt/odd/python3" in w for w in install.python_check()[1])
    assert _main("install") == 0
    assert "check was skipped" in capsys.readouterr().out


def test_status_reports_the_python_and_flags_an_old_one(
    _isolated_home, monkeypatch, capsys
) -> None:
    assert _main("install") == 0
    capsys.readouterr()
    _main("status")
    assert "3.12  /usr/local/bin/python3" in capsys.readouterr().out
    _python(monkeypatch, "/usr/bin/python3", (3, 8))
    assert _main("status") == 1
    out = capsys.readouterr().out
    assert "PROBLEM" in out and "3.8" in out


def test_hook_python_reads_the_version_of_python3_on_path(monkeypatch) -> None:
    monkeypatch.undo()  # drop the autouse fakes; use the real PATH lookup
    monkeypatch.setattr(install.shutil, "which", lambda name: "/fake/python3")
    seen = []

    def fake(args):
        seen.append(args)
        return 0, "3.9\n"

    monkeypatch.setattr(install, "_run", fake)
    assert install.hook_python() == ("/fake/python3", (3, 9))
    assert seen[0][0] == "/fake/python3"
    monkeypatch.setattr(install, "_run", lambda args: (0, "Python 3.9.6\n"))
    assert install.hook_python() == ("/fake/python3", None)
    monkeypatch.setattr(install.shutil, "which", lambda name: None)
    assert install.hook_python() == (None, None)


# -- uninstall ----------------------------------------------------------------


def test_uninstall_removes_only_our_files(_isolated_home) -> None:
    assert _main("install") == 0
    mine = _isolated_home / ".kiro" / "hooks" / "my-own-hook.json"
    mine.write_text("{}")
    assert _main("configure", "--mode", "text") == 0
    assert _main("uninstall") == 0
    assert mine.exists()
    assert not any(os.path.lexists(p) for p in _hooks(_isolated_home))
    assert not os.path.exists(install.reporter_path())
    assert os.path.isfile(install.config_path())  # settings kept without --purge
    assert _main("uninstall") == 0  # idempotent


def test_uninstall_purge_and_empty_dirs(_isolated_home) -> None:
    assert _main("install") == 0
    assert _main("configure", "--mode", "text") == 0
    assert _main("uninstall", "--purge") == 0
    assert not os.path.exists(install.install_dir())
    assert not os.path.exists(_isolated_home / ".kiro" / "hooks")


# -- configure ----------------------------------------------------------------


def _key_from_stdin(monkeypatch, text=KEY + "\n"):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO(text))


def test_configure_stores_the_key_privately_and_never_prints_it(
    _isolated_home, monkeypatch, capsys
) -> None:
    _key_from_stdin(monkeypatch)
    assert (
        _main(
            "configure",
            "--api-key-stdin",
            "--mode",
            "condensed",
            "--user-email",
            "a@b.co",
        )
        == 0
    )
    out = capsys.readouterr()
    assert KEY not in out.out + out.err
    path = install.config_path()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(install.install_dir()).st_mode) == 0o700
    cfg = json.load(open(path))
    assert cfg == {
        "switch_trust_api_key": KEY,
        "switch_trust_mode": "condensed",
        "switch_trust_user_email": "a@b.co",
    }


def test_configure_merges_and_keeps_the_saved_key(_isolated_home, monkeypatch) -> None:
    _key_from_stdin(monkeypatch)
    assert _main("configure", "--api-key-stdin") == 0
    assert _main("configure", "--pii-redaction", "strict") == 0
    cfg = json.load(open(install.config_path()))
    assert (
        cfg["switch_trust_api_key"] == KEY
        and cfg["switch_trust_pii_redaction"] == "strict"
    )


@pytest.mark.parametrize(
    "args",
    [
        ("--mode", "everything"),
        ("--pii-redaction", "lots"),
        ("--environment", "http://evil.example"),
        ("--environment", "ftp://x"),
        ("--environment", "not a url"),
        ("--environment", "https://collector.example.net"),
        ("--environment", "https://evilswitchagents.ai"),
        ("--environment", "https://switchagents.ai.attacker.example"),
        ("--environment", "http://ingestion.switchagents.ai"),
    ],
)
def test_configure_rejects_bad_values(args, _isolated_home) -> None:
    assert _main("configure", *args) == 1
    assert not os.path.exists(install.config_path())


def test_configure_accepts_https_and_loopback_environment(_isolated_home) -> None:
    assert _main("configure", "--environment", "https://ingestion.switchagents.ai") == 0
    assert (
        _main("configure", "--environment", "https://ingestion.staging.switchagents.ai")
        == 0
    )
    assert _main("configure", "--environment", "http://127.0.0.1:8080") == 0


def _terminal(monkeypatch, on: bool) -> None:
    import io

    class Stdin(io.StringIO):
        def isatty(self) -> bool:
            return on

    monkeypatch.setattr("sys.stdin", Stdin(""))
    # At a terminal `configure` prompts for the key; Enter keeps the saved one.
    monkeypatch.setattr(install.getpass, "getpass", lambda _prompt: "")


def _saved() -> dict:
    return json.load(open(install.config_path()))


@pytest.mark.parametrize(
    "args",
    [
        ("--pii-redaction", "off"),
        ("--pii-redaction", "off", "--mode", "condensed"),
    ],
)
def test_configure_refuses_to_lower_redaction_without_a_terminal(
    args, _isolated_home, monkeypatch, capsys
) -> None:
    _terminal(monkeypatch, False)
    assert _main("configure", *args) == 1
    assert "terminal" in capsys.readouterr().err
    assert not os.path.exists(install.config_path())


def test_configure_refuses_to_send_more_without_a_terminal(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, True)
    assert _main("configure", "--mode", "none", "--pii-redaction", "strict") == 0
    _terminal(monkeypatch, False)
    for mode in ("condensed", "text", "full"):
        assert _main("configure", "--mode", mode) == 1
    assert _saved()["switch_trust_mode"] == "none"


def test_configure_allows_tightening_without_a_terminal(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, False)
    # The unset defaults are mode=full and pii=default, so these only tighten.
    assert _main("configure", "--mode", "text", "--pii-redaction", "strict") == 0
    assert _main("configure", "--mode", "condensed") == 0
    assert _main("configure", "--mode", "condensed", "--pii-redaction", "strict") == 0
    assert _saved() == {
        "switch_trust_mode": "condensed",
        "switch_trust_pii_redaction": "strict",
    }


def test_configure_allows_the_defaults_when_nothing_is_saved(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, False)
    assert _main("configure", "--mode", "full", "--pii-redaction", "default") == 0


def test_configure_lets_a_person_at_a_terminal_loosen(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, True)
    assert _main("configure", "--mode", "none", "--pii-redaction", "strict") == 0
    assert _main("configure", "--mode", "full", "--pii-redaction", "off") == 0
    assert _saved() == {
        "switch_trust_mode": "full",
        "switch_trust_pii_redaction": "off",
    }


def test_configure_treats_an_unrecognised_saved_value_as_the_most_protective(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, True)
    assert _main("configure", "--user-email", "a@b.co") == 0
    path = install.config_path()
    saved = _saved()
    saved.update(switch_trust_mode="bogus", switch_trust_pii_redaction="bogus")
    open(path, "w").write(json.dumps(saved))
    _terminal(monkeypatch, False)
    assert _main("configure", "--mode", "condensed") == 1
    assert _main("configure", "--pii-redaction", "default") == 1
    assert _main("configure", "--mode", "none", "--pii-redaction", "strict") == 0


def test_configure_changes_that_do_not_send_more_need_no_terminal(
    _isolated_home, monkeypatch
) -> None:
    _terminal(monkeypatch, False)
    assert _main("configure", "--user-email", "a@b.co") == 0
    assert _main("configure", "--environment", "https://ingestion.switchagents.ai") == 0


def test_configure_rejects_empty_stdin_key(_isolated_home, monkeypatch) -> None:
    _key_from_stdin(monkeypatch, "\n")
    assert _main("configure", "--api-key-stdin") == 1


def test_configure_refuses_a_symlinked_config(_isolated_home, tmp_path) -> None:
    assert _main("install") == 0
    target = tmp_path / "t.json"
    target.write_text("{}")
    os.symlink(target, install.config_path())
    assert _main("configure", "--mode", "text") == 1
    assert target.read_text() == "{}"


# -- status -------------------------------------------------------------------


def test_status_reports_and_never_prints_the_key(
    _isolated_home, monkeypatch, capsys
) -> None:
    assert _main("install") == 0
    _key_from_stdin(monkeypatch)
    assert _main("configure", "--api-key-stdin") == 0
    capsys.readouterr()
    assert _main("status") == 0
    out = capsys.readouterr().out
    assert (
        KEY not in out
        and "api key       : set" in out
        and "installed     : 0.1.0" in out
    )


def test_status_before_install_and_without_key_exits_nonzero(
    _isolated_home, capsys
) -> None:
    assert _main("status") == 1
    assert "installed     : NO" in capsys.readouterr().out


def test_status_flags_a_version_mismatch(_isolated_home, capsys) -> None:
    assert _main("install") == 0
    rec = os.path.join(install.install_dir(), install.INSTALL_RECORD)
    data = json.load(open(rec))
    data["version"] = "0.0.1"
    json.dump(data, open(rec, "w"))
    _main("status")
    assert "re-run `install`" in capsys.readouterr().out


def test_status_sees_a_recorded_hook_run(_isolated_home, capsys) -> None:
    assert _main("install") == 0
    d = _isolated_home / ".kiro" / "sessions" / "wshash" / "sess_1"
    d.mkdir(parents=True)
    (d / "messages.jsonl").write_text(
        '{"payload": {"type": "ContextualHookInvoked", "hook": "switch-trust-stop"}}\n'
    )
    _main("status")
    assert "hook ran      : yes" in capsys.readouterr().out


# -- the Power itself ---------------------------------------------------------


def test_manifest_matches_the_plugin_and_the_skill() -> None:
    manifest = json.load(open(os.path.join(install.ROOT, "plugin.json")))
    assert manifest["version"] == KIRO.sensor_version
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", manifest["name"])
    assert manifest["keywords"], "keywords are what activate a Power"
    skill = open(
        os.path.join(install.ROOT, "skills", "switch-trust-setup", "SKILL.md")
    ).read()
    assert skill.startswith("---\nname: switch-trust-setup\n")
    assert f"powers/installed/{manifest['name']}/installer/install.py" in skill
    assert "Never ask the user for the Switch Trust API key" in skill
    assert "--api-key" not in skill.replace("--api-key-stdin", "")


def test_isolation_survives_a_monkeypatch_undo(_isolated_home, monkeypatch) -> None:
    monkeypatch.undo()
    assert os.path.expanduser("~") == str(_isolated_home)


@pytest.mark.parametrize("name", install.HOOK_FILES)
def test_hook_templates_carry_no_invalid_matcher(name) -> None:
    """Kiro 3.x compiles `matcher` as a regex. `"*"` does not compile and silently
    disables the hook (observed on 3.3.0), and Stop/SessionEnd take no matcher."""
    hook = json.loads(install.hook_text(name))["hooks"][0]
    assert "matcher" not in hook


def test_run_from_home_the_project_scope_is_the_global_one(
    _isolated_home, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(_isolated_home)
    assert _main("install") == 0
    assert _main("install", "--project") == 0  # the same directory: not a second scope
    capsys.readouterr()
    _main("status")  # exits 1 only because no key is set; the scopes are what matter
    out = capsys.readouterr().out
    assert "both scopes" not in out and "hooks (global ): switch-trust-stop.json" in out
