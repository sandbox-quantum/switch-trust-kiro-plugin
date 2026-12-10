# switch-trust-kiro-plugin — Kiro CLI usage & cost reporter

**See what Kiro is actually costing you.**

A plugin for the Kiro CLI that reports your usage — conversations and the
credits they cost — to the Switch Trust platform, so your Switch Trust cost/ROI
dashboards reflect real Kiro consumption, per user and per repo, over time. Once
installed it runs quietly in the background through two Kiro hooks; no
dependencies to install, nothing to run day-to-day.

## Requirements

- **Kiro CLI 3.0 or later, on the V3 engine.** The hooks only fire on V3.
  Kiro's 3.x release makes V3 the default for interactive sessions; scripted runs
  (`--no-interactive`) were observed to use the older engine unless you set it,
  so run `kiro-cli settings chat.agentEngine v3`. The installer checks this and
  tells you what to change.
- Python 3.9 or later on your `PATH` as `python3` (standard library only).
- macOS or Linux.

## Install

```sh
git clone https://github.com/sandbox-quantum/switch-trust-kiro-plugin
cd switch-trust-kiro-plugin
python3 installer/install.py install
```

The installer copies the reporter to `~/.switch-trust/roi_kiro_plugin/` and adds
two hook files, `switch-trust-stop.json` and `switch-trust-end.json`, to
`~/.kiro/hooks/`. It is safe to run again, which is also how you update. Use
`--project` to install into the current project's `.kiro/hooks/` instead; it
refuses to install into both, because both would fire and every turn would be
sent twice.

