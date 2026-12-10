# Security Policy

## Supported Versions

Security fixes are applied to the latest released version only. There is no
backport or long-term-support branch -- update to the latest release (see
the README) so fixes reach you.

| Version | Supported |
| ------- | --------- |
| latest  | ✅        |
| < latest | ❌       |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub
issues, discussions, or pull requests.

Instead, report them privately using GitHub's
[private vulnerability reporting](https://github.com/sandbox-quantum/switch-trust-kiro-plugin/security/advisories/new)
feature (the "Report a vulnerability" button under the repository's
**Security** tab). Note that private vulnerability reporting is only
available once this repository is public.

When reporting, please include as much of the following as possible:

- A description of the vulnerability and its potential impact
- Steps to reproduce or a proof of concept
- Affected version(s)
- Any suggested remediation

We will acknowledge receipt of your report promptly and work with you on a
coordinated disclosure. Please give us a reasonable amount of time to
address the issue before any public disclosure.

## Scope

This policy covers the `switch-trust-kiro-plugin` package in this repository.

The plugin runs locally, as two Kiro hooks on every `Stop` and `SessionEnd`, and
reports usage data to a fixed ingestion endpoint. Its security-relevant surface
is:

- **Credential handling.** The Switch Trust API key is read only from
  `~/.switch-trust/roi_kiro_plugin/config.json`, a file in your home directory
  created `0600` in a `0700` directory. A symlink there is refused, and a project
  directory is never read, so a committed repository file cannot supply or
  replace the key. The installer never reads the key from a chat or the
  environment: `configure` takes it from a hidden prompt or standard input. The
  key is sent only in the request's `Authorization: ApiKey ...` header, is never
  written to the on-disk log or state files, and is never printed (`status`
  reports only whether one is set); only a one-way SHA-256 hash of
  `endpoint + api_key` is kept, to key local circuit-breaker/retry state.
- **Environment.** Kiro runs hooks with its full environment, which can hold
  secrets. The reporter reads nothing from it and sends nothing from it.
- **Endpoint allowlisting.** The ingestion endpoint must be `https://` on an
  allowlisted `switchagents.ai` host, or `http://localhost` / `http://127.0.0.1`
  for local development -- anything else is refused before the key is ever
  attached to a request.
- **No redirect following.** The HTTP client refuses to follow 3xx redirects, so
  the `Authorization` header can never be replayed to a different (or
  downgraded) host by a malicious or misconfigured server.
- **Untrusted input.** The session id Kiro passes to a hook is validated before
  it is used to find a file, and the resolved transcript must stay under
  `~/.kiro/sessions/`.
- **The installer.** It writes only to `~/.switch-trust/roi_kiro_plugin/` and to
  its own two hook files, refuses to write through a symlink, and removes only
  the files it installed.
- **Local state.** State and the debug log are created `0700`/`0600`, not
  world-readable, despite holding email, session IDs and error response bodies.
- **Redaction is best-effort, not a guarantee.** In every report mode,
  pattern-based redaction strips recognizable secrets (cloud/API keys, PEM
  blocks, JWTs, `password=`-style assignments) and, by default, structured
  personal data (payment cards, national IDs, IBANs, and keyword-labelled
  passport/driver's-licence/MRN/date-of-birth values -- see
  `switch_trust_pii_redaction`) before anything is sent, but neither can catch
  everything -- see the README's Data & Privacy section. If your repository or
  shell output may contain regulated data, use `condensed` or `none` instead of
  relying on redaction.

Reports related to any of the above are especially welcome, as are reports about
dependency vulnerabilities (this plugin has none at runtime -- pure Python 3
standard library).

## Release integrity

This repository's `main` branch and `v*` release tags are protected by repository
rulesets: pushes require an approved, code-owner-reviewed pull request with no
stale or force-pushed approvals, and tag creation is limited to the release
owners team,
[`@sandbox-quantum/switch-trust-plugin-release`](.github/CODEOWNERS).
`plugin.json`'s `version` and the sensor's wire-protocol version are asserted to
match in CI, so the version a release tag names is the version every subsequent
report actually declares itself as.
