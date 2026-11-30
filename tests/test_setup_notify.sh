#!/usr/bin/env bash
# Offline test for setup-notify.sh: openclaw, systemctl and ss are stubs that log their arguments,
# so nothing touches a real gateway. GATEWAY_ENV_FILE is pointed at a temporary file, so an
# exported override can never make the script write the real gateway environment.
# Run: bash tests/test_setup_notify.sh
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PASS=0; FAILED=0
check() { if eval "$2"; then PASS=$((PASS+1)); echo "ok   - $1"; else FAILED=$((FAILED+1)); echo "FAIL - $1"; fi; }

# scenario <gateway.bind value> [setup-notify args...]; sets OUT, RC, W.
# LISTEN_ADDRS (default 127.0.0.1): addresses the running gateway listens on ("" = not running).
# UNIT_EXEC: the gateway unit's ExecStart line.
scenario() {
  W=$(mktemp -d)
  mkdir -p "$W/bin" "$W/home/.openclaw" "$W/dest"
  printf '{"version": 2, "notify": %s}\n' "${NOTIFY_JSON:-"{}"}" > "$W/dest/config.json"
  printf '%s' "${ENV_INIT:-}" > "$W/home/.openclaw/gateway.systemd.env"
  # PRE_OWNED=<allowlist>: hooks were already set up by this script, for the agents in <allowlist>.
  if [ -n "${PRE_OWNED:-}" ]; then
    printf '%064d\n' 7 > "$W/dest/hook.token"
    printf 'OPENCLAW_HOOKS_TOKEN=%s\n' "$(cat "$W/dest/hook.token")" >> "$W/home/.openclaw/gateway.systemd.env"
    touch "$W/hooks-on"
    printf '%s' "$PRE_OWNED" > "$W/allowed"
  fi
  printf '%s' "$1" > "$W/bind"; shift
  printf '%s\n' ${LISTEN_ADDRS-127.0.0.1} > "$W/listen"
  printf '%s' "${UNIT_EXEC-/usr/bin/node /opt/openclaw/openclaw.mjs gateway run}" > "$W/exec"
  # The target agent's tool policy (agents.entries.<id>.tools.deny); __FAIL__ = unreadable.
  printf '%s' "${AGENT_DENY-[\"group:fs\", \"group:runtime\", \"group:sessions\", \"exec\", \"write\", \"process\"]}" > "$W/deny"
  cat > "$W/bin/openclaw" <<EOF
#!/usr/bin/env bash
echo "openclaw \$*" >> "$W/calls.log"
if [ "\$1 \$2" = "config get" ]; then
  case "\$3" in
    gateway.bind) [ "\$(cat "$W/bind")" = "__FAIL__" ] && { echo "config error" >&2; exit 1; }; cat "$W/bind" ;;
    hooks.enabled) [ -f "$W/hooks-on" ] && echo true || echo false ;;
    gateway.port) echo 18789 ;;
    hooks.allowedAgentIds) cat "$W/allowed" 2>/dev/null || echo '["main"]' ;;
    agents.entries.*.tools.deny) [ "\$(cat "$W/deny")" = "__FAIL__" ] && exit 1; cat "$W/deny" ;;
  esac
elif [ "\$1 \$2 \$3" = "config set hooks.enabled" ] && [ "\${5:-}" != "--dry-run" ]; then
  touch "$W/hooks-on"
fi
exit 0
EOF
  cat > "$W/bin/systemctl" <<EOF
#!/usr/bin/env bash
echo "systemctl \$*" >> "$W/calls.log"
[ "\$*" = "--user show openclaw-gateway -p ExecStart --value" ] && { [ "\$(cat "$W/exec")" = "__FAIL__" ] && exit 1; cat "$W/exec"; }
[ "\$*" = "--user show openclaw-gateway -p MainPID --value" ] && echo "${GW_PID-4242}"
exit 0
EOF
  cat > "$W/bin/ss" <<EOF
