"""Unix-socket IPC server (asyncio). One JSON request + one JSON response per connection."""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import socket
from pathlib import Path

from . import __version__
from . import config as config_mod
from .broker import Broker
from .protocol import MAX_LINE, ProtocolError, decode, encode

log = logging.getLogger(__name__)


class AlreadyRunning(RuntimeError):
    pass


def claim_socket_path(path: Path) -> None:
    """Remove a stale socket file, or raise AlreadyRunning if a live daemon owns it."""
    if not path.exists():
        return
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(0.5)
    try:
        probe.connect(str(path))
    except OSError as exc:
        if exc.errno in (errno.ECONNREFUSED, errno.ENOENT, errno.ENOTSOCK):
            log.info("removing stale socket %s", path)
            path.unlink(missing_ok=True)
            return
        raise
    else:
        raise AlreadyRunning(f"another sotoo daemon is listening on {path}")
    finally:
        probe.close()


class Server:
    def __init__(self, broker: Broker, path: Path):
        self.broker = broker
        self.path = path
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> None:
        claim_socket_path(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        old_umask = os.umask(0o177)  # socket is 0600: only this user may talk to us
        try:
            self._server = await asyncio.start_unix_server(self._handle, path=str(self.path), limit=MAX_LINE)
        finally:
            os.umask(old_umask)
        log.info("listening on %s", self.path)

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()
        self.path.unlink(missing_ok=True)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=5)
                response = await self.dispatch(decode(line))
            except (ProtocolError, ValueError) as exc:
                response = {"ok": False, "error": str(exc)}
            except asyncio.TimeoutError:
                response = {"ok": False, "error": "request timed out"}
            writer.write(encode(response))
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError):
            pass  # client went away (e.g. rofi wrapper killed); nothing to answer
        except Exception:
            log.exception("error handling request")
        finally:
            writer.close()

    async def dispatch(self, msg: dict) -> dict:
        op = msg.get("op")
        state = self.broker.state
        if op == "ping":
            return {"ok": True, "version": __version__}
        if op == "intent":
            return await self.broker.handle_intent(msg)
        if op == "status":
            pass
        elif op == "pause":
            minutes = msg.get("minutes")
            if minutes is not None and (not isinstance(minutes, (int, float)) or minutes <= 0):
                raise ProtocolError("minutes must be a positive number")
            if minutes is None:
                state.set_enabled(False)  # indefinite pause == disabled until resume
            else:
                state.pause(minutes)
        elif op == "resume":
            state.resume()
        elif op == "enable":
            state.set_enabled(True)
        elif op == "disable":
            state.set_enabled(False)
        elif op == "sharing":
            state.set_sharing("manual", bool(msg.get("active")))
        elif op == "config":
            return {"ok": True, "config": self.broker.config.to_public()}
        elif op == "reload":
            # Prompt, launch and Firefox settings apply from the next request on;
            # screen-share settings need a daemon restart.
            self.broker.config = config_mod.load()
            return {"ok": True, "config": self.broker.config.to_public()}
        else:
            raise ProtocolError(f"unknown op {op!r}")
        return {"ok": True, **state.snapshot()}
