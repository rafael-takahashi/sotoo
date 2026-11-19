import unittest

from sotoo.protocol import ProtocolError, decode, encode, parse_budget
from sotoo.state import GateState
from sotoo.store import Store
from tests.helpers import FakeClock


class ProtocolTests(unittest.TestCase):
    def test_roundtrip(self):
        self.assertEqual(decode(encode({"op": "ping", "x": "ç"})), {"op": "ping", "x": "ç"})

    def test_rejects_non_object_and_garbage(self):
        for bad in (b"[1]\n", b"nope\n", b"\xff\n"):
            with self.assertRaises(ProtocolError):
                decode(bad)

    def test_budget(self):
        self.assertIsNone(parse_budget(""))
        self.assertEqual(parse_budget("20"), 20)
        self.assertEqual(parse_budget("20m"), 20)
        self.assertEqual(parse_budget("45 min"), 45)
        self.assertEqual(parse_budget("1.5h"), 90)
        for bad in ("soon", "0", "-5m", "30h"):
            with self.assertRaises(ValueError):
                parse_budget(bad)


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


class StoreTests(unittest.TestCase):
    def test_record_and_recent(self):
        s = Store(":memory:")
        s.record(source="rofi", target="firefox", decision="proceed", intention="read docs", budget_minutes=20)
        s.record(source="rofi", target="steam", decision="cancel", reason="user")
        rows = s.recent()
        self.assertEqual([r["target"] for r in rows], ["steam", "firefox"])
        self.assertEqual(rows[1]["intention"], "read docs")
        self.assertEqual(rows[1]["budget_minutes"], 20)

    def test_usable_from_another_thread(self):
        # The daemon opens the store on the GTK thread and records from the IPC thread.
        import threading

        s = Store(":memory:")
        errors = []
        t = threading.Thread(target=lambda: self._safe(errors, s))
        t.start()
        t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(s.recent()), 1)

    @staticmethod
    def _safe(errors, s):
        try:
            s.record(source="rofi", target="x", decision="proceed")
        except Exception as exc:  # pragma: no cover
            errors.append(exc)


if __name__ == "__main__":
    unittest.main()