#!/usr/bin/env bash
while read -r a; do [ -n "\$a" ] && echo "LISTEN 0 4096 \$a:${LISTEN_PORT-18789} 0.0.0.0:* users:((\"node\",pid=4242,fd=20))"; done < "$W/listen"
# other programs, not the gateway: never counted
echo "LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:((\"sshd\",pid=99,fd=3))"
echo "LISTEN 0 128 0.0.0.0:${LISTEN_PORT-18789}0 0.0.0.0:* users:((\"other\",pid=42420,fd=3))"
EOF
  chmod +x "$W/bin/"*
  : > "$W/calls.log"
  OUT=$(env HOME="$W/home" GATEWAY_ENV_FILE="$W/home/.openclaw/gateway.systemd.env" MESH_BRIDGE_HOME="$W/dest" \
        PATH="$W/bin:$PATH" bash "$ROOT/setup-notify.sh" "$@" 2>&1)
  RC=$?
}
unchanged='! grep -q "config set" "$W/calls.log" && [ ! -e "$W/dest/hook.token" ] && grep -q "\"notify\": {}" "$W/dest/config.json"'

scenario "lan"
check "gateway.bind beyond loopback: refused" '[ "$RC" = 1 ] && grep -q "gateway.bind=lan" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

scenario "__FAIL__"
check "unreadable gateway.bind: stops before any change" '[ "$RC" = 1 ] && grep -q "Could not read gateway.bind" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

UNIT_EXEC="/usr/bin/node openclaw.mjs gateway run --bind lan" scenario "loopback"
check "unit starts the gateway with --bind lan: refused" '[ "$RC" = 1 ] && grep -q "unit:--bind=lan" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

LISTEN_ADDRS="0.0.0.0" scenario "loopback"
check "running gateway listens on 0.0.0.0: refused" '[ "$RC" = 1 ] && grep -q "listening:0.0.0.0:18789" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

LISTEN_ADDRS="" scenario "loopback"
check "gateway process has no visible socket: stops, binding unknown" '[ "$RC" = 1 ] && grep -q "has no listening socket" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

UNIT_EXEC="__FAIL__" scenario "loopback"
check "unreadable gateway unit: stops, startup options unknown" '[ "$RC" = 1 ] && grep -q "start command of the openclaw-gateway user unit" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

UNIT_EXEC="" scenario "loopback"
check "empty ExecStart: stops too" '[ "$RC" = 1 ] && grep -q "start command of the openclaw-gateway user unit" <<<"$OUT"'
rm -rf "$W"

UNIT_EXEC="/usr/bin/node openclaw.mjs gateway run --port 18790" LISTEN_PORT=18790 scenario "loopback"
check "--port in the unit: that port is probed and used for the hook URL"   '[ "$RC" = 0 ] && grep -q "http://127.0.0.1:18790/hooks/agent" "$W/dest/config.json"'
rm -rf "$W"

UNIT_EXEC="/usr/bin/node openclaw.mjs gateway run --port=18790" LISTEN_PORT=18790 LISTEN_ADDRS="0.0.0.0" scenario "loopback"
check "--port=N form, exposed listener on that port: refused" '[ "$RC" = 1 ] && grep -q "listening:0.0.0.0:18790" <<<"$OUT"'
rm -rf "$W"

GW_PID=0 scenario "loopback"
check "gateway unit not running: stops" '[ "$RC" = 1 ] && grep -q "is not running" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

LISTEN_PORT=18795 scenario "loopback"
check "port set elsewhere (environment): the gateway's own socket port is used" \
  '[ "$RC" = 0 ] && grep -q "http://127.0.0.1:18795/hooks/agent" "$W/dest/config.json"'
rm -rf "$W"

LISTEN_ADDRS="127.0.0.1 [::1]" scenario "loopback"
check "listening on 127.0.0.1 and [::1] only: accepted" '[ "$RC" = 0 ] && ! grep -q WARNING <<<"$OUT"'
rm -rf "$W"

