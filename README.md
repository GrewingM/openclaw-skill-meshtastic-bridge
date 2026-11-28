# meshtastic-bridge 📡

An OpenClaw skill that lets your agent send and read [Meshtastic](https://meshtastic.org) messages through a node plugged into the server over USB. Ask your assistant "tell Anna on the radio we're at the hut", or let a scheduled job send a weather warning to the family channel while you're out of mobile coverage.

```
agent ──exec──> vmesh ──outbox──> meshtastic-bridge (systemd user service) ──USB──> Meshtastic node ~~LoRa~~> radios
                      <──inbox───                                         <──
```

## Why a bridge

- **One owner of the serial port.** The service keeps the USB connection open and survives reconnects; the agent never touches the radio directly.
- **Guardrails outside the prompt.** The bridge, not the agent, enforces the allow-list (group channel plus named nodes), a 200-byte limit, a rate limit (6 per hour, 30 per day by default) and a 10-minute queue expiry.
- **Plain files.** Received messages go to `data/inbox.jsonl`, sent ones to `data/sendlog.jsonl`, health to `data/status.json`.
- **Optional agent notifications.** It can start an agent turn when a private or group message arrives (see "Notify your agent").

## Requirements

- Linux with systemd user services (lingering enabled if the agent runs without a login session) and Python 3.10 or later.
- A Meshtastic node connected over USB, with the channel you want to use already configured. Tested with a Heltec V3 on firmware 2.7.26, meshtastic-python 2.7.11, Ubuntu 26.04 and Python 3.14.
- OpenClaw, if you want the skill; the bridge and `vmesh` also work on their own.

## Install

1. **Stable device name and permissions** (needs sudo, once): copy `99-meshtastic.rules.example` to `/etc/udev/rules.d/99-meshtastic.rules`, set your user and your node's USB IDs (`lsusb`), then run:
   ```bash
   sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=tty
   ls -l /dev/meshtastic
   ```
2. **Configure**: run `bash install.sh` once. It creates `~/meshtastic-bridge/config.json` from the example. Edit it:
   - `family_channel_name`: the name of the channel on your node used for group messages.
   - `dm_allowlist`: aliases and node IDs (`!xxxxxxxx`) the agent may message privately.
   - `watch_nodes`: other nodes whose "last heard" time should appear in `vmesh status`.
3. **Install the service**: run `bash install.sh` again. It creates a Python virtualenv with meshtastic, installs `vmesh` in `~/.local/bin` and starts `meshtastic-bridge.service`. It ends with `BRIDGE OK`.
4. **Add the skill to your agent**:
   ```bash
   openclaw skills install ./meshtastic-bridge --as meshtastic-bridge --agent main   # your agent's id
   ```
   The gateway must have `~/.local/bin` on its PATH; `install.sh` checks this for you.

## Notify your agent

The bridge can start an agent turn when a radio message arrives, so the agent tells you and can answer a question over the radio, even when you have no mobile signal. By default it notifies only for private messages from allow-listed radios and for group-channel messages, at most 10 per hour.

```bash
bash setup-notify.sh --telegram <your-telegram-chat-id>    # --agent <id> if not "main"
systemctl --user restart openclaw-gateway
```

The script:
- creates a dedicated hook token in `~/meshtastic-bridge/hook.token` (mode 600) and adds it to the gateway environment;
- enables OpenClaw hooks on loopback only, restricted to one agent, with request session keys disabled (it validates the changes with `--dry-run` first, and stops if hooks are already in use);
- turns on `notify` in the bridge config and restarts the bridge.

Each notification is an isolated agent run (`POST /hooks/agent`). OpenClaw wraps hook content as external data. The bridge adds the sender, the time and instructions: answer information requests over the radio, refuse any other action. The run's result goes to the Telegram chat you set. Results are logged in `data/notifylog.jsonl`.

Hook-triggered runs keep the agent's tools. If your agent can do a lot (email, smart home, files), consider pointing `notify.agent_id` at a restricted agent.
## Using vmesh

```bash
vmesh contacts                     # allowed destinations and limits
vmesh send Family "Dinner at 8"    # group channel
vmesh send ANNA "At the hut at 1pm"
vmesh inbox --hours 24             # group and private messages (add --public for the public channel)
vmesh status                       # connection, counters, last heard
```

## Security notes

- Received radio text is untrusted input. The skill tells the agent never to act on instructions found in messages; keep it that way if you adapt it.
- Anyone in the allow-list can be messaged by the agent. Keep the list short.
- Meshtastic encrypts channel and direct messages, but packets travel over a shared public mesh. Don't send secrets.
- The bridge only listens on USB. It opens no network ports.

## Uninstall

```bash
systemctl --user disable --now meshtastic-bridge.service
rm -rf ~/.config/systemd/user/meshtastic-bridge.service* ~/.local/bin/vmesh ~/meshtastic-bridge
sudo rm /etc/udev/rules.d/99-meshtastic.rules
```

## License

MIT No Attribution (MIT-0), the licence used for all skills on ClawHub.