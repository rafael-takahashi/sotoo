import io
import unittest

from sotoo import client
from sotoo.launcher import launch, target_name


class Recorder:
    def __init__(self, decision=None, exc=None):
        self.decision, self.exc = decision, exc
        self.asked = []
        self.execed = None

    def ask(self, source, target):
        self.asked.append((source, target))
        if self.exc:
            raise self.exc
        return {"ok": True, "decision": self.decision}

    def execvp(self, file, argv):
        self.execed = (file, list(argv))


class LauncherTests(unittest.TestCase):
    ARGV = ["firefox", "--new-window", "https://example.org/a b"]

    def run_launch(self, rec, argv=None):
        err = io.StringIO()
        code = launch(argv or self.ARGV, ask=rec.ask, execvp=rec.execvp, stderr=err)
        return code, err.getvalue()

    def test_cancel_prevents_launch(self):
        rec = Recorder("cancel")
        code, _ = self.run_launch(rec)
        self.assertEqual(code, 1)
        self.assertIsNone(rec.execed)

    def test_proceed_execs_exact_argv(self):
        rec = Recorder("proceed")
        code, _ = self.run_launch(rec)
        self.assertEqual(code, 0)
        self.assertEqual(rec.execed, ("firefox", self.ARGV))
        self.assertEqual(rec.asked, [("rofi", "firefox")])

    def test_bypass_launches(self):
        rec = Recorder("bypass")
        self.run_launch(rec)
        self.assertEqual(rec.execed, ("firefox", self.ARGV))

    def test_daemon_unavailable_fails_open(self):
        rec = Recorder(exc=client.Unavailable("no socket"))
        code, err = self.run_launch(rec)
        self.assertEqual(rec.execed, ("firefox", self.ARGV))
        self.assertIn("launching anyway", err)

    def test_missing_command(self):
        rec = Recorder("proceed")
        err = io.StringIO()
        self.assertEqual(launch([], ask=rec.ask, execvp=rec.execvp, stderr=err), 2)

    def test_exec_failure_reports(self):
        def bad_exec(file, argv):
            raise FileNotFoundError(2, "No such file")

        err = io.StringIO()
        code = launch(["nonexistent"], ask=Recorder("proceed").ask, execvp=bad_exec, stderr=err)
        self.assertEqual(code, 127)

    def test_target_names(self):
        self.assertEqual(target_name(["/usr/bin/firefox", "%u"]), "firefox")
        self.assertEqual(target_name(["ghostty", "-e", "htop"]), "htop")
        self.assertEqual(target_name(["env", "GDK_BACKEND=x11", "steam"]), "steam")
        self.assertEqual(
            target_name(["flatpak", "run", "--branch=stable", "--command=spotify", "com.spotify.Client"]),
            "com.spotify.Client",
        )

    def test_flatpak_app_with_double_dash_is_named_by_app_id(self):
        # Regression: Sober's Flatpak entry ends in "org.vinegarhq.Sober -- @@u %u @@";
        # "--" was taken as a terminal's "command follows", so the prompt said "@@u".
        argv = [
            "/usr/bin/flatpak", "run", "--branch=stable", "--arch=x86_64", "--command=sober",
            "--file-forwarding", "org.vinegarhq.Sober", "--", "@@u", "@@",
        ]  # as rofi passes it (%u stripped)
        self.assertEqual(target_name(argv), "org.vinegarhq.Sober")

    def test_flatpak_file_forwarding_placeholders_are_never_the_name(self):
        argv = ["/usr/bin/flatpak", "run", "--file-forwarding", "com.usebottles.bottles", "@@u", "@@"]
        self.assertEqual(target_name(argv), "com.usebottles.bottles")


if __name__ == "__main__":
    unittest.main()