scenario "lan" --allow-non-loopback
check "--allow-non-loopback proceeds, with a warning" '[ "$RC" = 0 ] && grep -q "WARNING: the gateway is reachable" <<<"$OUT"'
check "  ...hooks enabled" 'grep -q "config set hooks.enabled true$" "$W/calls.log"'
rm -rf "$W"

# --from-config: the setup wizard passes no values on the command line; they come from config.json.
NOTIFY_JSON='{"agent_id": "ops", "deliver_channel": "telegram", "deliver_to": "12345"}' scenario "loopback" --from-config
check "--from-config: agent and delivery are read from config.json" \
  '[ "$RC" = 0 ] && grep -q "\"agent_id\": \"ops\"" "$W/dest/config.json" && grep -q "\"deliver_to\": \"12345\"" "$W/dest/config.json"'
check "  ...that agent is the only one allowed" 'grep -qF "hooks.allowedAgentIds [\"ops\"] --strict-json" "$W/calls.log"'
check "  ...the token file is 64 hex characters" 'grep -qxE "[0-9a-f]{64}" "$W/dest/hook.token"'
rm -rf "$W"

NOTIFY_JSON='{"agent_id": "x; touch /tmp/pwned"}' scenario "loopback" --from-config
check "--from-config: an invalid saved agent id is refused" '[ "$RC" = 2 ] && grep -q "Invalid agent id" <<<"$OUT"'
check "  ...nothing changed" '! grep -q "config set" "$W/calls.log" && [ ! -e "$W/dest/hook.token" ]'
rm -rf "$W"

# The agent for radio-triggered turns must deny exec and file writes in its OpenClaw tool policy.
for deny in '[]' '["exec"]' '["group:fs"]' '__FAIL__'; do
  AGENT_DENY="$deny" scenario "loopback"
  check "agent policy $deny: refused, it may run commands or write files" '[ "$RC" = 1 ] && grep -q "may run commands or write files" <<<"$OUT"'
  check "  ...nothing changed" "$unchanged"
  rm -rf "$W"
done

AGENT_DENY='["exec", "write"]' scenario "loopback"
check "agent policy denying only exec and write: refused (edit, apply_patch, process stay usable)" '[ "$RC" = 1 ] && grep -q "may run commands or write files" <<<"$OUT"'
rm -rf "$W"

AGENT_DENY='["group:fs", "group:runtime"]' scenario "loopback"
check "agent policy without session tools denied: refused (it could hand the message to another agent)" '[ "$RC" = 1 ] && grep -q "may run commands" <<<"$OUT"'
check "  ...nothing changed" "$unchanged"
rm -rf "$W"

for deny in '["group:fs", "group:runtime", "group:sessions"]' '["exec", "process", "write", "edit", "apply_patch", "sessions_send", "sessions_spawn"]'; do
  AGENT_DENY="$deny" scenario "loopback"
  check "agent policy $deny: accepted" '[ "$RC" = 0 ] && grep -q "agents.entries.mesh_reader.tools.deny" "$W/calls.log"'
  rm -rf "$W"
done

AGENT_DENY='[]' scenario "loopback" --allow-exec-agent
check "--allow-exec-agent: an unrestricted agent is accepted, with a warning" '[ "$RC" = 0 ] && grep -q "WARNING: --allow-exec-agent" <<<"$OUT"'
rm -rf "$W"

AGENT_DENY='[]' NOTIFY_JSON='{"agent_id": "ops", "allow_exec_agent": true}' scenario "loopback" --from-config
check "--from-config: the saved allow_exec_agent opt-in is honoured" '[ "$RC" = 0 ] && grep -q "WARNING: --allow-exec-agent" <<<"$OUT"'
rm -rf "$W"

AGENT_DENY='[]' NOTIFY_JSON='{"agent_id": "ops", "allow_exec_agent": "yes"}' scenario "loopback" --from-config
check "--from-config: allow_exec_agent must be literally true" '[ "$RC" = 1 ] && grep -q "may run commands" <<<"$OUT"'
rm -rf "$W"

