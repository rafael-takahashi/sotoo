"""Wire protocol: one JSON object per line, one request and one response per connection.

Requests  {"op": "...", ...}
Responses {"ok": true, ...} or {"ok": false, "error": "..."}

Ops:
  ping                                   -> {"ok", "version"}
  status                                 -> {"ok", "enabled", "paused_until", "sharing", "sharing_sources", "bypass_reason"}
  intent  source, target, [key]          -> {"ok", "decision": proceed|cancel|bypass, "reason", "intention"}
  pause   [minutes]                      -> status
  resume                                 -> status   (clears pause, manual + stale sharing state)
  enable / disable                       -> status
  sharing active: bool                   -> status   (manual override, for capture tools we can't detect)
  config                                 -> {"ok", "config": {...public subset...}}
  reload                                 -> {"ok", "config": ...}   (re-read the config file)
"""

from __future__ import annotations

import json

MAX_LINE = 64 * 1024

DECISIONS = ("proceed", "cancel", "bypass")


class ProtocolError(ValueError):
    pass


def encode(obj: dict) -> bytes:
    return (json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n").encode()


def decode(line: bytes) -> dict:
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ProtocolError(f"invalid JSON: {exc}") from None
    if not isinstance(obj, dict):
        raise ProtocolError("message must be a JSON object")
    return obj