Then set your API key **in your own terminal**, not in a Kiro chat (a chat
passes through the model and Kiro's backend):

```sh
python3 installer/install.py configure
```

It prompts for the key without echoing it and saves it to
`~/.switch-trust/roi_kiro_plugin/config.json`, readable only by you. For
scripting, `configure --api-key-stdin` reads the key from standard input.

Check the result any time:

```sh
python3 installer/install.py status
```

`status` shows what is installed, whether a key is set (never the key itself),
whether the hooks are present and have run, the engine check, and the tail of
the log.

### As a Kiro Power

The repository is also a Kiro Power. After `kiro-cli powers install
<path to this clone>`, ask Kiro to "set up Switch Trust"; the bundled skill runs
the installer for you and tells you to run `configure` yourself. The Power only
carries the files: the installer does the work, and you can always run it
directly as above.

### Update and uninstall

Update: `git pull`, then `python3 installer/install.py install`. `status` warns
when the installed version differs from the one in the clone.

Uninstall: `python3 installer/install.py uninstall`. It removes only the files it
installed and keeps your settings and state; add `--purge` to delete those too.

## How it works

Kiro runs the `Stop` hook after each turn and the `SessionEnd` hook when a
session ends. The reporter reads that session's transcript under
`~/.kiro/sessions/`, and sends the turns that have ended since its last report.

- `Stop` runs before Kiro finalizes the turn that just ended, so a `Stop` report
  covers the turns before it, and the last turn of a session is sent by
  `SessionEnd`.
- `SessionEnd` does not always run (a scripted run, a crash, a closed terminal).
  On every hook run the reporter also sends any other session that has been idle
  for five minutes and still has unreported turns, so a missed `SessionEnd` costs
  a delay, not the data.
- `Stop` reports are throttled to about one a minute unless a lot of credit has
  accumulated.
- If anything goes wrong the reporter exits quietly: it never blocks or fails a
  Kiro session. Failed sends are retried on the next run.

## Credits and cost

Kiro reports credits, not tokens, and does not say which model it used. Each
turn's credits are sent as **microcredits** (one credit is 1,000,000) of a
pseudo-model named `kiro-credits`, priced server-side at the list rate of $0.02
per credit, so your dashboards show dollars. Organizations on a different rate
(such as Teams or Enterprise) can have their own rate applied on the Switch Trust
side.

So, **in Switch Trust views, the token counts for Kiro rows are microcredits, not
tokens.**

## Report modes

The `switch_trust_mode` setting controls how much conversation detail is sent.
Set it with `python3 installer/install.py configure --mode <mode>`.

| Mode | What's collected |
| --- | --- |
| `full` (default) | Real prompts and responses, plus tool calls and tool results (commands run, file contents, tool output). |
| `text` | Real prompts and responses. No tool calls or results. |
| `condensed` | Credits and a one-line session summary only. No real conversation content. |
| `none` | Nothing — reporting is fully disabled. |

In every mode, Kiro's internal reasoning is never sent. See [Data &
Privacy](#data--privacy) for exactly what each mode sends and why `full` is the
default.

## Settings

All settings live in `~/.switch-trust/roi_kiro_plugin/config.json` and are
changed with `install.py configure`. Only this file is read: a repository you
open cannot change your key, mode, endpoint or redaction.

| Key | `configure` option | Meaning |
| --- | --- | --- |
| `switch_trust_api_key` | prompt, or `--api-key-stdin` | Your Switch Trust API key (required) |
| `switch_trust_environment` | `--environment` | Ingestion URL (default `https://ingestion.switchagents.ai`) |
| `switch_trust_mode` | `--mode` | `none`, `condensed`, `text` or `full` (default `full`) |
| `switch_trust_pii_redaction` | `--pii-redaction` | `default`, `strict` or `off` (default `default`) |
| `switch_trust_user_email` | `--user-email` | Attribution override; see [Data & Privacy](#data--privacy) |

## PII redaction

Before anything is sent, the plugin also replaces structured personal data on
your machine, in every mode (including the `condensed` title, repo and branch
string). This is pattern-based and **best-effort**: it reduces exposure, it
does not guarantee removal. The **PII Redaction** setting
(`switch_trust_pii_redaction`, set with `install.py configure --pii-redaction`) chooses what is replaced:

| Setting | What's replaced |
| --- | --- |
| `default` | **Email addresses**, together with the display name in `Name <address>` forms such as git `Author:` lines, `Co-authored-by:` trailers and package `author` fields. **IP addresses**, IPv4 and IPv6 (including compressed and IPv4-mapped forms), public and private alike: Legal treats an IP address as personal data, and a private address (`10.x`, `172.16–31.x`, `192.168.x`, `100.64.x`, link-local, `fc00::/7`) can still identify a person's machine. **Payment card numbers** with a known issuer prefix (Visa, Mastercard, Amex, Discover) and a valid Luhn check digit — in prose, CSV, SQL and JSON, including JSON numbers. **National ID numbers** that pass their check-digit or structure rules: US Social Security numbers in `123-45-6789` form that pass the SSA validity rules; UK National Insurance numbers (`AB123456C`, `AB 12 34 56 C`, `AB-12-34-56-C`, `AB 123456 C`), Spanish DNI/NIE numbers and Italian codici fiscali wherever they appear in upper case; Indian PANs in upper case, which have no public checksum and are matched by shape and their fourth-letter holder-type code only; French NIR, Indian Aadhaar and Belgian national numbers in their usual grouped forms (`1 84 12 76 451 089 46`, `2341 2341 2346`, `85.07.30-033.28`); and Canadian SINs, Dutch BSNs, Polish PESELs, 9-digit SSNs, lower-case NINO, PAN and DNI/NIE values, dashed Aadhaar numbers, and the ungrouped NIR, Aadhaar and Belgian forms only right after a label such as `SIN`, `BSN`, `PESEL`, `SSN`, `NINO`, `NI number`, `PAN`, `DNI`, `NIE`, `Aadhaar`, `NIR` or `rijksregisternummer`, or under a matching JSON key. **IBANs** with a valid checksum. **Passport, driver's licence and medical-record numbers, and dates of birth**, only right after a label such as `passport no.`, `driver's license`, `MRN`, `DOB` or `date of birth`, or under a matching JSON key in tool input. |
| `strict` | Everything in `default`, plus phone numbers in `+<country code><number>` form and phone numbers right after a label such as `phone`, `mobile` or `fax`. |
| `off` | Nothing. Secret redaction still applies. |

There is no separate switch for email or IP addresses: `off` turns off all
PII redaction, and secret redaction still applies.

These are never replaced, because they identify infrastructure rather than
a person, or because replacing them would garble ordinary developer
output: loopback and unspecified addresses (`127.0.0.1`, `::1`, `0.0.0.0`),
documentation ranges (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`,
`2001:db8::/32`), multicast and reserved ranges, well-known public DNS
resolvers (`1.1.1.1`, `8.8.8.8`, `9.9.9.9` and their IPv6 equivalents),
cloud metadata endpoints (`169.254.169.254`, `fd00:ec2::254`, the ECS and
EKS agent addresses, Azure's `168.63.129.16`, Alibaba's
`100.100.100.200`), macOS's loopback-interface `fe80::1`,
network ranges written as CIDR `/24` or wider, four-part version strings
that follow a cue such as `version`, `v`, `==` or `Chrome/`, or appear in
a file name or URL path, `git@host:` remotes, `@example.com` and `.test`
addresses, `name@2x.png` file names, `package@version` specifiers, and SSH
algorithm names such as `…@openssh.com`.

Each value is replaced with a numbered placeholder such as `[card-1]`,
`[email-1]`, `[ip-2]` or `[nino-1]`. Within one report (everything one hook
run sends) the same value gets the same placeholder and different values get
different ones, so repeated tool calls can still be told apart. Placeholders
are plain sequence numbers, not hashes, so they cannot be reversed; numbering
restarts with each report.

Your own identity in the `agent` field (see [Data & Privacy](#data--privacy))
is attribution, not conversation content, and is sent unchanged.

It does **not** detect: names outside `Name <address>` forms, postal
addresses, phone numbers (outside `strict`), national ID numbers from other
countries, IDs that need a label when none is next to them, dates of birth
with no label next to them, IP addresses written in other notations (a
single integer, hex, or embedded in a host name such as
`ec2-54-12-88-3.compute.amazonaws.com`), or values split up or obfuscated.
EU national IDs are covered only where a reliable checksum exists, so, for
example, German, Swedish, Danish, Finnish and Portuguese numbers are not
detected. **Free-text special-category data — health conditions, religion,
political opinions, ethnicity, sexual orientation — is not detected at
all**; patterns cannot recognize it reliably.

It also replaces some look-alikes:

- well-known test card numbers, about 2–3% of random 16-digit order
  numbers, and card-like digit runs inside mostly-numeric hex IDs (an
  instance ID such as `i-4743355369860f07b` can become `i-[card-1]f07b`);
- most values shaped like `123-45-6789` (such as part numbers), unless a
  label such as `order id` or `part` sits right before them;
- about 38% of random upper-case `ABCDE1234F`-shaped codes (anything with
  a valid PAN holder-type letter in fourth place) and about 9% of random
  `AB123456C`-shaped codes (NINO rules), unless a label such as `part`,
  `sku`, `model` or `order id` sits right before them;
- about 8% of random space-grouped 12-digit numbers (`1234 5678 9012`, the
  Aadhaar check) and about 4% of 8-digit-plus-letter codes (`12345678Z`,
  the Spanish check letter);
- public-range dotted numbers that are not addresses, such as
  specification section numbers (`22.1.5.1`) and versions with no cue;
- the addresses of bots and role accounts (`noreply@…`, service accounts),
  which are replaced like anyone else's.

The setting is read only from your own config file, so a repository you open
cannot change it.

## Data & Privacy

This is usage reporting, not anonymous telemetry — it is attributed to you and
your repository, and it runs on every `Stop` and `SessionEnd`. In every mode
except `none`, each report sent to the ingestion endpoint (default
`https://ingestion.switchagents.ai`, always a `switchagents.ai` subdomain)
includes your identity (email), your repository's name and a one-way hash of its
git origin URL (used to group usage by repo without storing the URL itself), the
Kiro session ID, timestamps, the pseudo-model name `kiro-credits`, and the
credits as microcredits.

`condensed` additionally includes the current git branch and Kiro's own
generated one-line session title, combined into a single summary string — no real
conversation text. If Kiro has not generated a title yet (it first stores your
prompt as the title), a placeholder is sent instead, so `condensed` never sends
your prompt.

`text` and `full` additionally include the real prompt and response text for each
turn. `full` also includes tool calls and tool results — commands run, file
contents, and other tool output — as they appear in the session transcript,
including any third-party data that happens to be in them. Redaction of
recognizable secrets and of structured personal data (see [PII
redaction](#pii-redaction)) is best-effort — it reduces exposure, it does not
guarantee removal.

**`full` is the default mode, and it sends real conversation content** — prompts,
responses, and tool inputs/outputs such as shell commands and file contents.
Switch Trust's ROI recommendations are built from that content, which is why
`full` is the default. If your organization's data-handling policies require
sending less, change the mode with `configure --mode` — see [Report
modes](#report-modes) above.

**Who can see it:** reports are visible to every member of your Switch Trust
organization, whatever their role. Your prompts, responses and (in `full` mode)
tool output can be read by your colleagues there.

**To turn this off:** set the mode to `none` with `install.py configure --mode
none`, or uninstall. There is no per-session consent prompt — the setting applies
to every session until you change it.

Exactly what each field contains, by mode:

| Field | `full` (default) | `text` | `condensed` | `none` |
| --- | --- | --- | --- | --- |
| `session_id` | Kiro session id | same | same | not sent |
| `agent` | `Kiro — <your email>` (per-user attribution) | same | same | not sent |
| `model` | `kiro-credits` (Kiro does not expose the real model) | same | same | not sent |
| `input_tokens` | microcredits for that turn | same as `full` | microcredits for the whole reported window | not sent |
| `output_tokens` | always 0 | same | same | not sent |
| `prompt` | the real user message text for that turn, plus any tool results fed back to the model (command output, file contents) | the real user message text for that turn | `<session title> (<repo>:<branch>)` — no real conversation text | not sent |
| `response` | the real assistant reply text for that turn, plus any tool calls the assistant made (commands run, files edited) | the real assistant reply text for that turn | never sent (left empty) | not sent |
| `app_info` | repository name, and a one-way SHA-256 hash of its git origin URL (sent as `slotid`) | same | same | not sent |
| `timestamp` | time the turn ended | same as `full` | end of the last turn in the reported window | not sent |

**Identity (`agent`'s `<your email>`):** resolved entirely locally, in order — the
`switch_trust_user_email` setting, then `git config user.email`, then your OS
login name, then left anonymous if none resolve. No cloud provider or identity
service is ever contacted to look this up.

**Prohibited Data:** our terms of service prohibit sending protected health
information, payment-card data, government ID numbers, or other special-category
personal data through this plugin. In `full` mode (the default), the plugin
forwards whatever text appears in the files and command output it is shown,
filtered only by best-effort, pattern-based redaction of secrets and of the
structured personal data listed in [PII redaction](#pii-redaction). Free-text
health or other special-category data is not detected. If your repository or
shell output may contain any of this data, use `condensed` or `text` mode, or
`none`.

**More:** [Privacy Policy](https://docs.switchagents.ai/legal/privacy-policy),
[Terms of Service](https://docs.switchagents.ai/legal/terms),
[Data Handling](https://docs.switchagents.ai/legal/data-handling),
[Data Protection Addendum](https://docs.switchagents.ai/legal/dpa).

## Observability / debugging

State and a log live in `~/.switch-trust/roi_kiro_plugin/`:

```
~/.switch-trust/roi_kiro_plugin/
├── config.json            # your settings, including the key (0600)
├── install.json           # what the installer installed, and its version
├── hooks/                 # the installed reporter
├── kirousage.log          # what ran, credits reported, HTTP result, errors
├── <session_id>.cursor    # last reported turn per session
├── <session_id>.opened    # session-open-sent marker
├── <session_id>.last_emit # throttle timestamp
├── <session_id>.seq       # next sequence number (modes text/full only)
└── <session_id>.meta      # which transcript the session's state belongs to
```

Quick checks:

- `python3 installer/install.py status` shows the install, the settings, the
  engine check and the tail of the log.
- If the log says `no switch_trust_api_key configured; skipping`, run `configure`.
- If `status` says the hooks have not run, check the engine
  (`kiro-cli settings chat.agentEngine` should print `v3`) and read Kiro's own
  log, `~/.kiro/logs/<run>/kiro.log`, for `[hooks]` warnings.
- If the log says `no V3 transcript for the hook's session_id`, the session was
  run on the older engine.

## Limitations

- Kiro's session files are not a documented format. The reporter skips what it
  does not recognise and logs a `schema drift?` line when a transcript has no
  readable turns, but a Kiro update could stop it reporting until the plugin is
  updated.
- The branch in `condensed` mode is read when the report is sent, which is not
  necessarily the branch the turn ran on.
- Kiro does not record which model it used, only credits.

## License

Source available, not open source: Apache 2.0 as limited by the Commons Clause
license condition, which excludes selling the software or a derivative of it. See
[LICENSE](LICENSE) for the full terms.
