"""Real Unix-socket tests: server + blocking client, stale sockets, crashes."""

import asyncio
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from sotoo import client
from sotoo.broker import Broker, PromptResult
from sotoo.config import Config
from sotoo.server import AlreadyRunning, Server, claim_socket_path
from sotoo.state import GateState
from sotoo.store import Store
from tests.helpers import FakePrompter


class IpcTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "s.sock"
        self.prompter = FakePrompter()
        self.state = GateState()
        self.broker = Broker(self.state, Store(":memory:"), self.prompter, Config(launch_mode="all"))
        self.server = Server(self.broker, self.path)
        await self.server.start()

    async def asyncTearDown(self):
        await self.server.stop()
        self.tmp.cleanup()

    def call(self, msg, **kw):
        return asyncio.to_thread(client.request, msg, path=self.path, **kw)

    async def test_ping_status_and_socket_permissions(self):
        self.assertTrue((await self.call({"op": "ping"}))["ok"])
        self.assertIsNone((await self.call({"op": "status"}))["bypass_reason"])
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    async def test_intent_roundtrip_cancel(self):
        fut = asyncio.ensure_future(asyncio.to_thread(client.ask_intent, "rofi", "steam", path=self.path))
        await asyncio.wait_for(self.prompter.shown.wait(), 2)
        self.prompter.answer(PromptResult("cancel", reason="user"))
        self.assertEqual((await fut)["decision"], "cancel")

    async def test_pause_resume_sharing_ops(self):
        r = await self.call({"op": "pause", "minutes": 5})
        self.assertEqual(r["bypass_reason"], "paused")
        r = await self.call({"op": "sharing", "active": True})
        self.assertEqual(r["bypass_reason"], "screenshare")
        r = await self.call({"op": "resume"})
        self.assertIsNone(r["bypass_reason"])
        r = await self.call({"op": "pause"})
        self.assertEqual(r["bypass_reason"], "disabled")

    async def test_bad_requests_are_errors_not_crashes(self):
        for msg in ({"op": "nope"}, {"op": "pause", "minutes": -1}, {"op": "pause", "minutes": "x"}):
            with self.assertRaises(client.Unavailable):
                await self.call(msg)
        # raw garbage
        def garbage():
            s = socket.socket(socket.AF_UNIX)
            s.connect(str(self.path))
            s.sendall(b"not json\n")
            data = s.recv(1000)
            s.close()
            return data

        self.assertIn(b'"ok":false', await asyncio.to_thread(garbage))
        self.assertTrue((await self.call({"op": "ping"}))["ok"])  # still alive

    async def test_second_daemon_refused(self):
        with self.assertRaises(AlreadyRunning):
            claim_socket_path(self.path)


class FailureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "s.sock"

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_daemon(self):
        with self.assertRaises(client.Unavailable):
            client.request({"op": "ping"}, path=self.path)

    def test_stale_socket_file(self):
        s = socket.socket(socket.AF_UNIX)
        s.bind(str(self.path))
        s.close()  # file remains, nobody listening -> ECONNREFUSED
        with self.assertRaises(client.Unavailable):
            client.request({"op": "ping"}, path=self.path)
        claim_socket_path(self.path)  # daemon startup cleans it up
        self.assertFalse(self.path.exists())

    def _fake_server(self, behaviour):
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(str(self.path))
        srv.listen(1)

        def run():
            conn, _ = srv.accept()
            conn.recv(1000)
            behaviour(conn)
            conn.close()
            srv.close()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def test_daemon_dies_mid_request(self):
        self._fake_server(lambda conn: None)  # read request, close without answering
        with self.assertRaises(client.Unavailable):
            client.ask_intent("rofi", "x", path=self.path)

    def test_daemon_hangs(self):
        import time

        self._fake_server(lambda conn: time.sleep(1))
        with self.assertRaises(client.Unavailable):
            client.request({"op": "ping"}, path=self.path, timeout=0.2)

    def test_garbage_response(self):
        self._fake_server(lambda conn: conn.sendall(b"}{\n"))
        with self.assertRaises(client.Unavailable):
            client.request({"op": "ping"}, path=self.path)


if __name__ == "__main__":
    unittest.main()
