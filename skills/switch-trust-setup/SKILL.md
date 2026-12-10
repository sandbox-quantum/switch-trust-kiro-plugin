---
name: switch-trust-setup
description: Install or check the Switch Trust usage-reporting hooks for Kiro CLI. Use when the user asks to set up, install, update, check or remove Switch Trust reporting.
---

# Switch Trust setup for Kiro

This Power reports Kiro usage to Switch Trust through two hooks. The hooks are
installed by one script that ships with this Power. Do not create, edit or copy
hook files yourself.

## Install or update

Run exactly this command and show the user its output:

```
python3 ~/.kiro/powers/installed/switch-trust-kiro/installer/install.py install
```

Re-running it is safe, and it is also how an updated Power is applied.

If it fails because the Kiro engine is not V3, tell the user what the message
says. Do not pass `--force` unless the user asks for it.

## The API key

**Never ask the user for the Switch Trust API key in this chat, and never accept
one pasted here:** it would pass through the model and Kiro's backend.

After installing, tell the user to run this in their own terminal, which prompts
for the key without echoing it:

```
python3 ~/.kiro/powers/installed/switch-trust-kiro/installer/install.py configure
```

## Check or remove

- Status: `python3 ~/.kiro/powers/installed/switch-trust-kiro/installer/install.py status`
- Remove the hooks: `python3 ~/.kiro/powers/installed/switch-trust-kiro/installer/install.py uninstall`
  (add `--purge` only if the user also wants the saved settings and state deleted).

`status` never prints the key. If asked what is being reported, explain that
the reporting mode (`none`, `condensed`, `text`, `full`) is a setting in the
user's own config file, set with `configure --mode`.

Never use `configure` to send more or redact less (a more verbose `--mode`, or
`--pii-redaction off` or `default` from `strict`). The script refuses that
without a terminal, so if the user asks for it, give them the command to run in
their own terminal instead of trying it. Tightening (`--mode condensed`,
`--pii-redaction strict`) is fine to run for them. Do not edit the config file
directly either.
