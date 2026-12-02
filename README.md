# meshtastic-bridge 📡

An OpenClaw skill that lets your agent send and read [Meshtastic](https://meshtastic.org) messages through a node attached to your server over USB or Wi-Fi. Ask your assistant "tell Anna on the radio we're at the hut", let a scheduled job send a weather warning to the family channel, or ask the agent a question from a radio in the woods with no mobile signal.

```
agent ──exec──> vmesh ──outbox──> meshtastic-bridge (systemd user service) ──USB/Wi-Fi──> node ~~LoRa~~> radios
                      <──inbox───          │ whitelist (config.json)          <──
                                           └─ optional: POST /hooks/agent ──> OpenClaw agent turn
```

## How it works

- **Whitelist only.** The bridge ignores every message that doesn't come from a whitelisted **contact** (a radio) or **group** (a channel), including the public channel. The agent can only send to whitelisted entries. For each entry you decide whether the agent may send to it and whether its messages notify the agent. A group can accept whitelisted contacts only (the default) or anyone with the channel key.
- **One owner of the radio.** The service keeps the connection to the node open and reconnects by itself. The agent never touches the radio directly.
- **Guardrails outside the prompt.** The bridge enforces the whitelist, a 200-byte limit, a rate limit (6 per hour, 30 per day by default) and a 10-minute queue expiry, whatever the agent is told.
- **Live changes.** Edit the whitelist with `setup.py allow` or `setup.py deny`: the running bridge applies it within seconds.
- **Plain files.** Messages from the whitelist go to `data/inbox.jsonl`, sent ones to `data/sendlog.jsonl`, health to `data/status.json`.

## Requirements

- Linux with systemd user services and Python 3.10 or later. The bridge runs as a user service, so it keeps running after you log out if lingering is enabled. Stop it any time with `systemctl --user disable --now meshtastic-bridge`.
- A Meshtastic node connected:
  - **over USB**: the wizard recognises CP210x (e.g. Heltec V3), CH340/CH9102/CH343, FTDI, ESP32-S3 native USB (e.g. T-Deck, Heltec V4) and nRF52 boards (e.g. RAK4631, T-Echo, ThinkNode);
  - **or over Wi-Fi**: any ESP32 node with Wi-Fi enabled (TCP API, port 4403).
- Tested with a Heltec V3 on firmware 2.7.26, meshtastic-python 2.7.11, Ubuntu 26.04 and Python 3.14.
- OpenClaw, for the skill and notifications. The bridge and `vmesh` also work on their own.

## Install

```bash
git clone https://github.com/GrewingM/openclaw-skill-meshtastic-bridge.git
bash openclaw-skill-meshtastic-bridge/install.sh
```

The first run installs the service and starts the **setup wizard**:

1. **Connection**: USB or Wi-Fi. For USB it lists the serial devices and recognises the chip, then saves a udev rule that gives the node a stable `/dev/meshtastic` owned by you (in `~/meshtastic-bridge/data/99-meshtastic.rules`) and prints the three commands that install it, to run one at a time. The scripts never run sudo themselves: you run those commands.
2. **Node**: shows the name, region, preset and role, and can change them. If the region is not set, the node can't transmit, so the wizard asks for it.
3. **Group channel**: use an existing channel, create a new private one with a random key, or join one from a Meshtastic share link.
4. **Whitelist**: pick groups from the node's channels and contacts from the radios it has heard (or add a node id), with an alias and permissions for each.
5. **Limits**, then **agent notifications** (optional, see below).
6. Saves `config.json`, starts the service and can send a test message.

Then add the skill to your agent:
```bash
openclaw skills install ./openclaw-skill-meshtastic-bridge --as meshtastic-bridge --agent main   # your agent's id
```
The gateway needs `~/.local/bin` on its PATH; `install.sh` checks this for you. Re-run `install.sh` to update: it keeps your configuration. Run `~/meshtastic-bridge/setup.py` to reconfigure.

## Managing the whitelist

```bash
~/meshtastic-bridge/setup.py list
~/meshtastic-bridge/setup.py allow                                  # pick from heard radios and channels
~/meshtastic-bridge/setup.py allow contact ANNA '!aabbccdd'         # --receive-only, --no-notify
~/meshtastic-bridge/setup.py allow group Family                     # --anyone, --receive-only, --no-notify
~/meshtastic-bridge/setup.py deny ANNA
```

The whitelist is for humans to change. The skill tells the agent never to touch it, so that a radio message can't talk the agent into adding someone. Keep `config.json` (mode 600) writable only by you.

## Notify your agent

When a message arrives from a whitelisted contact or group that is set to notify, the bridge can start an agent turn, and the agent tells you about it. Radio messages are untrusted input, so these turns run on a **restricted agent** that can't run commands or write files (see below). The wizard sets this up; to do it by hand:

```bash
bash ~/meshtastic-bridge/setup-notify.sh --agent mesh_reader --deliver-channel telegram --deliver-to <chat-id>
systemctl --user restart openclaw-gateway
```

The script:
- creates a dedicated hook token in `~/meshtastic-bridge/hook.token` (mode 600) and adds it to the gateway environment;
- checks that the gateway listens on loopback only: the saved `gateway.bind` (default `loopback`), any `--bind` in the gateway's systemd unit (it overrides the config), and every address the running gateway process (the unit's main PID) actually listens on (`ss -p`), whatever set it: config, startup options or environment. The hook URL uses the configured or startup port if the gateway listens there, otherwise its only listening port. If any of them goes beyond loopback it stops, because hooks would be reachable from the network (still token-protected); `--allow-non-loopback` accepts that explicitly. If the binding can't be established (config or unit unreadable, `ss` missing, gateway not running) it stops before changing anything;
- checks that the agent's OpenClaw tool policy (`agents.entries.<id>.tools.deny`) denies `group:runtime` (or all of `exec`, `process`) `group:fs` (or all of `write`, `edit`, `apply_patch`) and `group:sessions` (or both `sessions_send`, `sessions_spawn`, so the turn can't hand the message to another agent), and stops before changing anything otherwise; `--allow-exec-agent` accepts an agent with those tools explicitly;
- enables OpenClaw hooks restricted to that one agent, with request session keys disabled. It validates the changes with `--dry-run` first, and stops if hooks are already in use for something else;
- turns on `notify` in the bridge config and restarts the bridge.

