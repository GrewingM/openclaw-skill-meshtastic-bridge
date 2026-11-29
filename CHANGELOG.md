# Changelog

## 2.1.0 (2026-11-29)

In response to the ClawHub security audit of 2.0.2.

- **Private messages stay private.** Without PKI, the firmware encrypts a direct message with the
  key of the channel it is sent on, and the bridge used to fall back to the first sendable group,
  or channel 0, even when that channel was open (no key, or the public default key). A DM now goes
  out with PKI when both radios have keys, otherwise on a whitelisted group with a private key, and
  is otherwise refused with the reason. `dm_open_fallback: true` in `config.json` restores the old
  behaviour explicitly.
- **Ignored messages:** still dropped by default. With `log_ignored: true`, the docs now say the
  text is kept, and `data/ignored.jsonl` is capped (`ignored_max_bytes`, default 1 MB, one rotated
  file) instead of growing without limit.
- **Setup wizard:** radio settings, new channels and share-link channels are written to the node
  only after an explicit confirmation that says cancelling will not undo them. If the wizard is
  cancelled, it lists what was already written instead of claiming "nothing saved".
- **setup-notify.sh** checks `gateway.bind` and stops when the gateway listens beyond loopback
  (hooks would be reachable from the network); `--allow-non-loopback` accepts that explicitly. The
  comment that claimed "loopback only" without checking is gone.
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
