#!/usr/bin/env bash
# Installs or updates the Meshtastic bridge for the current user (no sudo needed).
#   bash install.sh
# Re-running it updates bridge.py and vmesh, keeps config.json and restarts the service.
set -euo pipefail
SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${MESH_BRIDGE_HOME:-$HOME/meshtastic-bridge}"
UNIT_DIR="$HOME/.config/systemd/user"
UNIT="meshtastic-bridge.service"
MESHTASTIC_VERSION="2.7.11"

[ "$(id -u)" -ne 0 ] || { echo "Run as the user that runs your agent, not as root."; exit 1; }
command -v python3 >/dev/null || { echo "python3 is required."; exit 1; }

echo "== files ($DEST)"
mkdir -p "$DEST/data/outbox" "$DEST/data/sent" "$DEST/data/rejected"
chmod 700 "$DEST" "$DEST/data"
install -m 0755 "$SRC/bridge.py" "$DEST/bridge.py"
install -m 0755 "$SRC/vmesh" "$DEST/vmesh"
if [ ! -f "$DEST/config.json" ]; then
  install -m 0600 "$SRC/config.example.json" "$DEST/config.json"
  echo "Created $DEST/config.json from the example."
  echo "Edit it (channel name, dm_allowlist with your nodes' IDs), then run this script again."
  exit 0
fi

DEVICE="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["device"])' "$DEST/config.json")"
[ -e "$DEVICE" ] || { echo "$DEVICE not found: plug the node in and add the udev rule (see README)."; exit 1; }
{ [ -r "$DEVICE" ] && [ -w "$DEVICE" ]; } || { echo "No read/write access to $DEVICE (see the udev rule in README)."; exit 1; }

echo "== python venv + meshtastic $MESHTASTIC_VERSION"
[ -x "$DEST/.venv/bin/python" ] || python3 -m venv "$DEST/.venv"
"$DEST/.venv/bin/pip" install --quiet --disable-pip-version-check "meshtastic==$MESHTASTIC_VERSION"
sed -i "1s|.*|#!$DEST/.venv/bin/python|" "$DEST/vmesh"
mkdir -p "$HOME/.local/bin"
if [ -e "$HOME/.local/bin/vmesh" ] && [ "$(readlink -f "$HOME/.local/bin/vmesh")" != "$DEST/vmesh" ]; then
  echo "WARNING: ~/.local/bin/vmesh exists and is something else; not touching it."
else
  ln -sfn "$DEST/vmesh" "$HOME/.local/bin/vmesh"
fi

echo "== systemd user unit"
mkdir -p "$UNIT_DIR"
sed "s|@DEST@|$DEST|g" "$SRC/meshtastic-bridge.service" > "$UNIT_DIR/$UNIT"
chmod 0644 "$UNIT_DIR/$UNIT"
if [ ! -f "$UNIT_DIR/$UNIT.d/onfailure.conf" ]; then
  # Reuse an existing per-unit failure alert (e.g. OnFailure=notify-telegram@%n.service) if there is one.
  ONF="$(grep -h '^OnFailure=.*%n' "$UNIT_DIR"/*.service.d/*.conf 2>/dev/null | head -1 || true)"
  if [ -n "$ONF" ]; then
    mkdir -p "$UNIT_DIR/$UNIT.d"
    printf '[Unit]\n%s\n' "$ONF" > "$UNIT_DIR/$UNIT.d/onfailure.conf"
    echo "Failure alert attached: $ONF"
  fi
fi
systemctl --user daemon-reload
systemctl --user enable "$UNIT" >/dev/null
systemctl --user restart "$UNIT"

echo "== OpenClaw gateway PATH"
GW_PID="$(systemctl --user show -p MainPID --value openclaw-gateway 2>/dev/null || echo 0)"
if [ -n "$GW_PID" ] && [ "$GW_PID" != "0" ] && [ -r "/proc/$GW_PID/environ" ]; then
  GW_PATH="$(tr '\0' '\n' < "/proc/$GW_PID/environ" | sed -n 's/^PATH=//p')"
  case ":$GW_PATH:" in
    *":$HOME/.local/bin:"*) echo "OK: the gateway can find vmesh in ~/.local/bin" ;;
    *) echo "NOTE: the gateway PATH does not include ~/.local/bin, so the skill will not see 'vmesh'."
       echo "      Gateway PATH: $GW_PATH"
       echo "      Fix: add ~/.local/bin to the gateway's PATH, or symlink $DEST/vmesh into one of those directories." ;;
  esac
else
  echo "OpenClaw gateway not found as a user service; make sure 'vmesh' is on its PATH."
fi

echo "== waiting 40s for the first connection"
sleep 40
systemctl --user --no-pager --lines=5 status "$UNIT" || true
echo "== vmesh status"
if "$DEST/vmesh" status; then echo "BRIDGE OK"; else echo "BRIDGE NOT CONNECTED YET (journalctl --user -u meshtastic-bridge -n 50)"; fi