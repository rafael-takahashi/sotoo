"""`sotoo menu`: the Rofi app list that asks before launching (Rofi 2.1 ignores -run-command in drun)."""

import io
import unittest

from sotoo import client, menu
from sotoo.settings import App

FIREFOX = App("Firefox", "firefox", "firefox", path="/usr/share/applications/firefox.desktop", search="Web Browser")
SOBER = App("Sober", "org.vinegarhq.Sober", "org.vinegarhq.Sober", path="/x/org.vinegarhq.Sober.desktop")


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

    def test_prompt_label_comes_from_rofis_drun_label(self):
        dump = 'configuration {\n/*\tdisplay-run: "x";*/\n\tdisplay-drun: "APPS";\n}\n'
        self.assertEqual(menu.drun_label(dump), "APPS")
        self.assertEqual(menu.drun_label('/*\tdisplay-drun: "x";*/\n'), "drun")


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

    def run_menu(self, choice):
        return menu.run(
            [FIREFOX, SOBER],
            choose=lambda rows: choice,
            ask=self.ask,
            open_app=lambda path: self.opened.append(path) or 0,
            stderr=io.StringIO(),
        )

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
