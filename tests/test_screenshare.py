"""Screen-share detection: Hyprland screencast events + PipeWire portal streams."""

import asyncio
import unittest

from sotoo.config import Config
from sotoo.screenshare import (
    HyprlandDetector,
    PipeWireDetector,
    build_detectors,
    is_portal_cast,
    parse_screencast_event,
)
from sotoo.state import GateState
from tests.helpers import FakeClock

# Nodes as recorded by pw-dump during a real Firefox share on the user's machine (2026-11-18).
CAMERA = {
    "id": 73,
    "type": "PipeWire:Interface:Node",
    "info": {"state": "suspended", "props": {"media.class": "Video/Source", "node.name": "v4l2_input.pci-0000_04_00.0-usb-0_8_1.0"}},
}
XDPH = {
    "id": 87,
    "type": "PipeWire:Interface:Node",
    "info": {"state": "running", "props": {"media.class": "Video/Source", "node.name": "xdg-desktop-portal-hyprland", "media.name": "xdph-streaming-317775"}},
}
FIREFOX_CONSUMER = {
    "id": 89,
    "type": "PipeWire:Interface:Node",
    "info": {"state": "running", "props": {"media.class": "Stream/Input/Video", "node.name": "firefox", "media.name": "webrtc-consume-stream"}},
}


class ParseTests(unittest.TestCase):
    def test_screencast_events(self):
        self.assertEqual(parse_screencast_event("screencast>>1,monitor"), (True, "monitor"))
        self.assertEqual(parse_screencast_event("screencast>>0,window"), (False, "window"))

    def test_ignores_v2_duplicates_and_other_events(self):
        self.assertIsNone(parse_screencast_event("screencastv2>>1,monitor,HDMI-A-1"))
        self.assertIsNone(parse_screencast_event("activewindow>>firefox,YouTube"))
        self.assertIsNone(parse_screencast_event("screencast>>garbage"))
        self.assertIsNone(parse_screencast_event(""))


class PortalCastTests(unittest.TestCase):
    def test_xdph_stream_means_sharing(self):
        self.assertTrue(is_portal_cast([CAMERA, XDPH, FIREFOX_CONSUMER]))

    def test_camera_alone_is_not_sharing(self):
        self.assertFalse(is_portal_cast([CAMERA]))
        self.assertFalse(is_portal_cast([CAMERA, FIREFOX_CONSUMER]))
        self.assertFalse(is_portal_cast([]))

    def test_tolerates_odd_objects(self):
        self.assertFalse(is_portal_cast([{"type": "PipeWire:Interface:Node"}, {"id": 1}, "x", None]))


class FakeHyprland:
    """Stands in for Hyprland's event socket: each connect() returns a fresh stream."""

    def __init__(self):
        self.readers: list[asyncio.StreamReader] = []
        self.connected = asyncio.Event()
        self.fail = False

    async def connect(self):
        if self.fail:
            raise ConnectionRefusedError("no hyprland")
        reader = asyncio.StreamReader()
        self.readers.append(reader)
        self.connected.set()
        return reader

    def send(self, line: str) -> None:
        self.readers[-1].feed_data((line + "\n").encode())

    def disconnect(self) -> None:
        self.connected.clear()
        self.readers[-1].feed_eof()


class HyprlandDetectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = FakeClock()
        self.state = GateState(clock=self.clock)
        self.hypr = FakeHyprland()
        cfg = Config(screencast_min_seconds=0.05, screencast_max_hours=4)
        self.det = HyprlandDetector(self.state, cfg, connect=self.hypr.connect, retry_seconds=0.01)
        self.task = asyncio.ensure_future(self.det.run())
        await asyncio.wait_for(self.hypr.connected.wait(), 1)

    async def asyncTearDown(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def test_screenshot_blip_is_not_sharing(self):
        self.hypr.send("screencast>>1,monitor")  # grim: on and off within milliseconds
        self.hypr.send("screencast>>0,monitor")
        await asyncio.sleep(0.15)
        self.assertFalse(self.state.sharing)

    async def test_lasting_screencast_is_sharing_until_it_stops(self):
        self.hypr.send("screencast>>1,monitor")
        await asyncio.sleep(0.02)
        self.assertFalse(self.state.sharing)  # not yet: could still be a screenshot
        await asyncio.sleep(0.1)
        self.assertEqual(self.state.sharing_sources(), ["hyprland"])
        self.hypr.send("screencast>>0,monitor")
        await asyncio.sleep(0.02)
        self.assertFalse(self.state.sharing)

    async def test_window_share_counts_too(self):
        self.hypr.send("screencast>>1,window")
        await asyncio.sleep(0.1)
        self.assertTrue(self.state.sharing)

    async def test_lost_socket_fails_safe_and_reconnects(self):
        self.hypr.send("screencast>>1,monitor")
        await asyncio.sleep(0.1)
        self.assertTrue(self.state.sharing)
        self.hypr.disconnect()  # Hyprland restarted / socket died: we'd miss the ">>0"
        await asyncio.sleep(0.05)
        self.assertFalse(self.state.sharing)
        await asyncio.wait_for(self.hypr.connected.wait(), 1)  # reconnected
        self.assertGreaterEqual(len(self.hypr.readers), 2)

    async def test_missed_end_event_expires(self):
        self.hypr.send("screencast>>1,monitor")
        await asyncio.sleep(0.1)
        self.assertTrue(self.state.sharing)
        self.clock.advance(4 * 3600 + 1)  # ">>0" never came
        self.assertFalse(self.state.sharing)

    async def test_keeps_retrying_while_hyprland_is_down(self):
        self.hypr.disconnect()
        self.hypr.fail = True
        await asyncio.sleep(0.05)
        self.hypr.fail = False
        await asyncio.wait_for(self.hypr.connected.wait(), 1)


class PipeWireDetectorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.state = GateState()
        self.nodes: list = [CAMERA]
        self.dumps = 0

    async def dump(self):
        self.dumps += 1
        if isinstance(self.nodes, Exception):
            raise self.nodes
        return self.nodes

    async def start(self):
        det = PipeWireDetector(self.state, Config(pipewire_poll_seconds=0.01), dump=self.dump)
        self.task = asyncio.ensure_future(det.run())
        self.addAsyncCleanup(self._stop)

    async def _stop(self):
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    async def test_follows_the_portal_stream(self):
        await self.start()
        await asyncio.sleep(0.03)
        self.assertFalse(self.state.sharing)
        self.nodes = [CAMERA, XDPH, FIREFOX_CONSUMER]
        await asyncio.sleep(0.03)
        self.assertEqual(self.state.sharing_sources(), ["pipewire"])
        self.nodes = [CAMERA]
        await asyncio.sleep(0.03)
        self.assertFalse(self.state.sharing)

    async def test_detects_a_share_already_running_at_startup(self):
        # Daemon restarted mid-share: Hyprland's ">>1" is long gone, PipeWire still knows.
        self.nodes = [XDPH]
        await self.start()
        await asyncio.sleep(0.03)
        self.assertTrue(self.state.sharing)

    async def test_broken_pw_dump_fails_safe_and_keeps_polling(self):
        self.nodes = [XDPH]
        await self.start()
        await asyncio.sleep(0.03)
        self.assertTrue(self.state.sharing)
        self.nodes = OSError("pipewire gone")
        before = self.dumps
        await asyncio.sleep(0.05)
        self.assertFalse(self.state.sharing)
        self.assertGreater(self.dumps, before + 1)


class BuildTests(unittest.TestCase):
    def test_builds_both_detectors(self):
        kinds = {type(d) for d in build_detectors(GateState(), Config())}
        self.assertEqual(kinds, {HyprlandDetector, PipeWireDetector})


if __name__ == "__main__":
    unittest.main()
