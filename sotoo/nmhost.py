"""Firefox native messaging host: relays the extension's requests to the sotoo daemon.

Firefox starts this process when the extension connects and talks to it over stdio
(4-byte native-endian length + UTF-8 JSON). Each message carries an "id"; the reply
echoes it. Requests run concurrently (a prompt may wait minutes for the user).

Only a small set of ops is allowed, and the source is always forced to "firefox".
If the daemon is unreachable the reply says so ({"unavailable": true}) and the
extension lets the navigation through.
"""

from __future__ import annotations

import json
import struct
import sys
import threading
import time
from typing import BinaryIO, Callable

from . import client

ALLOWED_OPS = {"ping", "status", "config", "intent"}
MAX_IN = 64 * 1024  # extension messages are tiny; refuse anything big
INTENT_TIMEOUT = 900


class HostError(Exception):
    pass


def read_message(stream: BinaryIO) -> dict | None:
    header = stream.read(4)
    if not header:
        return None  # Firefox closed the port
    if len(header) < 4:
        raise HostError("truncated header")
    (length,) = struct.unpack("=I", header)
    if length > MAX_IN:
        raise HostError(f"message too large ({length} bytes)")
    body = stream.read(length)
    if len(body) < length:
        raise HostError("truncated message")
    obj = json.loads(body)
    if not isinstance(obj, dict):
        raise HostError("message must be an object")
    return obj


def write_message(stream: BinaryIO, obj: dict, lock: threading.Lock) -> None:
    data = json.dumps(obj, separators=(",", ":")).encode()
    with lock:
        stream.write(struct.pack("=I", len(data)))
        stream.write(data)
        stream.flush()


def handle(msg: dict, request: Callable[..., dict] = client.request) -> dict:
    msg_id = msg.get("id")
    op = msg.get("op")
    if op not in ALLOWED_OPS:
        return {"id": msg_id, "ok": False, "error": f"op {op!r} not allowed"}
    forward: dict = {"op": op}
    timeout = 5.0
    if op == "intent":
        key = str(msg.get("key") or "")[:128]
        forward.update(
            source="firefox",
            target=str(msg.get("target") or "unknown")[:256],
            key=f"firefox:{key}" if key else None,
        )
        timeout = INTENT_TIMEOUT
    try:
        resp = request({k: v for k, v in forward.items() if v is not None}, timeout=timeout)
    except client.Unavailable as exc:
        return {"id": msg_id, "ok": False, "unavailable": True, "error": str(exc)}
    resp["id"] = msg_id
    return resp


def serve(stdin: BinaryIO, stdout: BinaryIO, request: Callable[..., dict] = client.request) -> None:
    lock = threading.Lock()
    workers: list[threading.Thread] = []

    def work(msg: dict) -> None:
        try:
            reply = handle(msg, request)
        except Exception as exc:  # never leave the extension waiting
            reply = {"id": msg.get("id"), "ok": False, "unavailable": True, "error": str(exc)}
        try:
            write_message(stdout, reply, lock)
        except (BrokenPipeError, ValueError):
            pass  # Firefox went away

    while True:
        try:
            msg = read_message(stdin)
        except (HostError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            print(f"sotoo-nmhost: {exc}", file=sys.stderr)
            break
        if msg is None:
            break
        t = threading.Thread(target=work, args=(msg,), daemon=True)
        t.start()
        workers.append(t)
        workers = [w for w in workers if w.is_alive()]

    # stdin closed: let quick in-flight replies (status/config, fail-open answers) go out.
    deadline = time.monotonic() + 3
    for w in workers:
        w.join(max(0.0, deadline - time.monotonic()))


def main() -> int:
    serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
