"""Blocking client used by integrations. Raises Unavailable on any daemon problem."""

from __future__ import annotations

import socket
from pathlib import Path

from . import paths
from .protocol import MAX_LINE, ProtocolError, decode, encode

CONNECT_TIMEOUT = 0.3


class Unavailable(Exception):
    """Daemon not running, not answering, or died mid-request. Callers should fail open."""


def request(
    msg: dict,
    *,
    path: Path | None = None,
    connect_timeout: float = CONNECT_TIMEOUT,
    timeout: float | None = 5.0,
) -> dict:
    path = path or paths.socket_path()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(connect_timeout)
        try:
            sock.connect(str(path))
        except OSError as exc:
            raise Unavailable(f"cannot connect to {path}: {exc}") from None
        sock.settimeout(timeout)
        try:
            sock.sendall(encode(msg))
            buf = bytearray()
            while not buf.endswith(b"\n"):
                chunk = sock.recv(4096)
                if not chunk:
                    raise Unavailable("daemon closed the connection without answering")
                buf += chunk
                if len(buf) > MAX_LINE:
                    raise Unavailable("response too large")
        except OSError as exc:  # includes socket.timeout
            raise Unavailable(f"daemon did not answer: {exc}") from None
    finally:
        sock.close()
    try:
        response = decode(bytes(buf))
    except ProtocolError as exc:
        raise Unavailable(f"bad response: {exc}") from None
    if not response.get("ok"):
        raise Unavailable(f"daemon error: {response.get('error')}")
    return response


def ask_intent(source: str, target: str, *, key: str | None = None, timeout: float = 900, **kw) -> dict:
    """Ask the daemon for an intention. Waits for the user (bounded by `timeout`)."""
    msg = {"op": "intent", "source": source, "target": target}
    if key:
        msg["key"] = key
    return request(msg, timeout=timeout, **kw)
