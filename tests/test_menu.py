"""`sotoo menu`: the Rofi app list that asks before launching (Rofi 2.1 ignores -run-command in drun)."""

import io
import tempfile
import unittest
from pathlib import Path

from sotoo import client, menu
from sotoo.settings import App

FIREFOX = App("Firefox", "firefox", "firefox", path="/usr/share/applications/firefox.desktop", search="Web Browser", desktop_id="firefox.desktop")
SOBER = App("Sober", "org.vinegarhq.Sober", "org.vinegarhq.Sober", path="/x/org.vinegarhq.Sober.desktop", desktop_id="org.vinegarhq.Sober.desktop")
ZED = App("Zed", "zeditor", "zed", path="/x/dev.zed.Zed.desktop", desktop_id="dev.zed.Zed.desktop")


class LinesTests(unittest.TestCase):
    def test_each_app_is_a_row_with_icon_and_hidden_search_terms(self):
        self.assertEqual(
            menu.rofi_rows([FIREFOX, SOBER]),
            "Firefox\0icon\x1ffirefox\x1fmeta\x1fWeb Browser\n"
            "Sober\0icon\x1forg.vinegarhq.Sober\x1fmeta\x1f\n",
        )

    def test_control_characters_in_names_cannot_break_rows(self):
        app = App("Bad\nName\x1f", "bad", "", path="/b.desktop", search="a\nb")
        self.assertEqual(menu.rofi_rows([app]), "Bad Name \0icon\x1f\x1fmeta\x1fa b\n")

    def test_rofi_settings_come_from_its_dumped_config(self):
        cache = Path("/home/u/.cache")
        dump = 'configuration {\n/*\tdisplay-run: "x";*/\n\tdisplay-drun: "APPS";\n/*\tmax-history-size: 25;*/\n}\n'
        self.assertEqual(menu.rofi_settings(dump, cache), menu.RofiSettings("APPS", cache / "rofi3.druncache", 25))
        dump = '\tmax-history-size: 10;\n\tcache-dir: "/tmp/rc";\n'
        self.assertEqual(menu.rofi_settings(dump, cache), menu.RofiSettings("drun", Path("/tmp/rc/rofi3.druncache"), 10))
        self.assertIsNone(menu.rofi_settings("\tdisable-history: true;\n", cache).history_path)


