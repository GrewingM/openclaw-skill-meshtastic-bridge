"""Offline tests for bridge.py and setup.py. The meshtastic and pubsub packages are replaced by
stubs, so no radio, serial port or network is needed.

Run: python -m unittest discover -s tests
"""
import json
import pathlib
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


if __name__ == "__main__":
    unittest.main()
