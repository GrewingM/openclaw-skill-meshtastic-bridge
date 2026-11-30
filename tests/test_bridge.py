"""Offline tests for bridge.py and setup.py. The meshtastic and pubsub packages are replaced by
stubs, so no radio, serial port or network is needed.

Run: python -m unittest discover -s tests
"""
import json
import pathlib
import shlex
import sys
import tempfile
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# --- stubs for the radio libraries (imported by bridge.py at module level) ---
pubsub = types.ModuleType("pubsub")
pubsub.pub = types.SimpleNamespace(subscribe=lambda *a, **k: None)
sys.modules.setdefault("pubsub", pubsub)
meshtastic = types.ModuleType("meshtastic")
for sub in ("serial_interface", "tcp_interface"):
    m = types.ModuleType(f"meshtastic.{sub}")
    setattr(meshtastic, sub, m)
    sys.modules.setdefault(f"meshtastic.{sub}", m)
sys.modules.setdefault("meshtastic", meshtastic)

import bridge  # noqa: E402
import meshcfg  # noqa: E402
import setup  # noqa: E402

ANNA = "!a1b2c3d4"


class FakeIface:
    """Records sends. sendData has the pkiEncrypted parameter of meshtastic 2.5+ unless old_lib."""
    def __init__(self, me, nodes, old_lib=False):
        self.me, self.nodes, self.sent = me, nodes, []
        if old_lib:
            self.sendData = lambda data, destinationId=None, portNum=None, channelIndex=0, wantAck=False: None

    def getMyNodeInfo(self):
        return self.me

    def sendData(self, data, destinationId=None, portNum=None, channelIndex=0, wantAck=False, pkiEncrypted=False):
        self.sent.append(("data", data, destinationId, channelIndex, pkiEncrypted))

    def sendText(self, text, destinationId=None, channelIndex=0, wantAck=False):
        self.sent.append(("text", text, destinationId, channelIndex, None))


PRIVATE_KEY = bytes(range(32))
DEFAULT_KEY = meshcfg.DEFAULT_PSK


def make_bridge(groups, keys, my_key=True, anna_key=False, licensed=False, old_lib=False, **cfg_extra):
    """A Bridge without __init__ (which would connect). keys maps channel index -> (name, psk);
    open channels are classified from the real keys, as connect() does."""
    b = object.__new__(bridge.Bridge)
    b.cfg = meshcfg.normalise({"version": 2, "contacts": {"ANNA": {"node": ANNA}}, "groups": groups, **cfg_extra})
    b.channels = {i: name for i, (name, _) in keys.items()}
    b.open_channels = {i for i, (_, psk) in keys.items() if meshcfg.has_open_key(psk)}
    b.stats = {"ignored": 0}
    b.lock = mock.MagicMock()
    me = {"user": {"id": "!00000001", **({"publicKey": "bWU="} if my_key else {}),
                   **({"isLicensed": True} if licensed else {})}}
    anna = {"user": {"id": ANNA, **({"publicKey": "YW5uYQ=="} if anna_key else {})}}
    b.iface = FakeIface(me, {ANNA: anna}, old_lib=old_lib)
    return b


PUBLIC_PRIMARY = {0: ("Primary", b"\x01")}


class OpenKeyClassifier(unittest.TestCase):
    def test_matches_the_firmware_rule(self):
        for key in (b"", b"\x01", b"\x05", DEFAULT_KEY, DEFAULT_KEY[:-1] + b"\x05", DEFAULT_KEY[:-1] + b"\xff",
                    DEFAULT_KEY[:15]):  # truncated to 15 bytes: zero-padded by the firmware into the family
            self.assertTrue(meshcfg.has_open_key(key), key.hex())
        for key in (PRIVATE_KEY, bytes(16), b"\x00" + DEFAULT_KEY[1:], PRIVATE_KEY[:16], PRIVATE_KEY[:8], PRIVATE_KEY[:20], DEFAULT_KEY[:2]):
            self.assertFalse(meshcfg.has_open_key(key), key.hex())


