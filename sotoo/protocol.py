"""Wire protocol: one JSON object per line, one request and one response per connection.

Requests  {"op": "...", ...}
Responses {"ok": true, ...} or {"ok": false, "error": "..."}

Ops:
  ping                                   -> {"ok", "version"}
  status                                 -> {"ok", "enabled", "paused_until", "sharing", "sharing_sources", "bypass_reason"}
  intent  source, target, [key]          -> {"ok", "decision": proceed|cancel|bypass, "reason", "intention", "budget_minutes"}
  pause   [minutes]                      -> status
  resume                                 -> status   (clears pause, manual + stale sharing state)
  enable / disable                       -> status
  sharing active: bool                   -> status   (manual override, for capture tools we can't detect)
  config                                 -> {"ok", "config": {...public subset...}}
"""

from __future__ import annotations

import json
import re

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


_BUDGET_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(h|hr|hrs|hours?|m|min|mins|minutes?)?\s*$", re.I)


def parse_budget(text: str) -> float | None:
    """'20', '20m', '1.5h', '45 min' -> minutes. Empty -> None. Invalid -> ValueError."""
    if not text or not text.strip():
        return None
    m = _BUDGET_RE.match(text)
    if not m:
        raise ValueError(f"can't read time budget {text!r}; try '20m' or '1h'")
    value = float(m.group(1))
    unit = (m.group(2) or "m").lower()
    minutes = value * 60 if unit.startswith("h") else value
    if minutes <= 0 or minutes > 24 * 60:
        raise ValueError("time budget must be between 1 minute and 24 hours")
    return minutes