# drun ordered apps by launch count, kept in Rofi's own history file; the user wanted that
# back (2026-11-21), so sotoo menu reads and updates the same file.
class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "rofi3.druncache"

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_rofis_format_and_skips_junk(self):
        self.path.write_text("1343 firefox.desktop\n448 org.vinegarhq.Sober.desktop\nnonsense\n\n0 code.desktop\n")
        self.assertEqual(
            menu.read_history(self.path),
            {"firefox.desktop": 1343, "org.vinegarhq.Sober.desktop": 448, "code.desktop": 0},
        )
        self.assertEqual(menu.read_history(Path(self.tmp.name) / "missing"), {})
        self.assertEqual(menu.read_history(None), {})

    def test_most_launched_first_then_by_name(self):
        apps = [FIREFOX, SOBER, ZED]
        self.assertEqual(menu.by_history(apps, {"dev.zed.Zed.desktop": 59, "firefox.desktop": 1343}), [FIREFOX, ZED, SOBER])
        self.assertEqual(menu.by_history(apps, {}), apps)

    def test_launch_adds_one_and_keeps_the_file_sorted_and_capped(self):
        self.path.write_text("5 a.desktop\n3 b.desktop\n1 c.desktop\n")
        menu.record_launch(self.path, "b.desktop", 3)
        menu.record_launch(self.path, "b.desktop", 3)
        self.assertEqual(self.path.read_text(), "5 b.desktop\n5 a.desktop\n1 c.desktop\n")
        menu.record_launch(self.path, "new.desktop", 3)
        self.assertEqual(menu.read_history(self.path), {"b.desktop": 5, "a.desktop": 5, "new.desktop": 1})

    def test_first_launch_creates_the_file(self):
        path = Path(self.tmp.name) / "sub" / "rofi3.druncache"
        menu.record_launch(path, "a.desktop", 25)
        self.assertEqual(path.read_text(), "1 a.desktop\n")

    def test_unwritable_history_never_stops_a_launch(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("")
        menu.record_launch(blocker / "rofi3.druncache", "a.desktop", 25)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.asked = []
        self.opened = []
        self.reply = {"decision": "proceed"}

    def ask(self, source, target):
        self.asked.append((source, target))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def run_menu(self, choice, opened_ok=True):
        self.recorded = []
        return menu.run(
            [FIREFOX, SOBER],
            choose=lambda rows: choice,
            ask=self.ask,
            open_app=lambda path: self.opened.append(path) or (0 if opened_ok else 127),
            record=self.recorded.append,
            stderr=io.StringIO(),
        )

    def test_a_launch_is_counted_for_the_ordering(self):
        self.run_menu(1)
        self.assertEqual(self.recorded, ["org.vinegarhq.Sober.desktop"])

    def test_cancel_escape_or_a_failed_open_is_not_counted(self):
        self.reply = {"decision": "cancel"}
        self.run_menu(0)
        self.assertEqual(self.recorded, [])
        self.reply = {"decision": "proceed"}
        self.run_menu(None)
        self.assertEqual(self.recorded, [])
        self.run_menu(0, opened_ok=False)
        self.assertEqual(self.recorded, [])

    # Regression: Rofi 2.1 launches drun entries through GLib and ignores -run-command,
    # so apps on the list opened without asking.
    def test_asks_like_a_rofi_launch_then_opens_the_entry(self):
        self.assertEqual(self.run_menu(1), 0)
        self.assertEqual(self.asked, [("rofi", "org.vinegarhq.Sober")])
        self.assertEqual(self.opened, [SOBER.path])

    def test_cancel_opens_nothing(self):
        self.reply = {"decision": "cancel"}
        self.assertEqual(self.run_menu(0), 0)
        self.assertEqual(self.opened, [])

    def test_daemon_down_opens_anyway(self):
        self.reply = client.Unavailable("no socket")
        self.assertEqual(self.run_menu(0), 0)
        self.assertEqual(self.opened, [FIREFOX.path])

    # Exit 0 on Escape: the Hyprland bind falls back to plain Rofi on a non-zero exit.
    def test_escape_asks_nothing_and_exits_cleanly(self):
        self.assertEqual(self.run_menu(None), 0)
        self.assertEqual((self.asked, self.opened), ([], []))

    def test_rofi_runs_as_dmenu_returning_an_index(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw["input"]))

            class R:
                returncode = 0
                stdout = "1\n"

            return R()

        self.assertEqual(menu.choose_with_rofi("rows\n", "APPS", run=fake_run), 1)
        argv, rows = calls[0]
        self.assertEqual(argv[:2], ["rofi", "-dmenu"])
        self.assertIn("-no-custom", argv)
        self.assertEqual(argv[argv.index("-format") + 1], "i")
        self.assertEqual(argv[argv.index("-p") + 1], "APPS")
        self.assertEqual(rows, "rows\n")

    # Regression: typing "sober" didn't find Sober; dmenu matches case-sensitively
    # unless it gets -i, unlike drun.
    def test_matching_ignores_case_like_drun(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)

            class R:
                returncode = 1
                stdout = ""

            return R()

        menu.choose_with_rofi("", "APPS", run=fake_run)
        self.assertIn("-i", calls[0])

    def test_rofi_escape_or_garbage_is_no_choice(self):
        for code, out in ((1, ""), (0, ""), (0, "x\n"), (0, "-1\n")):
            def fake_run(argv, code=code, out=out, **kw):
                class R:
                    returncode = code
                    stdout = out
                return R()
            self.assertIsNone(menu.choose_with_rofi("", "APPS", run=fake_run))


if __name__ == "__main__":
    unittest.main()