class DirectMessageRouting(unittest.TestCase):
    def test_both_keys_known_sends_with_explicit_pki(self):
        b = make_bridge({"Primary": {}}, PUBLIC_PRIMARY, anna_key=True)
        dest, ch, label, mode = b.resolve("ANNA")
        self.assertEqual((dest, label, mode), (ANNA, "ANNA", "pki"))
        b.transmit("hello", dest, ch, mode)
        self.assertEqual(b.iface.sent, [("data", b"hello", ANNA, 0, True)])

    def test_pki_is_explicit_even_on_a_channel_named_serial(self):
        b = make_bridge({"serial": {}}, {0: ("serial", b"\x01")}, anna_key=True)
        dest, ch, label, mode = b.resolve("ANNA")
        b.transmit("x", dest, ch, mode)
        self.assertTrue(b.iface.sent[0][4], "pkiEncrypted must be requested")

    def test_contact_key_unknown_is_refused_even_with_a_private_channel(self):
        b = make_bridge({"Family": {}}, {0: ("Primary", b"\x01"), 1: ("Family", PRIVATE_KEY)})
        with self.assertRaisesRegex(ValueError, "no public key for that node yet"):
            b.resolve("ANNA")

    def test_old_library_without_explicit_pki_is_refused(self):
        b = make_bridge({"Primary": {}}, PUBLIC_PRIMARY, anna_key=True, old_lib=True)
        with self.assertRaisesRegex(ValueError, "cannot request PKI explicitly"):
            b.resolve("ANNA")

    def test_no_local_key_uses_a_private_group_and_skips_open_ones(self):
        keys = {0: ("Primary", b"\x01"), 1: ("Public2", DEFAULT_KEY[:-1] + b"\x03"), 2: ("Family", PRIVATE_KEY)}
        b = make_bridge({"Primary": {}, "Public2": {}, "Family": {}}, keys, my_key=False)
        self.assertEqual(b.resolve("ANNA"), (ANNA, 2, "ANNA", "channel"))

    def test_legacy_dm_never_relies_on_a_private_primary(self):
        # firmware remaps channel 0 to the contact's cached channel, which may be open
        keys = {0: ("Primary", PRIVATE_KEY), 1: ("LongFast", b"")}
        b = make_bridge({"Primary": {}, "LongFast": {}}, keys, my_key=False)
        with self.assertRaisesRegex(ValueError, "no private route to ANNA"):
            b.resolve("ANNA")
        keys[2] = ("Family", PRIVATE_KEY)
        b = make_bridge({"Primary": {}, "LongFast": {}, "Family": {}}, keys, my_key=False)
        self.assertEqual(b.resolve("ANNA"), (ANNA, 2, "ANNA", "channel"))

    def test_truncated_default_key_counts_as_open(self):
        keys = {0: ("Primary", b"\x01"), 1: ("Short", DEFAULT_KEY[:15])}
        b = make_bridge({"Short": {}}, keys, my_key=False)
        with self.assertRaisesRegex(ValueError, "no private route to ANNA"):
            b.resolve("ANNA")

    def test_expanded_default_key_counts_as_open(self):
        keys = {0: ("Primary", DEFAULT_KEY), 1: ("LongFast", DEFAULT_KEY[:-1] + b"\x02")}
        b = make_bridge({"Primary": {}, "LongFast": {}}, keys, my_key=False)
        with self.assertRaisesRegex(ValueError, "no private route to ANNA"):
            b.resolve("ANNA")

    def test_no_local_key_and_only_open_channels_is_refused(self):
        b = make_bridge({"Primary": {}}, PUBLIC_PRIMARY, my_key=False)
        with self.assertRaisesRegex(ValueError, "no private route to ANNA"):
            b.resolve("ANNA")
        b = make_bridge({}, PUBLIC_PRIMARY, my_key=False)
        with self.assertRaisesRegex(ValueError, "no private route"):
            b.resolve("anna")

    def test_open_fallback_is_an_explicit_opt_in(self):
        b = make_bridge({"Primary": {}}, PUBLIC_PRIMARY, my_key=False, dm_open_fallback=True)
        with self.assertLogs("meshbridge", "WARNING"):
            self.assertEqual(b.resolve("ANNA"), (ANNA, 0, "ANNA", "open"))

    def test_licensed_mode_is_refused_without_the_opt_in(self):
        b = make_bridge({"Primary": {}}, PUBLIC_PRIMARY, anna_key=True, licensed=True)
        with self.assertRaisesRegex(ValueError, "licensed"):
            b.resolve("ANNA")

    def test_defaults_are_safe(self):
        cfg = meshcfg.normalise({"version": 2})
        self.assertFalse(cfg["dm_open_fallback"])
        self.assertFalse(cfg["log_ignored"])

    def test_groups_still_resolve_and_send_as_text(self):
        b = make_bridge({"Family": {}}, {0: ("Primary", b"\x01"), 1: ("Family", PRIVATE_KEY)})
        dest, ch, label, mode = b.resolve("family")
        self.assertEqual((dest, ch, label, mode), (bridge.BROADCAST, 1, "Family", "broadcast"))
        b.transmit("hi all", dest, ch, mode)
        self.assertEqual(b.iface.sent, [("text", "hi all", bridge.BROADCAST, 1, None)])


