"""Gate state: whether prompts are currently active, and why not if they aren't."""

from __future__ import annotations

import time
from typing import Callable


class GateState:
    """Single source of truth for "should we prompt right now?".

    Sharing is tracked per source (e.g. "hyprland", "pipewire", "manual"); prompts are
    suppressed while any source reports active sharing. Each source may carry an
    expiry so a lost "ended" signal can't leave prompts disabled forever.
    """

    def __init__(self, clock: Callable[[], float] = time.time):
        self._clock = clock
        self.enabled = True
        self.paused_until: float | None = None
        self._sharing: dict[str, float | None] = {}  # source -> expiry (None = no expiry)
        self._listeners: list[Callable[[], None]] = []

    # -- observation -------------------------------------------------------
    def subscribe(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in list(self._listeners):
            fn()

    # -- sharing -------------------------------------------------------------
    def set_sharing(self, source: str, active: bool, ttl: float | None = None) -> None:
        before = self.sharing
        if active:
            self._sharing[source] = self._clock() + ttl if ttl else None
        else:
            self._sharing.pop(source, None)
        if self.sharing != before:
            self._changed()

    def sharing_sources(self) -> list[str]:
        self._expire()
        return sorted(self._sharing)

    @property
    def sharing(self) -> bool:
        return bool(self.sharing_sources())

    def _expire(self) -> None:
        now = self._clock()
        for src, expiry in list(self._sharing.items()):
            if expiry is not None and now >= expiry:
                del self._sharing[src]

    # -- pause / enable --------------------------------------------------------
    def pause(self, minutes: float) -> None:
        self.paused_until = self._clock() + minutes * 60
        self._changed()

    def resume(self) -> None:
        """Clear pause and every sharing source. Detectors re-assert real sharing."""
        self.paused_until = None
        self._sharing.clear()
        self.enabled = True
        self._changed()

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self._changed()

    # -- decision --------------------------------------------------------------
    def bypass_reason(self) -> str | None:
        if not self.enabled:
            return "disabled"
        if self.sharing:
            return "screenshare"
        if self.paused_until is not None:
            if self._clock() < self.paused_until:
                return "paused"
            self.paused_until = None
        return None

    def snapshot(self) -> dict:
        reason = self.bypass_reason()
        return {
            "enabled": self.enabled,
            "paused_until": self.paused_until,
            "sharing": self.sharing,
            "sharing_sources": self.sharing_sources(),
            "bypass_reason": reason,
        }
