"""Decides each intent request: bypass, or prompt (deduplicated and one at a time)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Protocol

from .config import Config
from .state import GateState
from .store import Store

log = logging.getLogger(__name__)

# Launching the browser from Rofi opens a new tab right away; that tab is covered by
# the intention just given instead of prompting twice.
BROWSER_TARGETS = {"firefox", "firefox-developer-edition", "firefox-nightly", "firefox-esr"}
CARRY_SECONDS = 15.0
NEWTAB_KEY = "firefox:newtab"


@dataclass(frozen=True)
class PromptRequest:
    source: str  # "rofi", "firefox", ...
    target: str  # what is being opened, e.g. "firefox" or "youtube.com"


@dataclass(frozen=True)
class PromptResult:
    decision: str  # proceed | cancel | bypass
    intention: str | None = None
    budget_minutes: float | None = None
    reason: str | None = None


class Prompter(Protocol):
    async def ask(self, request: PromptRequest) -> PromptResult: ...

    def dismiss(self, result: PromptResult) -> None:
        """Close the visible prompt (if any), resolving it with `result`."""


class Broker:
    def __init__(self, state: GateState, store: Store, prompter: Prompter, config: Config, reminders=None):
        self.state = state
        self.reminders = reminders  # BudgetReminders | None
        self.store = store
        self.prompter = prompter
        self.config = config
        self._lock = asyncio.Lock()  # one visible prompt at a time
        self._inflight: dict[str, asyncio.Task] = {}
        self._showing = False
        self._carry: tuple[float, PromptResult] | None = None  # (deadline, browser launch answer)
        state.subscribe(self._on_state_change)

    def _on_state_change(self) -> None:
        # Sharing started (or gate disabled) while a prompt is on screen: hide it now.
        reason = self.state.bypass_reason()
        if self._showing and reason in ("screenshare", "disabled"):
            self.prompter.dismiss(PromptResult("bypass", reason=reason))

    async def handle_intent(self, msg: dict) -> dict:
        source = str(msg.get("source") or "unknown")[:64]
        target = str(msg.get("target") or "unknown")[:256]

        if source == "rofi":
            if self.config.launch_mode == "list":
                if target not in self.config.distracting_targets:
                    return self._reply(PromptResult("proceed", reason="not listed"))
            elif target in self.config.exempt_targets:
                return self._reply(PromptResult("proceed", reason="exempt"))

        reason = self.state.bypass_reason()
        if reason:
            return self._reply(self._record(PromptRequest(source, target), PromptResult("bypass", reason=reason)))

        key = str(msg.get("key") or f"{source}:{target}")
        if key == NEWTAB_KEY and self._carry and time.monotonic() < self._carry[0]:
            carried = self._carry[1]
            self._carry = None
            return self._reply(
                PromptResult("proceed", intention=carried.intention, budget_minutes=carried.budget_minutes, reason="carried")
            )

        task = self._inflight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._prompt(PromptRequest(source, target)))
            self._inflight[key] = task
            task.add_done_callback(lambda _t, k=key: self._inflight.pop(k, None))
        else:
            log.debug("joining in-flight prompt %s", key)
        # shield: one client disconnecting must not cancel a prompt others wait on.
        return self._reply(await asyncio.shield(task))

    async def _prompt(self, req: PromptRequest) -> PromptResult:
        async with self._lock:
            # State may have changed while we waited for the previous prompt.
            reason = self.state.bypass_reason()
            if reason:
                return self._record(req, PromptResult("bypass", reason=reason))
            self._showing = True
            try:
                result = await asyncio.wait_for(self.prompter.ask(req), self.config.prompt_timeout)
            except asyncio.TimeoutError:
                result = PromptResult("cancel", reason="timeout")
                self.prompter.dismiss(result)
            except Exception:  # prompt UI broke: don't block the user
                log.exception("prompt failed; letting the launch through")
                result = PromptResult("proceed", reason="prompt-error")
            finally:
                self._showing = False
            if result.decision == "proceed" and req.source == "rofi" and req.target in BROWSER_TARGETS:
                self._carry = (time.monotonic() + CARRY_SECONDS, result)
            if self.reminders is not None and result.decision == "proceed" and result.budget_minutes:
                self.reminders.schedule(req.target, result.intention, result.budget_minutes)
            return self._record(req, result)

    def _record(self, req: PromptRequest, result: PromptResult) -> PromptResult:
        try:
            self.store.record(
                source=req.source,
                target=req.target,
                decision=result.decision,
                reason=result.reason,
                intention=result.intention,
                budget_minutes=result.budget_minutes,
            )
        except Exception:
            log.exception("failed to record intent")
        return result

    @staticmethod
    def _reply(result: PromptResult) -> dict:
        return {
            "ok": True,
            "decision": result.decision,
            "reason": result.reason,
            "intention": result.intention,
            "budget_minutes": result.budget_minutes,
        }