class IgnoredMessages(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.path = self.tmp / "ignored.jsonl"
        patcher = mock.patch.object(bridge, "IGNORED", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_not_written_by_default(self):
        b = make_bridge({}, PUBLIC_PRIMARY)
        b.ignore("!deadbeef", 0, "SECRET-TEXT-SENTINEL", "channel not on the whitelist")
        self.assertFalse(self.path.exists())
        self.assertEqual(b.stats["ignored"], 1)

    def test_log_ignored_is_capped_with_one_rotated_file(self):
        b = make_bridge({}, PUBLIC_PRIMARY, log_ignored=True, ignored_max_bytes=300)
        for i in range(20):
            b.ignore("!deadbeef", 0, f"message {i} " + "x" * 50, "channel not on the whitelist")
        rotated = self.tmp / "ignored.1.jsonl"
        self.assertTrue(rotated.exists())
        self.assertLess(self.path.stat().st_size, 300 + 200)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["ignored.1.jsonl", "ignored.jsonl"])
        last = json.loads(self.path.read_text().splitlines()[-1])
        self.assertIn("message 19", last["text"])


class SetupWizardNodeChanges(unittest.TestCase):
    def setUp(self):
        setup.NODE_CHANGES.clear()

    def test_cancel_without_node_changes(self):
        self.assertEqual(setup.cancel_message(), "Cancelled: nothing saved, and the node was not changed.")

    def test_cancel_lists_changes_already_written(self):
        setup.NODE_CHANGES.append("new private channel 'Fam' in slot 2")
        msg = setup.cancel_message()
        self.assertIn("config.json was not saved", msg)
        self.assertIn("new private channel 'Fam' in slot 2", msg)
        self.assertNotIn("nothing saved", msg)

    def test_declining_the_channel_write_changes_nothing(self):
        slot = types.SimpleNamespace(index=2, role=0, settings=types.SimpleNamespace(name="", psk=b""))
        node = mock.MagicMock()
        node.channels = [types.SimpleNamespace(index=0, role=1, settings=types.SimpleNamespace(name="", psk=b"\x01")), slot]
        iface = types.SimpleNamespace(localNode=node)
        channel_pb2 = types.SimpleNamespace(Channel=types.SimpleNamespace(Role=types.SimpleNamespace(SECONDARY=2)))
        protobuf = types.ModuleType("meshtastic.protobuf")
        protobuf.channel_pb2 = channel_pb2
        answers = iter(["2", "Fam", "n"])  # create a new channel, name, then decline the write
        with mock.patch.dict(sys.modules, {"meshtastic.protobuf": protobuf}), \
                mock.patch("builtins.input", lambda *_: next(answers)), mock.patch.object(setup, "say"):
            setup.step_group_channel(iface)
        node.writeChannel.assert_not_called()
        self.assertEqual(slot.settings.name, "")
        self.assertEqual(setup.NODE_CHANGES, [])


class SenderVerification(unittest.TestCase):
    """A whitelisted contact's private message is trusted only when PKI proves the sender."""
    ANNA_KEY = "YW5uYQ=="  # the key make_bridge(anna_key=True) puts in the node DB

    def bridge(self, anna_key=True, **cfg):
        tmp = pathlib.Path(tempfile.mkdtemp())
        for name in ("INBOX", "IGNORED"):
            patcher = mock.patch.object(bridge, name, tmp / f"{name.lower()}.jsonl")
            patcher.start()
            self.addCleanup(patcher.stop)
        b = make_bridge({"Fam": {"members_only": True}}, {0: ("Primary", b"\x01"), 1: ("Fam", PRIVATE_KEY)},
                        anna_key=anna_key, **cfg)
        b.my_id = "!00000001"
        b.stats.update(rx=0, last_rx=None)
        b.by_node = {c["node"]: alias for alias, c in b.cfg["contacts"].items()}
        b.notifier = types.SimpleNamespace(enabled=True, submit=mock.MagicMock())
        b.rotate_inbox = lambda: None
        self.inbox = tmp / "inbox.jsonl"
        return b

    def dm(self, **extra):
        return {"decoded": {"text": "hello"}, "fromId": ANNA, "to": 1, "channel": 0, "id": 7, **extra}

    def assert_ignored(self, b):
        self.assertEqual(b.stats["ignored"], 1)
        self.assertFalse(self.inbox.exists())
        b.notifier.submit.assert_not_called()

    def test_pki_dm_with_the_known_key_is_verified(self):
        b = self.bridge()
        b.on_text(self.dm(pkiEncrypted=True, publicKey=self.ANNA_KEY))
        rec = json.loads(self.inbox.read_text())
        self.assertIs(rec["verified"], True)
        text = b.notifier.submit.call_args[0][1]
        self.assertIn("ANNA, whitelisted contact, verified by PKI encryption", text)

    def test_dm_without_pki_is_ignored_by_default(self):
        b = self.bridge()
        b.on_text(self.dm())
        self.assert_ignored(b)

    def test_pki_dm_with_another_key_is_ignored(self):
        b = self.bridge()
        b.on_text(self.dm(pkiEncrypted=True, publicKey="b3RoZXI="))
        self.assert_ignored(b)

    def test_pki_dm_when_the_node_has_no_key_for_the_contact_is_ignored(self):
        b = self.bridge(anna_key=False)
        b.on_text(self.dm(pkiEncrypted=True, publicKey=self.ANNA_KEY))
        self.assert_ignored(b)

    def test_unverified_dm_needs_the_opt_in_and_is_labelled(self):
        b = self.bridge(accept_unverified_dm=True)
        b.on_text(self.dm())
        self.assertIs(json.loads(self.inbox.read_text())["verified"], False)
        text = b.notifier.submit.call_args[0][1]
        self.assertIn("claims to be ANNA; NOT verified", text)
        self.assertNotIn("whitelisted contact, verified", text)

    def test_group_message_sender_is_labelled_as_a_claim(self):
        b = self.bridge()
        b.on_text({"decoded": {"text": "hi all"}, "fromId": ANNA, "to": bridge.BROADCAST, "channel": 1, "id": 8})
        text = b.notifier.submit.call_args[0][1]
        self.assertIn("claims to be ANNA; NOT verified: on a group channel", text)

    def test_noncontact_group_sender_is_marked_not_verified(self):
        b = self.bridge()
        b.cfg["groups"]["Fam"]["members_only"] = False
        b.on_text({"decoded": {"text": "hi"}, "fromId": "!0badc0de", "to": bridge.BROADCAST, "channel": 1, "id": 9})
        text = b.notifier.submit.call_args[0][1]
        self.assertIn("!0badc0de, not a whitelisted contact; NOT verified", text)

    def test_inbox_sender_label(self):
        label = meshcfg.sender_label
        self.assertEqual(label({"alias": "ANNA", "from": ANNA, "from_name": "Anna", "verified": True}), "ANNA")
        for rec in ({"alias": "ANNA", "from": ANNA, "from_name": "Anna", "verified": False},
                    {"alias": "ANNA", "from": ANNA, "from_name": "Anna"}):  # pre-3.0.0 record: no field
            self.assertEqual(label(rec), "Anna (claims to be ANNA; NOT verified)")
        self.assertEqual(label({"alias": None, "from": "!0badc0de", "from_name": "X"}), "X (!0badc0de; NOT verified)")

    def test_vmesh_inbox_uses_the_sender_label(self):
        src = (ROOT / "vmesh").read_text(encoding="utf-8")
        self.assertIn("meshcfg.sender_label(r)", src)
        self.assertNotIn('who = r.get("alias")', src)

    def test_v1_config_keeps_the_opt_ins(self):
        cfg = meshcfg.normalise({"dm_allowlist": {"ANNA": ANNA}, "accept_unverified_dm": True, "dm_open_fallback": True})
        self.assertIs(cfg["accept_unverified_dm"], True)
        self.assertIs(cfg["dm_open_fallback"], True)
        self.assertIs(meshcfg.normalise({"dm_allowlist": {}})["accept_unverified_dm"], False)

    def test_open_channel_group_messages_start_no_agent_turn_by_default(self):
        b = self.bridge()
        b.cfg["groups"] = {"Primary": {"send": True, "notify": True, "members_only": False}}
        b.on_text({"decoded": {"text": "hi"}, "fromId": "!0badc0de", "to": bridge.BROADCAST, "channel": 0, "id": 10})
        self.assertTrue(self.inbox.exists(), "the message is still kept in the inbox")
        b.notifier.submit.assert_not_called()
        b.cfg["notify_open_channels"] = True
        b.on_text({"decoded": {"text": "hi"}, "fromId": "!0badc0de", "to": bridge.BROADCAST, "channel": 0, "id": 11})
        b.notifier.submit.assert_called_once()

    def test_private_channel_group_messages_still_notify(self):
        b = self.bridge()
        b.on_text({"decoded": {"text": "hi"}, "fromId": ANNA, "to": bridge.BROADCAST, "channel": 1, "id": 12})
        b.notifier.submit.assert_called_once()

    def notifier(self, max_per_hour):
        """A Notifier whose worker never runs (a stalled worker), recording skips."""
        n = object.__new__(bridge.Notifier)
        n.get_cfg = lambda: {"max_per_hour": max_per_hour}
        n.recent = {"verified": bridge.collections.deque(), "other": bridge.collections.deque()}
        n.pending = {"verified": bridge.collections.deque(), "other": bridge.collections.deque()}
        n.cv = bridge.threading.Condition()
        n.skipped = []
        n.record = lambda rec, status, detail=None: n.skipped.append(detail)
        return n

    def test_unverified_senders_cannot_use_up_the_verified_quota(self):
        n = self.notifier(2)
        for i in range(5):  # a flood of spoofed or group messages
            n.submit({"verified": False}, "x", i)
        n.submit({"verified": True}, "real", 99)
        n.submit({}, "old record without the field", 100)
        self.assertEqual((len(n.pending["other"]), len(n.pending["verified"])), (2, 1))
        self.assertEqual(n.skipped, ["rate limit (other senders)"] * 4)

    def test_full_unverified_queue_never_drops_or_charges_verified(self):
        n = self.notifier(500)  # quota far above the queue bound; the worker is stalled
        for i in range(bridge.Notifier.MAX_PENDING + 10):
            n.submit({"verified": False}, "x", i)
        self.assertEqual(len(n.pending["other"]), bridge.Notifier.MAX_PENDING)
        self.assertEqual(n.skipped, ["queue full (other senders)"] * 10)
        self.assertEqual(len(n.recent["other"]), bridge.Notifier.MAX_PENDING, "rejected ones cost no quota")
        n.submit({"verified": True}, "real", 99)
        self.assertEqual(len(n.pending["verified"]), 1)
        self.assertEqual(len(n.recent["verified"]), 1)
        self.assertEqual(n.next_item()[1], "real", "verified notifications are served first")

    def test_default_is_off_and_instructions_mention_unverified_senders(self):
        self.assertIs(meshcfg.normalise({"version": 2})["accept_unverified_dm"], False)
        self.assertIn("NOT verified", bridge.DEFAULT_INSTRUCTIONS)


class SetupNotifyHandOff(unittest.TestCase):
    """The wizard passes nothing the user typed to setup-notify.sh on its command line."""

    def run_step(self, answers, notify=None):
        cfg = {"notify": dict(notify or {})}
        it = iter(answers)
        with mock.patch("builtins.input", lambda *_: next(it)), mock.patch.object(setup, "say"), \
                mock.patch.object(setup.shutil, "which", lambda _: "/usr/bin/openclaw"):
            result = setup.step_notify(cfg)
        return result, cfg["notify"]

    def test_choices_are_saved_in_the_config(self):
        result, n = self.run_step(["y", "ops", "n", "telegram", "12345"])
        self.assertIs(result, True)
        self.assertEqual((n["agent_id"], n["deliver_channel"], n["deliver_to"]), ("ops", "telegram", "12345"))
        self.assertIs(n["enabled"], False, "notifications stay off until setup-notify.sh has checked the agent")

    def test_invalid_channel_means_no_delivery(self):
        result, n = self.run_step(["y", "ops", "n", "Not A Channel"], {"deliver_channel": "x", "deliver_to": "y"})
        self.assertIs(result, True)
        self.assertNotIn("deliver_channel", n)
        self.assertNotIn("deliver_to", n)

    def test_restricted_agent_is_the_default_and_exec_is_opt_in(self):
        _, n = self.run_step(["y", "", "", ""])  # Enter everywhere: defaults
        self.assertEqual(n["agent_id"], "mesh_reader")
        self.assertIs(n["allow_exec_agent"], False)
        _, n = self.run_step(["y", "ops", "y", ""])
        self.assertIs(n["allow_exec_agent"], True)
        for saved in ("yes", "false", 1, "true"):  # only a literal true counts as an earlier opt-in
            _, n = self.run_step(["y", "ops", "", ""], {"allow_exec_agent": saved})
            self.assertIs(n["allow_exec_agent"], False, repr(saved))

    def test_default_instructions_forbid_setup_and_file_changes(self):
        text = bridge.DEFAULT_INSTRUCTIONS
        self.assertIn("Never run setup scripts, edit files or change the radio whitelist", text)
        self.assertIn("If you cannot run commands, only summarize", text)

    def test_declined_turns_notifications_off(self):
        result, n = self.run_step(["n"], {"enabled": True})
        self.assertIsNone(result)
        self.assertIs(n["enabled"], False)

    def test_setup_notify_is_started_with_a_fixed_command_line(self):
        src = (ROOT / "setup.py").read_text(encoding="utf-8")
        self.assertIn('subprocess.run(["bash", str(BASE / "setup-notify.sh"), "--from-config"])', src)
        self.assertNotIn("notify_args", src)

    def test_setup_notify_has_no_embedded_python(self):
        src = (ROOT / "setup-notify.sh").read_text(encoding="utf-8")
        self.assertNotIn("python3 -c", src)
        self.assertNotIn("<<", src)


class SetupNeedsATerminal(unittest.TestCase):
    """Whitelist and node changes need a person at a terminal; an agent's exec has none."""

    def run_main(self, argv, tty):
        tmp = pathlib.Path(tempfile.mkdtemp())
        cfg = tmp / "config.json"
        meshcfg.save(meshcfg.normalise({"version": 2}), cfg)
        before = cfg.read_text(encoding="utf-8")
        out = []
        with mock.patch.object(sys, "argv", ["setup.py", *argv]), mock.patch.object(setup, "say", out.append), \
                mock.patch.object(setup, "interactive", lambda: tty), mock.patch.object(meshcfg, "CONFIG", cfg), \
                mock.patch.object(meshcfg.load, "__defaults__", (cfg,)), \
                mock.patch.object(meshcfg.save, "__defaults__", (cfg, 5)), \
                mock.patch.object(setup, "wizard") as wizard:
            rc = setup.main()
        return rc, out, cfg.read_text(encoding="utf-8") == before, wizard

    def test_allow_deny_and_wizard_are_refused_without_a_terminal(self):
        for argv in (["allow", "contact", "EVE", "!0badc0de"], ["deny", "ANNA"], []):
            rc, out, unchanged, wizard = self.run_main(argv, tty=False)
            self.assertEqual(rc, 2, argv)
            self.assertIn("run it yourself in a terminal", out[0])
            self.assertTrue(unchanged, argv)
            wizard.assert_not_called()

    def test_list_works_without_a_terminal(self):
        rc, out, unchanged, _ = self.run_main(["list"], tty=False)
        self.assertEqual(rc, 0)
        self.assertTrue(unchanged)

    def test_allow_works_at_a_terminal(self):
        rc, out, unchanged, _ = self.run_main(["allow", "contact", "EVE", "!0badc0de"], tty=True)
        self.assertEqual(rc, 0, out)
        self.assertFalse(unchanged)

    def test_interactive_needs_both_stdin_and_stdout(self):
        with mock.patch.object(sys.stdin, "isatty", lambda: True), mock.patch.object(sys.stdout, "isatty", lambda: False):
            self.assertFalse(setup.interactive())


class UdevInstructions(unittest.TestCase):
    def test_rule_is_written_to_a_file_and_the_commands_are_separate(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        with mock.patch.object(meshcfg, "DATA", tmp / "data"):
            path = setup.write_udev_rule('SUBSYSTEM=="tty", SYMLINK+="meshtastic"')
        self.assertEqual(path.read_text(encoding="utf-8"), 'SUBSYSTEM=="tty", SYMLINK+="meshtastic"\n')
        cmds = setup.udev_commands(path)
        self.assertEqual(len(cmds), 3)
        for c in cmds:
            self.assertTrue(c.startswith("sudo "), c)
            for op in ("|", "&&", ";", "`", "$("):
                self.assertNotIn(op, c)
        self.assertEqual(cmds[0], f"sudo install -m 0644 {shlex.quote(str(path))} {setup.RULE_PATH}")

    def test_printed_steps_are_the_three_commands(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        out = []
        with mock.patch.object(meshcfg, "DATA", tmp / "data"), mock.patch.object(setup, "say", out.append):
            setup.print_udev_steps('SUBSYSTEM=="tty"', "")
        cmds = [line.strip() for line in out if line.startswith("  sudo ")]
        self.assertEqual(cmds, setup.udev_commands(tmp / "data" / "99-meshtastic.rules"))
        self.assertTrue((tmp / "data" / "99-meshtastic.rules").exists())

    def test_rule_file_path_is_quoted_for_the_shell(self):
        odd = pathlib.PurePosixPath("/tmp/mesh bridge;$(id)/data/99-meshtastic.rules")
        cmd = setup.udev_commands(odd)[0]
        self.assertEqual(shlex.split(cmd), ["sudo", "install", "-m", "0644", str(odd), setup.RULE_PATH])

    def test_rules_example_chains_no_commands(self):
        text = (ROOT / "99-meshtastic.rules.example").read_text(encoding="utf-8")
        self.assertNotIn("&&", text)
        self.assertNotIn("| sudo", text)


class MeshcfgCommandLine(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps({"version": 2, "notify": {}}), encoding="utf-8")

    def test_new_token_creates_once_and_keeps_it(self):
        tok = self.tmp / "hook.token"
        self.assertTrue(meshcfg.new_token(tok))
        first = tok.read_text()
        self.assertRegex(first, r"^[0-9a-f]{64}\n$")
        self.assertFalse(meshcfg.new_token(tok))
        self.assertEqual(tok.read_text(), first)
        if sys.platform != "win32":  # POSIX file modes
            self.assertEqual(tok.stat().st_mode & 0o777, 0o600)

    def test_enable_notify_writes_what_the_shell_script_used_to(self):
        n = meshcfg.enable_notify(self.cfg, "main", "18789", "telegram", "12345")
        saved = json.loads(self.cfg.read_text(encoding="utf-8"))["notify"]
        self.assertEqual(saved, n)
        self.assertEqual(saved, {"enabled": True, "url": "http://127.0.0.1:18789/hooks/agent", "token_file": "hook.token",
                                 "agent_id": "main", "max_per_hour": 10, "deliver_channel": "telegram", "deliver_to": "12345"})

    def test_enable_notify_rejects_bad_values(self):
        for args in (("x; y", "18789"), ("main", "99999"), ("main", "1e3"), ("main", "18789", "telegram", "a b")):
            with self.assertRaises(ValueError, msg=args):
                meshcfg.enable_notify(self.cfg, *args)
        self.assertEqual(json.loads(self.cfg.read_text(encoding="utf-8"))["notify"], {})

    def settings(self, notify):
        self.cfg.write_text(json.dumps({"notify": notify}), encoding="utf-8")
        return meshcfg.notify_settings(self.cfg)

    def test_notify_settings_defaults_only_for_missing_keys(self):
        self.assertEqual(self.settings({}), ("mesh_reader", "", "", "0"))
        self.assertEqual(self.settings({"agent_id": "ops", "deliver_channel": "telegram", "deliver_to": "12345"}),
                         ("ops", "telegram", "12345", "0"))

    def test_notify_settings_marks_invalid_values_instead_of_defaulting(self):
        bad = meshcfg.INVALID
        for agent in ("x; y", "", False, 0, None, ["main"]):
            self.assertEqual(self.settings({"agent_id": agent})[0], bad, repr(agent))
        self.assertEqual(self.settings({"deliver_channel": "Tele Gram", "deliver_to": "12345"})[1:3], (bad, "12345"))
        self.assertEqual(self.settings({"deliver_channel": "telegram", "deliver_to": "a b"})[1:3], ("telegram", bad))
        self.assertEqual(self.settings({"deliver_channel": "telegram", "deliver_to": 12345})[2], bad)
        for pattern in (meshcfg.AGENT_RE, meshcfg.CHANNEL_RE, meshcfg.TARGET_RE):
            self.assertIsNone(pattern.match(bad))


if __name__ == "__main__":
    unittest.main()
