"""`.github/extension-status.sh`: should a release tag sign the Firefox extension?"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / ".github" / "extension-status.sh"


class ExtensionStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)
        self.env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
        }
        self.git("init", "-q", "-b", "main")
        self.write_extension("0.1.0", "// v1")
        self.write("sotoo/daemon.py", "# daemon v1\n")
        self.commit_and_tag("v0.1.0")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def write_extension(self, version, code):
        self.write("firefox/extension/manifest.json", json.dumps({"version": version}))
        self.write("firefox/extension/background.js", code)

    def commit_and_tag(self, tag):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", f"release {tag}")
        self.git("tag", tag)

    def status(self, tag):
        return subprocess.run(["bash", str(SCRIPT), tag], cwd=self.repo, env=self.env, capture_output=True, text=True)

    def test_first_release_signs(self):
        r = self.status("v0.1.0")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "sign"), r.stderr)

    def test_daemon_only_release_skips_signing(self):
        self.write("sotoo/daemon.py", "# daemon v2\n")
        self.commit_and_tag("v0.2.0")
        r = self.status("v0.2.0")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "skip"), r.stderr)

    def test_changed_and_bumped_extension_signs(self):
        self.write_extension("0.1.1", "// v2")
        self.commit_and_tag("v0.2.0")
        r = self.status("v0.2.0")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "sign"), r.stderr)

    def test_changed_extension_without_bump_fails(self):
        # AMO would refuse to sign the same version again: fail early with a clear message.
        self.write_extension("0.1.0", "// v2")
        self.commit_and_tag("v0.2.0")
        r = self.status("v0.2.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("bump", r.stderr)

    def test_compares_with_the_previous_tag_not_the_first(self):
        self.write_extension("0.1.1", "// v2")
        self.commit_and_tag("v0.2.0")
        self.write("sotoo/daemon.py", "# daemon v3\n")
        self.commit_and_tag("v0.3.0")
        r = self.status("v0.3.0")
        self.assertEqual(r.stdout.strip(), "skip", r.stderr)


if __name__ == "__main__":
    unittest.main()
