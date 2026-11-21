"""Settings window logic that doesn't need GTK: config writing, app discovery, toggles."""

import asyncio
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from sotoo import settings
from sotoo.broker import Broker
from sotoo.config import Config, dump, load
from sotoo.server import Server
from sotoo.state import GateState
from tests.helpers import FakePrompter


class DumpTests(unittest.TestCase):
    def roundtrip(self, cfg):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text(dump(cfg))
            return load(p)

    def test_roundtrip_keeps_every_setting(self):
        cfg = Config(
            prompt_timeout=120,
            launch_mode="all",
            exempt_targets=["ghostty"],
            distracting_targets=["steam", "herdr-app"],
            prompt_new_tab=True,
            site_mode="all",
            distracting_sites=["youtube.com"],
            ignored_sites=["github.com", "wikipedia.org"],
            screenshare_detection=False,
            screencast_min_seconds=2,
            screencast_max_hours=6,
            pipewire_poll_seconds=3,
        )
        self.assertEqual(self.roundtrip(cfg), cfg)

    def test_defaults_roundtrip(self):
        self.assertEqual(self.roundtrip(Config()), Config())

    def test_strings_are_escaped(self):
        cfg = Config(distracting_targets=['we"ird', "back\\slash"])
        self.assertEqual(self.roundtrip(cfg).distracting_targets, ['we"ird', "back\\slash"])


def write_entry(directory, name, body):
    path = Path(directory) / "applications" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[Desktop Entry]\nType=Application\n" + body)


class DesktopAppsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.user = Path(self.tmp.name) / "user"
        self.system = Path(self.tmp.name) / "system"

    def tearDown(self):
        self.tmp.cleanup()

    def apps(self):
        return {a.target: a for a in settings.desktop_apps([self.user, self.system])}

    def test_targets_match_what_rofi_launches(self):
        write_entry(self.system, "firefox.desktop", "Name=Firefox\nExec=/usr/lib/firefox/firefox %u\nIcon=firefox\n")
        write_entry(self.system, "codium.desktop", "Name=VSCodium\nExec=/usr/bin/codium %F\n")
        write_entry(self.system, "btop.desktop", "Name=btop++\nExec=btop\nTerminal=true\n")
        write_entry(self.system, "x.desktop", "Name=Sober\nExec=/usr/bin/flatpak run --branch=stable org.vinegarhq.Sober @@u %u @@\n")
        apps = self.apps()
        self.assertEqual(set(apps), {"firefox", "codium", "btop", "org.vinegarhq.Sober"})
        self.assertEqual((apps["firefox"].name, apps["firefox"].icon), ("Firefox", "firefox"))

    def test_hidden_entries_are_skipped(self):
        write_entry(self.system, "a.desktop", "Name=A\nExec=a\nNoDisplay=true\n")
        write_entry(self.system, "b.desktop", "Name=B\nExec=b\nHidden=true\n")
        write_entry(self.system, "c.desktop", "Name=C\nExec=c\n")
        (self.system / "applications" / "d.desktop").write_text("[Desktop Entry]\nType=Link\nName=D\nURL=x\n")
        self.assertEqual(set(self.apps()), {"c"})

    def test_user_entries_override_system_ones(self):
        write_entry(self.system, "foo.desktop", "Name=Foo\nExec=foo\n")
        write_entry(self.user, "foo.desktop", "Name=Foo\nExec=foo\nNoDisplay=true\n")
        self.assertEqual(self.apps(), {})

    def test_same_program_listed_once_sorted_by_name(self):
        write_entry(self.system, "zed.desktop", "Name=zed\nExec=zeditor\n")
        write_entry(self.system, "b.desktop", "Name=Beta\nExec=beta\n")
        write_entry(self.system, "b2.desktop", "Name=Beta (new window)\nExec=beta --new-window\n")
        self.assertEqual([a.name for a in settings.desktop_apps([self.system])], ["Beta", "zed"])

    def test_desktop_specific_entries_follow_the_current_desktop(self):
        write_entry(self.system, "kde.desktop", "Name=K\nExec=k\nOnlyShowIn=KDE;\n")
        write_entry(self.system, "hypr.desktop", "Name=H\nExec=h\nOnlyShowIn=GNOME;Hyprland;\n")
        write_entry(self.system, "nothypr.desktop", "Name=N\nExec=n\nNotShowIn=Hyprland;\n")
        with mock.patch.dict(os.environ, {"XDG_CURRENT_DESKTOP": "Hyprland"}):
            self.assertEqual(set(self.apps()), {"h"})

    def test_entries_whose_tryexec_is_missing_are_skipped(self):
        write_entry(self.system, "gone.desktop", "Name=Gone\nExec=gone\nTryExec=/nonexistent/gone\n")
        write_entry(self.system, "here.desktop", "Name=Here\nExec=sh\nTryExec=sh\n")
        self.assertEqual(set(self.apps()), {"sh"})

    def test_entries_lists_every_launchable_entry_with_its_file(self):
        write_entry(self.system, "b.desktop", "Name=Beta\nExec=beta\nGenericName=Web Browser\nKeywords=internet;www;\nCategories=Network;\n")
        write_entry(self.system, "b2.desktop", "Name=Beta (new window)\nExec=beta --new-window\n")
        entries = settings.desktop_entries([self.system])
        self.assertEqual([e.name for e in entries], ["Beta", "Beta (new window)"])
        self.assertEqual(entries[0].path, str(self.system / "applications" / "b.desktop"))
        self.assertEqual(entries[0].search, "Web Browser internet www Network beta")

    def test_desktop_ids_match_what_rofis_history_records(self):
        write_entry(self.system, "org.app.Thing.desktop", "Name=Thing\nExec=thing\n")
        write_entry(self.system, "kde/okular.desktop", "Name=Okular\nExec=okular\n")
        ids = {e.name: e.desktop_id for e in settings.desktop_entries([self.system])}
        self.assertEqual(ids, {"Thing": "org.app.Thing.desktop", "Okular": "kde-okular.desktop"})

    def test_localized_name_is_not_used_for_matching(self):
        write_entry(self.system, "a.desktop", "Name=Files\nName[pt_BR]=Arquivos\nExec=nautilus\n")
        self.assertEqual(self.apps()["nautilus"].name, "Files")


