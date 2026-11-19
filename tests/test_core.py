import unittest

from sotoo.protocol import ProtocolError, decode, encode
from sotoo.state import GateState
from tests.helpers import FakeClock


class ProtocolTests(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(decode(encode({"op": "ping", "x": "ç"})), {"op": "ping", "x": "ç"})

    def test_rejects_non_object_and_garbage(self):
        for bad in (b"[1]\n", b"nope\n", b"\xff\n"):
            with self.assertRaises(ProtocolError):
                decode(bad)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.state = GateState(clock=self.clock)
        self.changes = 0
        self.state.subscribe(lambda: setattr(self, "changes", self.changes + 1))

    def test_default_prompts(self):
        self.assertIsNone(self.state.bypass_reason())

    def test_sharing_any_source(self):
        self.state.set_sharing("hyprland", True)
        self.state.set_sharing("pipewire", True)
        self.assertEqual(self.state.bypass_reason(), "screenshare")
        self.state.set_sharing("hyprland", False)
        self.assertEqual(self.state.bypass_reason(), "screenshare")  # pipewire still active
        self.state.set_sharing("pipewire", False)
        self.assertIsNone(self.state.bypass_reason())

    def test_listener_fires_only_on_effective_change(self):
        self.state.set_sharing("hyprland", True)
        self.state.set_sharing("pipewire", True)  # already sharing: no change
        self.state.set_sharing("pipewire", False)
        self.assertEqual(self.changes, 1)
        self.state.set_sharing("hyprland", False)
        self.assertEqual(self.changes, 2)

    def test_sharing_ttl_expires_failsafe(self):
        self.state.set_sharing("hyprland", True, ttl=60)
        self.assertTrue(self.state.sharing)
        self.clock.advance(61)
        self.assertFalse(self.state.sharing)
        self.assertIsNone(self.state.bypass_reason())

    def test_pause_expires(self):
        self.state.pause(10)
        self.assertEqual(self.state.bypass_reason(), "paused")
        self.clock.advance(601)
        self.assertIsNone(self.state.bypass_reason())

    def test_resume_clears_everything(self):
        self.state.set_enabled(False)
        self.state.pause(10)
        self.state.set_sharing("hyprland", True)
        self.state.resume()
        self.assertIsNone(self.state.bypass_reason())

    def test_priority(self):
        self.state.pause(10)
        self.state.set_sharing("manual", True)
        self.assertEqual(self.state.bypass_reason(), "screenshare")
        self.state.set_enabled(False)
        self.assertEqual(self.state.bypass_reason(), "disabled")


class ConfigTests(unittest.TestCase):
    def load(self, text):
        import tempfile
        from pathlib import Path

        from sotoo.config import load

        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as f:
            f.write(text)
        try:
            return load(Path(f.name))
        finally:
            Path(f.name).unlink()

    def test_site_mode(self):
        cfg = self.load('[firefox]\nsite_mode = "all"\nignored_sites = ["github.com"]\n')
        self.assertEqual(cfg.to_public()["site_mode"], "all")
        self.assertEqual(cfg.to_public()["ignored_sites"], ["github.com"])

    def test_lists_are_the_default(self):
        cfg = self.load("")
        self.assertEqual((cfg.launch_mode, cfg.site_mode), ("list", "list"))

    def test_launch_mode(self):
        cfg = self.load('[launch]\nmode = "list"\ndistracting = ["steam", "discord"]\n')
        self.assertEqual((cfg.launch_mode, cfg.distracting_targets), ("list", ["steam", "discord"]))
        self.assertEqual(self.load('[launch]\nmode = "some"\n').launch_mode, "list")

    def test_old_allowance_key_is_ignored(self):
        # The per-tab allowance was removed (2026-11-19); old config files still load.
        cfg = self.load('[firefox]\ndefault_allowance_minutes = 30\nsite_mode = "all"\n')
        self.assertEqual(cfg.site_mode, "all")
        self.assertFalse(hasattr(cfg, "default_site_allowance"))
        self.assertNotIn("default_site_allowance", cfg.to_public())

    def test_bad_values_fall_back(self):
        cfg = self.load('[firefox]\nsite_mode = "everything"\n[prompt]\ntimeout_seconds = "x"\n')
        self.assertEqual(cfg.site_mode, "list")
        self.assertEqual(cfg.prompt_timeout, 300.0)

    def test_blank_new_tab_does_not_prompt_by_default(self):
        # Opening a blank tab is fine; only going to a website should prompt (user, 2026-11-16).
        from sotoo.config import Config

        self.assertFalse(Config().prompt_new_tab)
        self.assertFalse(Config().to_public()["prompt_new_tab"])

    def test_missing_file(self):
        from pathlib import Path

        from sotoo.config import load

        self.assertEqual(load(Path("/nonexistent/sotoo.toml")).site_mode, "list")


if __name__ == "__main__":
    unittest.main()
