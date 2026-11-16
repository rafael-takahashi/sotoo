"""Time-budget reminders: one quiet desktop notification when a budget runs out.

Nothing is closed or blocked. Reminders that come due while the screen is being
shared are held back (the intention text is private) and delivered when sharing ends.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from .state import GateState

log = logging.getLogger(__name__)

Notify = Callable[[str, str], Awaitable[None]]


@dataclass(frozen=True)
class Reminder:
    target: str
    intention: str | None
    minutes: float
    due: float  # wall-clock timestamp


def format_minutes(minutes: float) -> str:
    if minutes >= 60 and minutes % 60 == 0:
        return f"{minutes / 60:g}h"
    if minutes >= 60:
        return f"{int(minutes // 60)}h{int(minutes % 60):02d}"
    return f"{minutes:g}m"


async def notify_send(title: str, body: str) -> None:
    """Send via notify-send (mako, dunst, swaync... all speak org.freedesktop.Notifications)."""
    exe = shutil.which("notify-send")
    if not exe:
        log.warning("notify-send not found; budget reminder dropped: %s", title)
        return
    proc = await asyncio.create_subprocess_exec(
        exe, "--app-name=sotoo", "--urgency=normal", "--icon=appointment-soon", title, body,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()


class BudgetReminders:
    def __init__(self, state: GateState, notify: Notify = notify_send, clock: Callable[[], float] = time.time):
        self.state = state
        self.notify = notify
        self.clock = clock
        self._held: list[Reminder] = []
        self._handles: set[asyncio.TimerHandle] = set()
        self._tasks: set[asyncio.Task] = set()
        state.subscribe(self._on_state_change)

    def schedule(self, target: str, intention: str | None, minutes: float, started: float | None = None) -> Reminder:
        """Must be called from the asyncio loop thread."""
        started = self.clock() if started is None else started
        reminder = Reminder(target, intention, minutes, started + minutes * 60)
        loop = asyncio.get_running_loop()
        delay = max(0.0, reminder.due - self.clock())
        handle: asyncio.TimerHandle | None = None

        def fire() -> None:
            self._handles.discard(handle)
            self._fire(reminder)

        handle = loop.call_later(delay, fire)
        self._handles.add(handle)
        return reminder

    def restore(self, rows: list[dict]) -> int:
        """Re-arm budgets recorded before a daemon restart that haven't run out yet."""
        now = self.clock()
        count = 0
        for row in rows:
            minutes = row.get("budget_minutes")
            if not minutes or row.get("decision") != "proceed":
                continue
            if row["ts"] + minutes * 60 <= now:
                continue
            self.schedule(row["target"], row.get("intention"), minutes, started=row["ts"])
            count += 1
        return count

    def pending(self) -> int:
        return len(self._handles) + len(self._held)

    def cancel_all(self) -> None:
        for h in self._handles:
            h.cancel()
        self._handles.clear()

    def _fire(self, reminder: Reminder) -> None:
        if self.state.sharing:
            self._held.append(reminder)
            return
        title = f"{format_minutes(reminder.minutes)} for {reminder.target} is up"
        body = reminder.intention or ""
        task = asyncio.ensure_future(self._safe_notify(title, body))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _safe_notify(self, title: str, body: str) -> None:
        try:
            await self.notify(title, body)
        except Exception:
            log.exception("budget notification failed")

    def _on_state_change(self) -> None:
        if self.state.sharing or not self._held:
            return
        held, self._held = self._held, []
        for reminder in held:
            self._fire(reminder)
