import asyncio
import time
import unittest

from sotoo.broker import Broker, PromptResult
from sotoo.budget import BudgetReminders, format_minutes
from sotoo.config import Config
from sotoo.state import GateState
from sotoo.store import Store
from tests.helpers import FakePrompter

TINY = 0.05 / 60  # minutes -> 50ms


class Collector:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.event = asyncio.Event()

    async def __call__(self, title, body):
        self.sent.append((title, body))
        self.event.set()


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = GateState()
        self.notify = Collector()
        self.rem = BudgetReminders(self.state, notify=self.notify)

    async def test_notifies_when_budget_runs_out(self):
        self.rem.schedule("steam", "play one match", TINY)
        self.assertEqual(self.notify.sent, [])
        await asyncio.wait_for(self.notify.event.wait(), 1)
        title, body = self.notify.sent[0]
        self.assertIn("steam is up", title)
        self.assertEqual(body, "play one match")
        self.assertEqual(self.rem.pending(), 0)

    async def test_held_while_sharing_then_delivered(self):
        self.state.set_sharing("hyprland", True)
        self.rem.schedule("steam", "secret plan", TINY)
        await asyncio.sleep(0.15)
        self.assertEqual(self.notify.sent, [])  # never shown on a shared screen
        self.assertEqual(self.rem.pending(), 1)
        self.state.set_sharing("hyprland", False)
        await asyncio.wait_for(self.notify.event.wait(), 1)
        self.assertEqual(self.notify.sent[0][1], "secret plan")

    async def test_restore_rearms_only_unexpired(self):
        now = time.time()
        rows = [
            {"ts": now - 600, "target": "old", "decision": "proceed", "intention": "x", "budget_minutes": 5},  # expired
            {"ts": now - 60, "target": "live", "decision": "proceed", "intention": "y", "budget_minutes": 20},
            {"ts": now, "target": "nope", "decision": "cancel", "intention": None, "budget_minutes": 20},
        ]
        self.assertEqual(self.rem.restore(rows), 1)
        self.rem.cancel_all()

    async def test_notify_failure_is_contained(self):
        async def boom(title, body):
            raise OSError("no notification daemon")

        rem = BudgetReminders(self.state, notify=boom)
        rem.schedule("x", None, TINY)
        await asyncio.sleep(0.15)  # must not raise

    async def test_broker_schedules_only_with_budget(self):
        prompter = FakePrompter()
        broker = Broker(self.state, Store(":memory:"), prompter, Config(launch_mode="all"), self.rem)

        async def run(result):
            t = asyncio.ensure_future(broker.handle_intent({"source": "rofi", "target": "steam"}))
            await prompter.shown.wait()
            prompter.answer(result)
            await t

        await run(PromptResult("proceed", intention="no budget"))
        await run(PromptResult("cancel"))
        self.assertEqual(self.rem.pending(), 0)
        await run(PromptResult("proceed", intention="with budget", budget_minutes=20))
        self.assertEqual(self.rem.pending(), 1)
        self.rem.cancel_all()

    def test_format(self):
        self.assertEqual(format_minutes(20), "20m")
        self.assertEqual(format_minutes(60), "1h")
        self.assertEqual(format_minutes(90), "1h30")


class StoreBudgetTests(unittest.TestCase):
    def test_budgets_since(self):
        s = Store(":memory:")
        s.record(source="rofi", target="a", decision="proceed", budget_minutes=20, ts=100)
        s.record(source="rofi", target="b", decision="proceed", budget_minutes=20, ts=1000)
        s.record(source="rofi", target="c", decision="proceed", ts=1000)
        self.assertEqual([r["target"] for r in s.budgets_since(500)], ["b"])


if __name__ == "__main__":
    unittest.main()
