# Changelog

All notable changes to this plugin are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the plugin uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security

- `install.py configure` now needs an interactive terminal for a change that
  sends more than the saved settings (`--mode` to a more verbose level) or
  redacts less (`--pii-redaction` to a less protective level), so Kiro's agent
  can no longer lower them. Tightening still works without one. An unset value
  counts as the default (`full`, `default`).
- `configure --environment` applies the reporter's own upload allowlist
  (`https://` on a Switch Trust host, or `http://localhost`), so it no longer
  saves an endpoint that the upload code would refuse, which stopped reporting
  silently.
- The shared redactor now also covers GitLab, Vault, SendGrid, Azure storage
  and PyPI tokens, `grep`-style output lines that start with a sensitive path,
  and sensitive path keys at any depth of a tool input.

### Added

- First version: reports Kiro CLI (V3 engine) usage to Switch Trust. Two hooks,
  `Stop` and `SessionEnd`, send each ended turn, with the same report modes
  (`full`, `text`, `condensed`, `none`) and the same secret and PII redaction as
  the other Switch Trust agent plugins. Credits are sent as "microcredits" of the
  pseudo-model `kiro-credits`.
- An installer, `installer/install.py`, with `install`, `configure`, `status`
  and `uninstall`, usable on its own or through the bundled Power.

### Fixed

- The hooks no longer fail silently on Python older than 3.11. `kirousage/transcript.py`
  imported `datetime.UTC`, so on stock macOS (`python3` is 3.9) the hook logged
  `import failed; hook disabled` and reported nothing, while `install` printed
  "Installed". The oldest supported Python is now 3.9, and a test checks the hook
  and installer modules against it.
- `install` and `status` check the `python3` the hooks will run (the one on `PATH`).
  Below 3.9, or with no `python3`, `install` refuses (`--force` overrides) and
  `status` reports a problem, instead of installing hooks that do nothing.