PRE_OWNED='["main"]' scenario "loopback"
check "hooks already ours for main: the allowlist is switched to the checked agent"   '[ "$RC" = 0 ] && grep -qF "config set hooks.allowedAgentIds [\"mesh_reader\"] --strict-json" "$W/calls.log"'
check "  ...and a gateway restart is requested" 'grep -q "restart the gateway" <<<"$OUT"'
rm -rf "$W"

PRE_OWNED=$'[\n  "mesh_reader"\n]' scenario "loopback"  # the CLI prints arrays as indented JSON
check "hooks already ours for this agent: allowlist left as is"   '[ "$RC" = 0 ] && ! grep -q "config set hooks.allowedAgentIds" "$W/calls.log" && grep -q "No gateway restart needed" <<<"$OUT"'
rm -rf "$W"

for agent in '""' 'false' '0'; do
  NOTIFY_JSON="{\"agent_id\": $agent}" scenario "loopback" --from-config
  check "--from-config: saved agent id $agent is refused, not replaced by the default" '[ "$RC" = 2 ] && grep -q "Invalid agent id" <<<"$OUT"'
  check "  ...nothing changed" '! grep -q "config set" "$W/calls.log" && [ ! -e "$W/dest/hook.token" ]'
  rm -rf "$W"
done

NOTIFY_JSON='{"agent_id": "ops", "deliver_channel": "Tele Gram", "deliver_to": "a b"}' scenario "loopback" --from-config
check "--from-config: two invalid delivery values are refused, not dropped" '[ "$RC" = 2 ] && grep -q "Invalid delivery" <<<"$OUT"'
check "  ...nothing changed" '! grep -q "config set" "$W/calls.log"'
rm -rf "$W"

NOTIFY_JSON='{"agent_id": "ops", "deliver_channel": "telegram", "deliver_to": "a b"}' scenario "loopback" --from-config
check "--from-config: an invalid saved delivery target is refused" '[ "$RC" = 2 ] && grep -q "Invalid delivery" <<<"$OUT"'
rm -rf "$W"

ENV_INIT=$'PATH=/usr/bin\nOPENCLAW_HOOKS_TOKEN=old-token\nOTHER=a b c' scenario "loopback"
envf="$W/home/.openclaw/gateway.systemd.env"
check "gateway env file: other lines are kept, in order" '[ "$(head -2 "$envf")" = $'"'"'PATH=/usr/bin\nOTHER=a b c'"'"' ]'
check "  ...the old token line is replaced by exactly one new one" \
  '[ "$(grep -c "^OPENCLAW_HOOKS_TOKEN=" "$envf")" = 1 ] && grep -qxF "OPENCLAW_HOOKS_TOKEN=$(cat "$W/dest/hook.token")" "$envf"'
rm -rf "$W"

UNIT_EXEC="/usr/bin/node openclaw.mjs gateway run --port 18790 --port 18791" LISTEN_PORT=18790 scenario "loopback"
check "the first --port in the unit is the one used" '[ "$RC" = 0 ] && grep -q "http://127.0.0.1:18790/hooks/agent" "$W/dest/config.json"'
rm -rf "$W"

for bind in "loopback" "" "127.0.0.1"; do
  scenario "$bind"
  check "gateway.bind '${bind:-unset}' counts as loopback" '[ "$RC" = 0 ] && ! grep -q "WARNING" <<<"$OUT"'
  check "  ...notify points at 127.0.0.1" 'grep -q "http://127.0.0.1:18789/hooks/agent" "$W/dest/config.json"'
  check "  ...the token is written to the temporary gateway env only" \
    'grep -qF "OPENCLAW_HOOKS_TOKEN=$(cat "$W/dest/hook.token")" "$W/home/.openclaw/gateway.systemd.env"'
  check "  ...the token never appears in a command line" \
    '! grep -qF "$(cat "$W/dest/hook.token")" "$W/calls.log"'
  rm -rf "$W"
done

echo "# $PASS passed, $FAILED failed"
[ "$FAILED" = 0 ]
