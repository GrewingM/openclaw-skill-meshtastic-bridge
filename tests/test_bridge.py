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


def make_bridge(groups, channels, open_channels, my_key=True, anna_key=False, **cfg_extra):
    """A Bridge without __init__ (which would connect), with the given whitelist and node state."""
    b = object.__new__(bridge.Bridge)
    cfg = meshcfg.normalise({"version": 2, "contacts": {"ANNA": {"node": ANNA}}, "groups": groups, **cfg_extra})
    b.cfg = cfg
    b.channels = channels
    b.open_channels = set(open_channels)
    b.stats = {"ignored": 0}
    b.lock = mock.MagicMock()
    me = {"user": {"id": "!00000001", **({"publicKey": "bWU="} if my_key else {})}}
    anna = {"user": {"id": ANNA, **({"publicKey": "YW5uYQ=="} if anna_key else {})}}
    b.iface = types.SimpleNamespace(getMyNodeInfo=lambda: me, nodes={ANNA: anna})
    return b


class DirectMessageRouting(unittest.TestCase):
    def test_dm_without_pki_never_falls_back_to_an_open_channel(self):
        # the only sendable group is the public primary channel: the DM must be refused
        b = make_bridge({"Primary": {}}, {0: "Primary"}, open_channels=[0])
        with self.assertRaisesRegex(ValueError, "no private route to ANNA"):
            b.resolve("ANNA")

    def test_dm_without_any_group_and_without_pki_is_refused_not_sent_on_channel_0(self):
        b = make_bridge({}, {0: "Primary"}, open_channels=[0])
        with self.assertRaisesRegex(ValueError, "no private route"):
            b.resolve("anna")

    def test_dm_uses_a_private_group_channel_and_skips_open_ones(self):
        b = make_bridge({"Primary": {}, "Family": {}}, {0: "Primary", 1: "Family"}, open_channels=[0])
        self.assertEqual(b.resolve("ANNA"), (ANNA, 1, "ANNA"))

    def test_dm_with_pki_is_allowed_even_without_a_private_channel(self):
        b = make_bridge({"Primary": {}}, {0: "Primary"}, open_channels=[0], anna_key=True)
        dest, ch, label = b.resolve("ANNA")
        self.assertEqual((dest, label), (ANNA, "ANNA"))
        self.assertEqual(ch, 0)

    def test_pki_needs_both_keys(self):
        b = make_bridge({"Primary": {}}, {0: "Primary"}, open_channels=[0], my_key=False, anna_key=True)
        with self.assertRaises(ValueError):
            b.resolve("ANNA")

    def test_open_fallback_is_an_explicit_opt_in(self):
        b = make_bridge({"Primary": {}}, {0: "Primary"}, open_channels=[0], dm_open_fallback=True)
        with self.assertLogs("meshbridge", "WARNING"):
            self.assertEqual(b.resolve("ANNA"), (ANNA, 0, "ANNA"))

    def test_defaults_are_safe(self):
        cfg = meshcfg.normalise({"version": 2})
        self.assertFalse(cfg["dm_open_fallback"])
        self.assertFalse(cfg["log_ignored"])

    def test_groups_still_resolve_as_before(self):
        b = make_bridge({"Family": {}}, {0: "Primary", 1: "Family"}, open_channels=[0])
        self.assertEqual(b.resolve("family"), (bridge.BROADCAST, 1, "Family"))


class IgnoredMessages(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.path = self.tmp / "ignored.jsonl"
        patcher = mock.patch.object(bridge, "IGNORED", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_not_written_by_default(self):
        b = make_bridge({}, {0: "Primary"}, open_channels=[0])
        b.ignore("!deadbeef", 0, "SECRET-TEXT-SENTINEL", "channel not on the whitelist")
        self.assertFalse(self.path.exists())
        self.assertEqual(b.stats["ignored"], 1)

    def test_log_ignored_is_capped_with_one_rotated_file(self):
        b = make_bridge({}, {0: "Primary"}, open_channels=[0], log_ignored=True, ignored_max_bytes=300)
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
