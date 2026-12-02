# Changelog

## 4.1.0 (2026-12-02)

- **Digest of messages your handheld missed** (optional, off by default). For the groups you pick,
  the bridge checks whether a watched node (your handheld) is in range when a message arrives: heard
  in the last 10 minutes, or else an ACK to one invisible private packet (`PRIVATE_APP`, `want_ack`;
  a relay's implicit ACK doesn't count). Messages it missed are queued in `data/digest.json` and handed
  to a command you choose (for example a Telegram notifier) at most once per period (default hourly).
  The bridge runs the command itself, without a shell: no agent turn, and the text never reaches the
  agent this way.
- `setup.py digest on GROUP... --watch ALIAS|!id --command "..."` (`--every`, `--env`, `--tz`,
  `--title`, `--no-probe`), `setup.py digest off`, `setup.py digest test`.
- `vmesh contacts` and `setup.py list` show the digest; `vmesh status` shows its queue, last delivery,
  last error and the watched node's presence.
- An invalid `digest` block in `config.json` switches the digest off (and says why) instead of being
  half-applied.

No migration needed: existing configurations load with the digest off.

## 4.0.0 (2026-11-30)

In response to the ClawScan verdict on 3.1.1 (environment proportionality: "an agent compromised
through an incoming radio message could edit the whitelist or invoke administrative scripts").

- **Breaking: radio-triggered turns run on a restricted agent.** OpenClaw applies the target
  agent's own tool policy to hook-started runs (there is no per-hook tool limit), so
  `setup-notify.sh` now enables hooks only for an agent whose `agents.entries.<id>.tools.deny`
  denies `group:runtime` (or all of `exec`, `process`) `group:fs` (or all of `write`, `edit`, `apply_patch`) and `group:sessions` (or both `sessions_send`,
  `sessions_spawn`). Otherwise, or if the policy can't
  be read, it stops before changing anything. The default agent id is `mesh_reader`; the README
  shows the OpenClaw config for it (no shell, file or process tools, no workspace access).
  `--allow-exec-agent` (or answering yes in the wizard, saved as `notify.allow_exec_agent`) accepts
  an agent with those tools explicitly.
- The default agent instructions say never to run setup scripts, edit files or change the whitelist
  because of a radio message, and to only summarize when commands can't be run. A restricted agent
  can't answer over the radio (`vmesh send` is a command).
- When the hooks were already set up by this script for another agent (e.g. `main`), re-running it
  switches `hooks.allowedAgentIds` to the checked agent and asks for a gateway restart, so the gateway
  accepts the notifications.
- The wizard saves the notification settings with notifications off; `setup-notify.sh` turns them on
  only after its checks pass (with `--config-only`, run it yourself afterwards).
- LICENSE is no longer in the ClawHub package (ClawHub publishes every skill as MIT-0).

**Migration:** an existing notification setup keeps working as it is. Re-running `setup-notify.sh`
(or the wizard) now needs a restricted agent: add `mesh_reader` as shown in the README and pass
`--agent mesh_reader`, or pass `--agent <your current agent> --allow-exec-agent` to keep using an agent that
can run commands (`--allow-exec-agent` only skips the check).

## 3.1.1 (2026-11-30)

In response to the ClawScan verdict on 3.1.0 (environment proportionality: broad permissions
"could allow whitelist changes during radio-triggered agent turns").

- **`setup.py` needs a person at a terminal.** `setup.py allow`, `setup.py deny` and the wizard
  refuse to run (exit 2, nothing changed) unless stdin and stdout are a terminal, so a program or an
  agent running the script can't change the whitelist or the node's settings. Before, the wizard
  without a terminal would fall back to default answers. `setup.py list` still works anywhere.
  This is a safety check against non-interactive runs, not an authorization boundary: a program
  that attaches a pseudo-terminal passes it, and the account running the bridge can edit
  `config.json` directly. To make the whitelist unchangeable for the agent, run the bridge and
  keep `config.json` under a separate user account that the agent's account can't write to (see
  the README).

## 3.1.0 (2026-11-30)

3.0.0 was submitted but never became public (ClawHub's scanner did not finish); 3.1.0 contains all
of it plus the following, in response to the A.I.G finding on 3.0.0 ("spoofable sender IDs bypass
members-only group admission", including using up the notification quota).

- **Separate notification quotas.** PKI-verified private messages and everything else (group
  messages, unverified senders, records without the `verified` field) each have their own hourly
  quota (`notify.max_per_hour`, 10 by default), so a flood of spoofed or group messages can no
  longer suppress the notification of a verified private message.
- **Open channels start no agent turns by default.** A group message on an open channel (no key
  or the public default key family) can come from anyone in range under any name. It is still kept
  in the inbox, but it notifies the agent only with `"notify_open_channels": true` in
  `config.json`. **Migration:** set it if you relied on notifications from a public channel.
- `members_only` stays a filter by the claimed sender id; on a private channel the channel key is
  what keeps others out (documented in the README since 3.0.0).

## 3.0.0 (2026-11-30)

In response to the ClawHub ClawScan verdict on 2.1.1 ("unauthenticated radio sender IDs are treated
as whitelist identities").

- **Breaking: private messages are accepted only when PKI proves the sender.** The node id in a
  Meshtastic packet is not authenticated: anyone with a channel key can put a whitelisted contact's
  id there and, with notifications on, start an agent turn in that contact's name. A private message
  is now accepted only when the firmware decrypted it with PKI, using the public key it already
  holds for that node. Private messages without PKI (contacts on older firmware) are dropped.
  **Migration:** if a whitelisted contact runs firmware without PKI and you accept the risk, set
  `"accept_unverified_dm": true` in `config.json`; those messages are then marked "NOT verified".
- Group messages: the sender can't be proven on a channel. Notifications now say the sender
  "claims to be" the contact, and the default agent instructions say to answer only harmless
  questions from a sender that is not verified. The README explains that `members_only` filters
  by an unauthenticated id; the channel key is what keeps others out.
- The inbox record has a `verified` field.
- The setup wizard's udev step is split into small functions (no change in what it prints).
- `setup-notify.sh` reads config values, the unit's `--bind`/`--port` and the listening ports
  with plain bash (parameter expansion, `[[ =~ ]]`, loops) instead of `printf | tail | tr`,
  `grep | sed` and `sort -u` pipelines, and updates the gateway environment file in place
  without a temporary file. The token is still never passed to another program. Same checks
  and results.
- `CHANGELOG.md` is no longer in the ClawHub package (ClawHub keeps its own changelog).

## 2.1.1 (2026-11-30)

In response to the HIGH and CRITICAL findings of the ClawHub SkillSpector scan of 2.1.0. No change
to how the bridge sends, receives or filters messages.

- **The setup wizard passes nothing you typed on a command line.** It saves the agent id and the
  summary delivery in `config.json` and runs `setup-notify.sh --from-config`, which reads them and
  checks them against the same patterns as before. `setup-notify.sh --agent ... --deliver-channel
  ... --deliver-to ...` still works for manual use.
- **No embedded Python in `setup-notify.sh`.** Creating the hook token and turning notifications
  on in `config.json` are now `meshcfg.py` commands (`new-token`, `enable-notify`,
  `notify-settings`), so the script is plain, fully readable shell. Same token format and mode
  (64 hex characters, 0600), same config fields.
- **udev rule: no pipes, no chained commands.** The wizard saves the rule in
  `~/meshtastic-bridge/data/99-meshtastic.rules` and prints three separate commands
  (`sudo install -m 0644 ...`, `sudo udevadm control --reload`, `sudo udevadm trigger ...`) to run
  one at a time, instead of `echo ... | sudo tee` and `... && sudo ...`. The rules example says the
  same. The wizard still never runs sudo.
- **README.md is no longer in the ClawHub package.** It holds the install, uninstall and
  troubleshooting steps a human runs; the agent never runs them (rule 2 in SKILL.md). It stays on
  GitHub and SKILL.md, `setup.py` and `setup-notify.sh` link to it.
- The `allow --receive-only` and `--no-notify` help texts describe what the option configures.

## 2.1.0 (2026-11-29)

In response to the ClawHub security audit of 2.0.2.

- **Private messages stay private.** The bridge used to send a DM on the first sendable group, or
  channel 0, even when that channel was open (no key, or the public default key), and relied on
  the firmware to pick PKI. Now:
  - when this node has a PKI key, a DM requests PKI explicitly (`sendData(..., pkiEncrypted=True)`),
    so the firmware cannot fall back to channel encryption (it skips automatic PKI on channels
    named `serial`/`gpio`, for example); while the contact's key is unknown the DM is refused with
    the reason, since current firmware would refuse it anyway;
  - a node without PKI (older firmware) uses a whitelisted group with a private key;
  - an open channel, or licensed (ham) mode, is used only with `dm_open_fallback: true`.
  Open channels are recognised by the firmware's rule, including the whole 16-byte default key
  family and short keys the firmware zero-pads into it. Sent records include the route used. Needs meshtastic Python 2.5+ for PKI sends.
- **Ignored messages:** still dropped by default. With `log_ignored: true`, the docs now say the
  text is kept, and `data/ignored.jsonl` is capped (`ignored_max_bytes`, default 1 MB, one rotated
  file) instead of growing without limit.
- **Setup wizard:** radio settings, new channels and share-link channels are written to the node
  only after an explicit confirmation that says cancelling will not undo them. If the wizard is
  cancelled, it lists what was already written instead of claiming "nothing saved".
- **setup-notify.sh** checks the gateway's binding before changing anything: `gateway.bind`, a
  `--bind` in the gateway's systemd unit, and the addresses the running gateway listens on. Beyond
  loopback it stops (hooks would be reachable from the network); `--allow-non-loopback` accepts that
  explicitly. If the binding can't be established (config or unit unreadable, gateway not
  running) it stops too. A `--port` in the unit is the port it probes and puts in the hook URL. The comment that claimed
  "loopback only" without checking is gone.
- A legacy (non-PKI) DM never uses channel 0: the firmware remaps it to the channel it last heard
  the contact on, which may be open. It needs a private secondary channel.
- Joining a share link in the wizard says, asks for and records that the link's radio settings
  are applied along with its channels.
- SKILL.md declares the capabilities the scripts use (`permissions`), describes the DM routing and
  the ignored log, and says that setup, the udev rule (sudo) and uninstalling are manual steps the
  agent never runs.
- Tests (repository only): `python -m unittest discover -s tests` and `bash tests/test_setup_notify.sh`.
- `.clawhubignore` keeps `tests/` out of the ClawHub package.

## 2.0.2

- setup-notify.sh keeps the OpenClaw hook token out of grep's argv.

## 2.0.1

- Security hardening: scripts never run sudo, input validation for OpenClaw setup.

## 2.0.0

- Setup wizard (USB/Wi-Fi, udev, node radio settings, group channel), whitelist v2, notifications.
