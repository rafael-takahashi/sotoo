import asyncio
import io
import json
import os
import struct
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

from sotoo import client
from sotoo.broker import NEWTAB_KEY, Broker, PromptResult
from sotoo.config import Config
from sotoo.nmhost import HostError, handle, read_message, serve
from sotoo.state import GateState
from sotoo.store import Store
from tests.helpers import FakePrompter

ROOT = Path(__file__).resolve().parent.parent


def frame(obj) -> bytes:
    data = json.dumps(obj).encode()
    return struct.pack("=I", len(data)) + data


def unframe_all(raw: bytes) -> list[dict]:
    out, buf = [], io.BytesIO(raw)
    while (m := read_message(buf)) is not None:
        out.append(m)
    return out


class HandleTests(unittest.TestCase):
    def test_forces_source_and_prefixes_key(self):
        seen = {}

        def fake(msg, timeout):
            seen.update(msg, timeout=timeout)
            return {"ok": True, "decision": "proceed"}

        r = handle({"id": 7, "op": "intent", "target": "youtube.com", "key": "site:youtube.com", "source": "rofi"}, fake)
        self.assertEqual(r["id"], 7)
        self.assertEqual(seen["source"], "firefox")  # extension can't impersonate others
        self.assertEqual(seen["key"], "firefox:site:youtube.com")
        self.assertGreater(seen["timeout"], 60)

    def test_disallowed_ops(self):
        for op in ("pause", "disable", "resume", "sharing", None):
            r = handle({"id": 1, "op": op}, lambda *a, **k: self.fail("must not forward"))
            self.assertFalse(r["ok"])

    def test_unavailable_daemon(self):
        def down(msg, timeout):
            raise client.Unavailable("no socket")

        r = handle({"id": 3, "op": "intent", "target": "x"}, down)
        self.assertEqual((r["id"], r["ok"], r["unavailable"]), (3, False, True))


class FramingTests(unittest.TestCase):
    def test_rejects_oversized_and_truncated(self):
        with self.assertRaises(HostError):
            read_message(io.BytesIO(struct.pack("=I", 10_000_000)))
        with self.assertRaises(HostError):
            read_message(io.BytesIO(struct.pack("=I", 50) + b"{}"))
        self.assertIsNone(read_message(io.BytesIO(b"")))

    def test_concurrent_requests_answer_out_of_order(self):
        release = threading.Event()

        def fake(msg, timeout):
            if msg["op"] == "intent":
                release.wait(2)  # slow: user thinking
                return {"ok": True, "decision": "cancel"}
            return {"ok": True, "version": "x"}

        stdin = io.BytesIO(frame({"id": 1, "op": "intent", "target": "a"}) + frame({"id": 2, "op": "ping"}))
        stdout = io.BytesIO()
        t = threading.Thread(target=serve, args=(stdin, stdout, fake))
        t.start()
        deadline = time.time() + 2
        while not stdout.getvalue() and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual([m["id"] for m in unframe_all(stdout.getvalue())], [2])  # ping not stuck behind prompt
        release.set()
        t.join(2)
        time.sleep(0.05)
        self.assertEqual(sorted(m["id"] for m in unframe_all(stdout.getvalue())), [1, 2])

    def test_real_process_without_daemon_fails_open(self):
        env = dict(os.environ, SOTOO_SOCKET="/nonexistent/sotoo.sock")
        out = subprocess.run(
            [sys.executable, str(ROOT / "bin" / "sotoo-nmhost")],
            input=frame({"id": 9, "op": "intent", "target": "youtube.com"}),
            capture_output=True,
            env=env,
            timeout=10,
        ).stdout
        (reply,) = unframe_all(out)
        self.assertEqual((reply["id"], reply["unavailable"]), (9, True))


class CarryOverTests(unittest.IsolatedAsyncioTestCase):
    async def test_browser_launch_covers_first_new_tab_only(self):
        prompter = FakePrompter()
        broker = Broker(GateState(), Store(":memory:"), prompter, Config(distracting_targets=["firefox"]))

        t = asyncio.ensure_future(broker.handle_intent({"source": "rofi", "target": "firefox"}))
        await prompter.shown.wait()
        prompter.answer(PromptResult("proceed", intention="read pg docs", budget_minutes=30))
        await t

        r = await broker.handle_intent({"source": "firefox", "target": "new tab", "key": NEWTAB_KEY})
        self.assertEqual((r["decision"], r["reason"], r["intention"]), ("proceed", "carried", "read pg docs"))
        self.assertEqual(len(prompter.asked), 1)

        t2 = asyncio.ensure_future(broker.handle_intent({"source": "firefox", "target": "new tab", "key": NEWTAB_KEY}))
        await asyncio.wait_for(prompter.shown.wait(), 1)  # second new tab prompts normally
        prompter.answer(PromptResult("cancel"))
        self.assertEqual((await t2)["decision"], "cancel")

    async def test_cancelled_launch_does_not_carry(self):
        prompter = FakePrompter()
        broker = Broker(GateState(), Store(":memory:"), prompter, Config(distracting_targets=["firefox"]))
        t = asyncio.ensure_future(broker.handle_intent({"source": "rofi", "target": "firefox"}))
        await prompter.shown.wait()
        prompter.answer(PromptResult("cancel"))
        await t
        t2 = asyncio.ensure_future(broker.handle_intent({"source": "firefox", "target": "new tab", "key": NEWTAB_KEY}))
        await asyncio.wait_for(prompter.shown.wait(), 1)
        prompter.answer(PromptResult("proceed", intention="x"))
        await t2


class ManifestTests(unittest.TestCase):
    def test_manifest_points_at_executable_host(self):
        from sotoo import firefox_host

        m = firefox_host.manifest()
        self.assertEqual(m["name"], "sotoo")
        self.assertEqual(m["type"], "stdio")
        self.assertTrue(os.access(m["path"], os.X_OK))
        ext = json.loads((ROOT / "firefox" / "extension" / "manifest.json").read_text())
        self.assertEqual(m["allowed_extensions"], [ext["browser_specific_settings"]["gecko"]["id"]])


if __name__ == "__main__":
    unittest.main()
