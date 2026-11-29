#!/usr/bin/env bash
# Offline test for setup-notify.sh: openclaw and systemctl are stubs that log their arguments,
# so nothing touches a real gateway. Run: bash tests/test_setup_notify.sh
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PASS=0; FAILED=0
check() { if eval "$2"; then PASS=$((PASS+1)); echo "ok   - $1"; else FAILED=$((FAILED+1)); echo "FAIL - $1"; fi; }

scenario() {  # scenario <gateway.bind value> [setup-notify args...]; sets OUT, RC, W
  W=$(mktemp -d)
  mkdir -p "$W/bin" "$W/home/.openclaw" "$W/dest"
  echo '{"version": 2, "notify": {}}' > "$W/dest/config.json"
  : > "$W/home/.openclaw/gateway.systemd.env"
  printf '%s' "$1" > "$W/bind"; shift
  cat > "$W/bin/openclaw" <<EOF
#!/usr/bin/env bash
echo "openclaw \$*" >> "$W/calls.log"
if [ "\$1 \$2" = "config get" ]; then
  case "\$3" in
    gateway.bind) [ "$(cat "$W/bind")" = "__FAIL__" ] && { echo "config error" >&2; exit 1; }; cat "$W/bind" ;;
    hooks.enabled) [ -f "$W/hooks-on" ] && echo true || echo false ;;
    gateway.port) echo 18789 ;;
  esac
elif [ "\$1 \$2 \$3" = "config set hooks.enabled" ] && [ "\${5:-}" != "--dry-run" ]; then
  touch "$W/hooks-on"
fi
exit 0
EOF
  printf '#!/usr/bin/env bash\necho "systemctl $*" >> "%s/calls.log"\n' "$W" > "$W/bin/systemctl"
  chmod +x "$W/bin/"*
  : > "$W/calls.log"
  OUT=$(env HOME="$W/home" MESH_BRIDGE_HOME="$W/dest" PATH="$W/bin:$PATH" bash "$ROOT/setup-notify.sh" "$@" 2>&1)
  RC=$?
}

scenario "lan"
check "gateway listening beyond loopback: refused" '[ "$RC" = 1 ] && grep -q "not only on this machine" <<<"$OUT"'
check "  ...hooks are not enabled" '! grep -q "config set hooks" "$W/calls.log"'
check "  ...no hook token is created" '[ ! -e "$W/dest/hook.token" ]'
check "  ...the bridge config is untouched" 'grep -q "\"notify\": {}" "$W/dest/config.json"'
rm -rf "$W"

scenario "__FAIL__"
check "unreadable gateway.bind: stops before any change" '[ "$RC" = 1 ] && grep -q "Could not read gateway.bind" <<<"$OUT"'
check "  ...no hook config, no token, bridge config untouched"   '! grep -q "config set" "$W/calls.log" && [ ! -e "$W/dest/hook.token" ] && grep -q "\"notify\": {}" "$W/dest/config.json"'
rm -rf "$W"

scenario "lan" --allow-non-loopback
check "--allow-non-loopback proceeds, with a warning" '[ "$RC" = 0 ] && grep -q "WARNING: gateway.bind" <<<"$OUT"'
check "  ...hooks enabled" 'grep -q "config set hooks.enabled true$" "$W/calls.log"'
rm -rf "$W"

for bind in "loopback" "" "127.0.0.1"; do
  scenario "$bind"
  check "gateway.bind '${bind:-unset}' counts as loopback" '[ "$RC" = 0 ] && ! grep -q "WARNING: gateway.bind" <<<"$OUT"'
  check "  ...notify points at 127.0.0.1" 'grep -q "http://127.0.0.1:18789/hooks/agent" "$W/dest/config.json"'
  check "  ...the token never appears in a command line" \
    '! grep -qF "$(cat "$W/dest/hook.token")" "$W/calls.log"'
  rm -rf "$W"
done

echo "# $PASS passed, $FAILED failed"
[ "$FAILED" = 0 ]