class ToggleTests(unittest.TestCase):
    def test_app_switch_in_list_mode_edits_distracting(self):
        cfg = Config(launch_mode="list")
        self.assertFalse(settings.app_asks(cfg, "steam"))
        settings.set_app_asks(cfg, "steam", True)
        self.assertEqual(cfg.distracting_targets, ["steam"])
        self.assertTrue(settings.app_asks(cfg, "steam"))
        settings.set_app_asks(cfg, "steam", True)  # idempotent
        settings.set_app_asks(cfg, "steam", False)
        self.assertEqual(cfg.distracting_targets, [])

    def test_app_switch_in_all_mode_edits_exempt(self):
        cfg = Config(launch_mode="all")
        self.assertTrue(settings.app_asks(cfg, "codium"))
        settings.set_app_asks(cfg, "codium", False)
        self.assertEqual(cfg.exempt_targets, ["codium"])
        settings.set_app_asks(cfg, "codium", True)
        self.assertEqual(cfg.exempt_targets, [])

    def test_site_list_follows_mode(self):
        cfg = Config(site_mode="list", distracting_sites=["youtube.com"], ignored_sites=["github.com"])
        self.assertEqual(settings.site_list(cfg), ["youtube.com"])
        cfg.site_mode = "all"
        self.assertEqual(settings.site_list(cfg), ["github.com"])

    def test_add_site_normalizes_and_dedupes(self):
        cfg = Config(site_mode="list", distracting_sites=["youtube.com"])
        self.assertEqual(settings.add_site(cfg, "https://www.Reddit.com/r/linux"), "reddit.com")
        self.assertIsNone(settings.add_site(cfg, "youtube.com"))  # already there
        self.assertIsNone(settings.add_site(cfg, "  "))
        self.assertEqual(cfg.distracting_sites, ["youtube.com", "reddit.com"])
        settings.remove_site(cfg, "youtube.com")
        self.assertEqual(cfg.distracting_sites, ["reddit.com"])


class ReloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_reload_op_rereads_the_config_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            old = os.environ.get("SOTOO_CONFIG")
            os.environ["SOTOO_CONFIG"] = str(path)
            try:
                broker = Broker(GateState(), FakePrompter(), Config())
                server = Server(broker, Path(d) / "s.sock")
                path.write_text('[launch]\ndistracting = ["steam"]\n[firefox]\ndistracting_sites = ["x.com"]\n')
                reply = await server.dispatch({"op": "reload"})
                self.assertTrue(reply["ok"])
                self.assertEqual(broker.config.distracting_targets, ["steam"])
                self.assertEqual(reply["config"]["distracting_sites"], ["x.com"])
            finally:
                if old is None:
                    os.environ.pop("SOTOO_CONFIG", None)
                else:
                    os.environ["SOTOO_CONFIG"] = old
            await asyncio.sleep(0)


if __name__ == "__main__":
    unittest.main()
