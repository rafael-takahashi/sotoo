from __future__ import annotations

import asyncio

from sotoo.broker import PromptRequest, PromptResult


class FakeClock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class FakePrompter:
    """Prompter whose answers are controlled by the test."""

    def __init__(self):
        self.asked: list[PromptRequest] = []
        self.dismissed: list[PromptResult] = []
        self._pending: asyncio.Future | None = None
        self.shown = asyncio.Event()

    async def ask(self, request: PromptRequest) -> PromptResult:
        self.asked.append(request)
        self._pending = asyncio.get_running_loop().create_future()
        self.shown.set()
        try:
            return await self._pending
        finally:
            self._pending = None
            self.shown.clear()

    def answer(self, result: PromptResult) -> None:
        assert self._pending is not None, "no prompt is showing"
        self._pending.set_result(result)

    def dismiss(self, result: PromptResult) -> None:
        self.dismissed.append(result)
        if self._pending is not None and not self._pending.done():
            self._pending.set_result(result)
