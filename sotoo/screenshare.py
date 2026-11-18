"""Screen-share detection. While the screen is shared, prompts are skipped, an open
prompt closes, and budget reminders are held.

Two independent signals; sharing is on while either says so (GateState sources):

* Hyprland's event socket (.socket2.sock) sends `screencast>>1,<monitor|window>` when a
  screencopy client starts and `screencast>>0,...` when it stops: once each, not per
  frame. It covers every capture tool (portal or wf-recorder/OBS-wlrobs alike), but a
  one-shot screenshot (grim) fires it too, so it only counts after
  `screencast_min_seconds`. The event names no client, so a missed `>>0` (socket lost,
  daemon restarted) can't be recovered: the state expires after `screencast_max_hours`.
* PipeWire: xdg-desktop-portal-hyprland exposes each portal cast as a Video/Source node
  (`node.name = xdg-desktop-portal-hyprland`, `media.name = xdph-streaming-<n>`).
  Polled with pw-dump, so it reflects what is running right now, including a share
  that started before the daemon did. Portal casts only.

Verified 2026-11-18 with a Firefox WebRTC screen share: Hyprland >>1 30 ms after the
portal's Start and >>0 0.5 s after Session.Close; the xdph node appeared/disappeared
with them. Every failure turns its source *off*, so prompts come back rather than
staying disabled.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Awaitable, Callable

from .config import Config
from .state import GateState

log = logging.getLogger(__name__)

XDPH_NODE_NAME = "xdg-desktop-portal-hyprland"
XDPH_MEDIA_PREFIX = "xdph-streaming"


def parse_screencast_event(line: str) -> tuple[bool, str] | None:
    """`screencast>>1,monitor` -> (True, "monitor"). Anything else -> None.

    `screencastv2>>` repeats the same transition with the output name; ignored so each
    transition is handled once.
    """
    if not line.startswith("screencast>>"):
        return None
    state, _, owner = line[len("screencast>>") :].partition(",")
    if state not in ("0", "1"):
        return None
    return state == "1", owner


def is_portal_cast(nodes) -> bool:
    """True if pw-dump output contains a portal (xdph) screen-cast stream."""
    for obj in nodes or ():
        if not isinstance(obj, dict):
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("media.class") != "Video/Source":
            continue
        if props.get("node.name") == XDPH_NODE_NAME or str(props.get("media.name", "")).startswith(XDPH_MEDIA_PREFIX):
            return True
    return False


def hyprland_event_socket() -> Path:
    """The current Hyprland instance's event socket. Falls back to the newest instance if
    the signature in our environment is stale (Hyprland restarted under us)."""
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}") / "hypr"
    sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if sig and (runtime / sig / ".socket2.sock").exists():
        return runtime / sig / ".socket2.sock"
    candidates = sorted(runtime.glob("*/.socket2.sock"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"no Hyprland event socket under {runtime}")
    return candidates[0]


class HyprlandDetector:
    SOURCE = "hyprland"

    def __init__(
        self,
        state: GateState,
        config: Config,
        connect: Callable[[], Awaitable[asyncio.StreamReader]] | None = None,
        retry_seconds: float = 1.0,
        max_retry_seconds: float = 30.0,
    ):
        self.state = state
        self.min_seconds = config.screencast_min_seconds
        self.ttl = config.screencast_max_hours * 3600
        self._connect = connect or self._connect_socket
        self.retry = retry_seconds
        self.max_retry = max_retry_seconds
        self._pending: asyncio.TimerHandle | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def _connect_socket(self) -> asyncio.StreamReader:
        reader, self._writer = await asyncio.open_unix_connection(str(hyprland_event_socket()))
        return reader

    async def run(self) -> None:
        delay = self.retry
        warned = False
        while True:
            try:
                reader = await self._connect()
            except OSError as exc:
                if not warned:
                    log.warning("Hyprland event socket unavailable (%s); retrying", exc)
                    warned = True
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.max_retry)
                continue
            log.info("watching Hyprland screencast events")
            delay, warned = self.retry, False
            try:
                await self._read(reader)
            finally:
                self._off()  # can't trust our state without the socket
                if self._writer is not None:
                    self._writer.close()
                    self._writer = None
            await asyncio.sleep(self.retry)

    async def _read(self, reader: asyncio.StreamReader) -> None:
        while True:
            try:
                line = await reader.readline()
            except (ConnectionError, ValueError):  # ValueError: line over the buffer limit
                return
            if not line:
                log.info("Hyprland event socket closed")
                return
            event = parse_screencast_event(line.decode(errors="replace").strip())
            if event is None:
                continue
            active, owner = event
            if active:
                if self._pending is None and self.SOURCE not in self.state.sharing_sources():
                    loop = asyncio.get_running_loop()
                    self._pending = loop.call_later(self.min_seconds, self._on, owner)
            else:
                self._off()

    def _on(self, owner: str) -> None:
        self._pending = None
        log.info("screen sharing started (Hyprland screencast, %s)", owner or "?")
        self.state.set_sharing(self.SOURCE, True, ttl=self.ttl)

    def _off(self) -> None:
        if self._pending is not None:
            self._pending.cancel()  # ended before min_seconds: a screenshot
            self._pending = None
        if self.SOURCE in self.state.sharing_sources():
            log.info("screen sharing ended (Hyprland screencast)")
        self.state.set_sharing(self.SOURCE, False)


async def pw_dump(timeout: float = 5.0) -> list:
    proc = await asyncio.create_subprocess_exec(
        "pw-dump", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise OSError(f"pw-dump exited with {proc.returncode}")
    return json.loads(out or b"[]")


class PipeWireDetector:
    SOURCE = "pipewire"

    def __init__(self, state: GateState, config: Config, dump: Callable[[], Awaitable[list]] = pw_dump):
        self.state = state
        self.poll = config.pipewire_poll_seconds
        self.dump = dump

    async def run(self) -> None:
        failing = False
        while True:
            try:
                active = is_portal_cast(await self.dump())
                if failing:
                    log.info("PipeWire readable again")
                failing = False
            except (OSError, ValueError, asyncio.TimeoutError) as exc:
                if not failing:
                    log.warning("can't read PipeWire (%s); treating as not sharing", exc)
                failing = True
                active = False
            was = self.SOURCE in self.state.sharing_sources()
            if active != was:
                log.info("screen sharing %s (PipeWire portal stream)", "started" if active else "ended")
            self.state.set_sharing(self.SOURCE, active)
            await asyncio.sleep(self.poll)


def build_detectors(state: GateState, config: Config) -> list:
    return [HyprlandDetector(state, config), PipeWireDetector(state, config)]