Each notification is an isolated agent run (`POST /hooks/agent`), with at most 10 per hour for PKI-verified private messages and, separately, at most 10 per hour for everything else (group messages, unverified senders), so unverified traffic can't crowd out verified notifications. OpenClaw wraps hook content as external data. The bridge adds the sender, the time and instructions: answer requests for information over the radio, refuse anything else. The run's summary goes to the channel you set, and results are logged in `data/notifylog.jsonl`.

Hook-triggered runs use the target agent's own tool policy; OpenClaw has no per-hook tool limit. That is why the target must be a restricted agent.

### A restricted agent for radio turns

Add an agent to your OpenClaw config that has no shell, file or process tools and no workspace access (adapted from OpenClaw's restricted-reader example, https://docs.openclaw.ai/automation/cron-jobs/gmail), then validate:

```json5
agents: {
  entries: {
    main: { default: true },   // your existing agent: keep its settings and bindings, mark it the default
    mesh_reader: {
      workspace: "~/.openclaw/workspace-mesh-reader",
      sandbox: { mode: "all", scope: "session", workspaceAccess: "none" },
      tools: {
        profile: "minimal",
        allow: ["session_status"],   // one callable tool; with none, OpenClaw aborts the run
        deny: ["group:fs", "group:runtime", "sessions_send", "sessions_spawn", "exec", "write", "edit",
               "apply_patch", "process", "browser"]
      }
    }
  }
}
```

```bash
openclaw config validate
openclaw sandbox explain --agent mesh_reader
```

Adding a second agent can make your agent roster explicit: keep your existing channel bindings for `main` (see OpenClaw's multi-agent docs). The restricted agent summarizes radio messages for you but can't answer over the radio, because `vmesh send` is a command. If you want radio replies from the agent, point the hook at an agent that already has command access: `setup-notify.sh --agent <agent-id> --allow-exec-agent` (the wizard asks); `--allow-exec-agent` only skips the check, it grants no tools. That agent can run commands, and a radio message could try to make it change things, so only do this with a narrow agent.

## Digest of messages your handheld missed

For a group you follow on your own handheld (say a private channel with a friend abroad), the bridge can collect the messages your handheld missed while you were away and send them to you in batches, for example on Telegram. It needs no agent: the bridge runs a command you choose, with the digest text as its last argument.

```bash
~/meshtastic-bridge/setup.py allow group Friends --anyone --receive-only --no-notify   # read only, no agent turns
~/meshtastic-bridge/setup.py digest on Friends --watch '!aabbccdd' \
    --command "openclaw message send --channel telegram --target <chat-id> --message" \
    --every 60 --tz Europe/Rome
~/meshtastic-bridge/setup.py digest test     # sends a test text through the command
~/meshtastic-bridge/setup.py digest off
```

How it decides that your handheld missed a message: when a message arrives on a digest group, the handheld counts as present if the node heard it in the last `fresh_min` minutes (default 10). Otherwise the bridge sends it one private packet on the `PRIVATE_APP` port with `want_ack` (a handheld shows nothing for it) and waits up to `probe_timeout_s` (default 90 s) for its ACK. Only an ACK from the handheld itself counts; the implicit ACK a relay produces by repeating the packet does not. The verdict is reused for `fresh_min` minutes, so a conversation costs at most one probe every 10 minutes. With `--no-probe`, "not heard recently" alone means absent.

Missed messages are kept in `data/digest.json` (up to `max_pending`, default 200) and sent at the next period boundary (every 60 minutes by default, minimum 5). If nothing was missed, nothing is sent. If the command fails, the messages stay queued for the next period and `vmesh status` shows the error.

The command runs as the bridge's user, without a shell, with the text as one argument. Only `setup.py` (in a terminal) or an edit of `config.json` sets it; `--env KEY=VALUE` adds environment variables, for example to make a notifier skip a path. Message text is flattened to one line per message and capped at 300 characters; a digest longer than about 3,500 characters keeps the newest messages and says how many earlier ones are in `vmesh inbox`. Sending it through `openclaw message send` keeps the digest in that channel's history, where your agent can see it; a notifier that calls the Telegram Bot API directly keeps it out of the agent's context.

## Using vmesh

```bash
vmesh contacts                     # whitelist and limits
vmesh send Family "Dinner at 8"    # group
vmesh send ANNA "At the hut at 1pm"
vmesh inbox --hours 24             # messages from the whitelist
vmesh status                       # connection, counters, last heard, notifications, digest
```

## Configuration reference

`~/meshtastic-bridge/config.json` (see `config.example.json`):

| Key | Meaning |
|---|---|
| `connection` | `{"type": "serial", "device": "/dev/meshtastic"}` or `{"type": "tcp", "host": "192.168.1.50", "port": 4403}` |
| `contacts.ALIAS` | `node` (`!xxxxxxxx`), `send` (agent may message it), `notify` (its private messages notify the agent) |
| `groups.NAME` | channel name as on the node (an unnamed primary channel is `Primary`): `send`, `notify`, `members_only` (accept whitelisted contacts only; on a channel the sender id is not authenticated, so this filters noise, while the channel key is what keeps others out) |
| `watch_nodes` | extra nodes whose "last heard" time `vmesh status` shows |
| `limits` | `max_text_bytes`, `max_per_hour`, `max_per_day`, `max_queue_age_s` |
| `log_ignored` | `true` to keep ignored messages, **including their text**, in `data/ignored.jsonl` for debugging (off by default) |
| `ignored_max_bytes` | Size at which `data/ignored.jsonl` rotates to `ignored.1.jsonl` (default 1 MB; one older file is kept) |
| `dm_open_fallback` | Only for nodes without PKI (older firmware) or in licensed (ham) mode: `true` lets a private message go out on an open channel (no key or the public default key family, readable by anyone in range) or unencrypted. Off by default: such a message is refused. With PKI, a private message always requests PKI explicitly and is refused while the contact's key is unknown |
| `accept_unverified_dm` | `true` also accepts private messages from whitelisted contacts that arrive without PKI encryption (older firmware). Their sender id is not authenticated, so anyone with a channel key could fake it; they are marked "NOT verified" in notifications. Off by default: only PKI-verified private messages are accepted |
| `notify_open_channels` | `true` lets group messages on an open channel (no key or the public default key family) start agent turns. Anyone in range can post there under any name. Off by default: such messages are kept in the inbox only |
| `notify` | hook settings, written by `setup-notify.sh` |
| `digest` | written by `setup.py digest`: `enabled`, `groups`, `watch` (node id), `every_min` (60), `fresh_min` (10), `probe` (true), `probe_timeout_s` (90), `command` (argv list; the text is appended), `command_env`, `title` (`{groups}`, `{count}`, `{watch}`), `tz` (IANA zone, empty = system), `max_pending` (200). An invalid value switches the digest off and `vmesh contacts` says why |

Configuration files from version 1 are converted automatically when they are loaded.

## Data flows

- **Radio in:** messages from whitelisted contacts and groups are kept in `~/meshtastic-bridge/data`. Everything else is dropped.
- **Radio out:** every send, by you or the agent, goes through the bridge and its whitelist and limits.
- **Agent notifications** (optional, off by default): the text, sender and time of a whitelisted message are posted with a token to the OpenClaw gateway on 127.0.0.1, at most 10 times per hour.
- **Summary delivery** (optional): the agent's summary goes to the chat you configured, through OpenClaw.
- **Digest** (optional, off by default): messages your handheld missed on the groups you picked go to the command you configured, at most once per period. To find out whether the handheld is in range, the bridge may send it one invisible private packet per `fresh_min` minutes.
- Nothing else leaves the machine, and the bridge opens no network ports.

## Security notes

- Received radio text is untrusted input, even from whitelisted radios: a radio can be lost. The skill tells the agent to answer questions only and to refuse other actions.
- Meshtastic encrypts channel and direct messages, but packets travel over a shared mesh. Don't send secrets.
- Channels with the public default key are readable by anyone nearby. The wizard only accepts whitelisted contacts on them.
- The bridge opens no network ports. In Wi-Fi mode it connects out to the node.
- No script in this skill runs sudo. The only privileged step, the udev rule for USB nodes, is printed for you to run.
- Values passed to OpenClaw (agent id, delivery channel and target) are validated against strict patterns before use.
- The digest command runs without a shell, with the message text as a single argument, so radio text can't inject shell syntax. It runs with the bridge's permissions: set it only to a program you trust, and keep `config.json` writable only by you.
- The whitelist lives in `config.json`. `setup.py` changes it only when run in a terminal, which stops scripts and an agent's plain exec, but it is not an authorization boundary: anything running as the same user can edit `config.json`. If the agent must not be able to change the whitelist at all, install the bridge under a separate user account (its own `~/meshtastic-bridge` and user service). `install.sh` makes that folder and `data/` private (mode 0700), so you then grant the agent's account, for example through a shared group: traverse (`x`) on the installation folder and `data/`; read on `config.json` (`vmesh contacts`), `data/inbox.jsonl`, `data/status.json`, `data/sent/` and `data/rejected/` (`vmesh send` reads its result there); write on `data/outbox/` only. Keep the installation folder and `config.json` unwritable for it. Every save of the whitelist (wizard, `allow`, `deny`) writes a new `config.json` readable by its owner only, so reapply the read grant on it after each change, still without write access. `install.sh` doesn't set any of this up for you.

## Stop, back up, uninstall

**Stop or pause** (keeps everything):
```bash
systemctl --user disable --now meshtastic-bridge.service
```

**Back up** your whitelist, message log and notification log before removing anything:
```bash
tar czf ~/meshtastic-bridge-backup.tgz -C ~ meshtastic-bridge/config.json meshtastic-bridge/data
```

**Uninstall**. This deletes the configuration and message history in `~/meshtastic-bridge`, so back up first:
```bash
systemctl --user disable --now meshtastic-bridge.service
rm ~/.config/systemd/user/meshtastic-bridge.service ~/.local/bin/vmesh
rm -r ~/.config/systemd/user/meshtastic-bridge.service.d ~/meshtastic-bridge
systemctl --user daemon-reload
```
If you created the udev rule, remove it as well (this needs sudo): `sudo rm /etc/udev/rules.d/99-meshtastic.rules`.
If you enabled notifications, also run `openclaw config set hooks.enabled false` and remove the `OPENCLAW_HOOKS_TOKEN` line from the gateway environment file.
## License

MIT No Attribution (MIT-0), the licence used for all skills on ClawHub.