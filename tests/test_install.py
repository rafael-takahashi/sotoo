"""install.sh and the systemd unit, run against a throwaway $HOME with a fake systemctl."""

import configparser
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNIT = ROOT / "systemd" / "sotoo.service"
INSTALL = ROOT / "install.sh"

FAKE_SYSTEMCTL = """#!/bin/sh
echo "$@" >> "$SYSTEMCTL_LOG"
case "$*" in
  *is-active*) [ -n "$FAKE_ACTIVE" ] && exit 0 || exit 3 ;;
esac
exit 0
"""


def read_unit() -> configparser.ConfigParser:
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str  # systemd keys are case-sensitive
    unit.read(UNIT)
    return unit


class UnitTests(unittest.TestCase):
    def test_runs_the_daemon_and_restarts_on_crash(self):
        service = read_unit()["Service"]
        self.assertTrue(service["ExecStart"].endswith("/.local/bin/sotoo daemon"))
        self.assertEqual(service["Restart"], "on-failure")

    def test_does_not_restart_loop_when_another_daemon_owns_the_socket(self):
        from sotoo.daemon import EXIT_ALREADY_RUNNING

        self.assertEqual(read_unit()["Service"]["RestartPreventExitStatus"], str(EXIT_ALREADY_RUNNING))

    def test_tied_to_the_graphical_session(self):
        unit = read_unit()
        self.assertIn("graphical-session.target", unit["Unit"]["PartOf"])
        self.assertIn("graphical-session.target", unit["Unit"]["After"])
        self.assertEqual(unit["Install"]["WantedBy"], "graphical-session.target")


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / "systemctl.log"
        fake = self.home / "fake-systemctl"
        fake.write_text(FAKE_SYSTEMCTL)
        fake.chmod(0o755)
        (self.home / ".mozilla").mkdir()
        self.env = {
            "HOME": str(self.home),
            "PATH": os.environ["PATH"],
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "SYSTEMCTL": str(fake),
            "SYSTEMCTL_LOG": str(self.log),
            "SOTOO_SOCKET": str(self.home / "no-daemon.sock"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args, **env):
        return subprocess.run(
            ["sh", str(INSTALL), *args], env={**self.env, **env}, capture_output=True, text=True, timeout=30
        )

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_install_sets_everything_up(self):
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        link = self.home / ".local" / "bin" / "sotoo"
        self.assertEqual(link.resolve(), (ROOT / "bin" / "sotoo").resolve())
        self.assertTrue((self.home / ".config" / "sotoo" / "config.toml").exists())
        manifest = json.loads((self.home / ".mozilla" / "native-messaging-hosts" / "sotoo.json").read_text())
        self.assertEqual(Path(manifest["path"]).resolve(), (ROOT / "bin" / "sotoo-nmhost").resolve())
        self.assertIn(f"--user enable --now {UNIT}", self.calls())

    def test_install_adds_a_settings_entry_to_rofi(self):
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        entry = configparser.ConfigParser(interpolation=None)
        entry.optionxform = str
        entry.read(self.home / ".local" / "share" / "applications" / "sotoo-settings.desktop")
        e = entry["Desktop Entry"]
        self.assertEqual(e["Name"], "Sotoo")
        self.assertEqual(e["Exec"], f"{self.home}/.local/bin/sotoo settings")
        from sotoo.settings import desktop_apps

        apps = desktop_apps([self.home / ".local" / "share"])
        self.assertEqual([a.target for a in apps], ["sotoo"])

    def test_install_twice_is_harmless_and_keeps_your_config(self):
        self.run_install()
        config = self.home / ".config" / "sotoo" / "config.toml"
        config.write_text("# mine\n")
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(config.read_text(), "# mine\n")

    def test_reinstall_restarts_a_running_service_to_load_new_code(self):
        r = self.run_install(FAKE_ACTIVE="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--user restart sotoo.service", self.calls())

    def test_refuses_to_replace_a_real_file_at_the_command_path(self):
        bin_dir = self.home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        (bin_dir / "sotoo").write_text("#!/bin/sh\necho someone else's\n")
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("someone else's", (bin_dir / "sotoo").read_text())

    def test_uninstall_removes_integration_but_keeps_config_and_log(self):
        self.run_install()
        data = self.home / ".local" / "share" / "sotoo"
        data.mkdir(parents=True)
        (data / "intents.db").write_text("x")
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.home / ".local" / "bin" / "sotoo").exists())
        self.assertFalse((self.home / ".mozilla" / "native-messaging-hosts" / "sotoo.json").exists())
        self.assertFalse((self.home / ".local" / "share" / "applications" / "sotoo-settings.desktop").exists())
        self.assertIn("--user disable --now sotoo.service", self.calls())
        self.assertTrue((self.home / ".config" / "sotoo" / "config.toml").exists())
        self.assertTrue((data / "intents.db").exists())


if __name__ == "__main__":
    unittest.main()
